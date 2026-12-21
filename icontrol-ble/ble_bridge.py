"""Long-running service: read and switch the Mars Hydro MH-CB43 controller over BLE, exchange values and commands with Home Assistant over MQTT."""
import argparse
from collections import deque, namedtuple
import configparser
import copy
from datetime import datetime, timezone
import json
import logging
import os
import re
import select
import signal
import stat
import sys
import time
from types import SimpleNamespace

# With python -I the script directory is not on the search path. The neighbouring modules are loaded from there.
HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from ble_command import connection, load_key, lookup  # noqa: E402
from ble_status import MAC, Session, device_fields, system_fields  # noqa: E402
from mqtt_lite import MqttClient, MqttError  # noqa: E402


LOG = logging.getLogger("icontrol-bridge")
DEVICE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
PREFIX = re.compile(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*")
OUTLETS = ("O1", "O2", "O3", "O4")
TICK = 0.5
MAX_COMMANDS = 10
COMMAND_MAX_AGE_S = 60
# key -> (path below configFile, minimum, maximum, name in Home Assistant, unit or None)
NUMBERS = {
    "temp_day": (["target", "temp", "targetDay"], 10, 40, "Temperature day", "°C"),
    "temp_night": (["target", "temp", "targetNight"], 10, 40, "Temperature night", "°C"),
    "temp_deadband": (["target", "temp", "deadband"], 1, 10, "Temperature deadband", "°C"),
    "humidity_day": (["target", "humi", "targetDay"], 20, 95, "Humidity day", "%"),
    "humidity_night": (["target", "humi", "targetNight"], 20, 95, "Humidity night", "%"),
    "humidity_deadband": (["target", "humi", "deadband"], 1, 20, "Humidity deadband", "%"),
    "co2_day": (["target", "co2", "targetDay"], 300, 2000, "CO₂ day", "ppm"),
    "co2_night": (["target", "co2", "targetNight"], 300, 2000, "CO₂ night", "ppm"),
    "co2_deadband": (["target", "co2", "deadband"], 10, 500, "CO₂ deadband", "ppm"),
    "light1_manual_level": (["device", "light", "mLevel"], 10, 100, "Light 1 manual level", "%"),
    "exhaust_wind_level": (["device", "blower", "maxSpeed"], 25, 100, "Exhaust wind level", "%"),
    "fan_manual_level": (["device", "fan", "mLevel"], 1, 10, "Fan manual level", None),
    "humidifier_manual_level": (["device", "humidifier", "mLevel"], 1, 4, "Humidifier manual level", None),
}
# key -> (path of the seconds since midnight, name in Home Assistant, the other end of the window)
TEXTS = {
    "day_start": (["target", "dayTime", "startTime"], "Day start", "day_end"),
    "day_end": (["target", "dayTime", "endTime"], "Day end", "day_start"),
}
TIME_PATTERN = r"([01][0-9]|2[0-3]):[0-5][0-9]"
# modeType of the exhaust -> option. The bridge only switches between these three environment strategies.
EXHAUST_STRATEGIES = {7: "Temperature priority", 8: "Humidity priority", 13: "Temperature and humidity"}
# key -> (path of the modeType, modeType -> option, name in Home Assistant)
SELECTS = {"exhaust_strategy": (["device", "blower", "modeType"], EXHAUST_STRATEGIES, "Exhaust strategy")}
# modeType -> operating mode. Without modeType the output is manual.
EXHAUST_MODE = {1: "Timer", 2: "Cycle", 7: "Environment", 8: "Environment", 13: "Environment"}
OUTLET_MODE = {1: "Timer", 2: "Cycle", 3: "Environment temperature", 4: "Environment humidity"}
# Only in the config topic, not writable.
READ_ONLY = {"day_start_s": ["target", "dayTime", "startTime"], "day_end_s": ["target", "dayTime", "endTime"]}
COMMAND_KINDS = ("number", "switch", "text", "select")
# Entities that only exist once the configuration contains their field (component, obj = key in the config topic).
CONFIG_ENTITIES = tuple([("number", key) for key in NUMBERS] + [("text", key) for key in TEXTS]
                          + [("select", key) for key in SELECTS] + [("sensor", "exhaust_mode")]
                          + [("sensor", f"outlet_{outlet.lower()}_mode") for outlet in OUTLETS])
# Bus devices: name -> (block in the configuration and in the live state, display name)
DEVICES = {"exhaust": ("blower", "Exhaust"), "fan": ("fan", "Fan"), "humidifier": ("humidifier", "Humidifier"),
           "dehumidifier": ("dehumidifier", "Dehumidifier")}
# The exhaust blower has permanent power and supplies the bus. It is only controlled through its level and never switched on or off.
SWITCHABLE = ("fan", "humidifier", "dehumidifier")
DEVICE_SWITCH = re.compile("(%s)(?:_enable)?" % "|".join(SWITCHABLE))
# What can be hidden, and which entities (component, obj) are dropped then.
HIDEABLE = {
    "exhaust": (("sensor", "exhaust_level"), ("sensor", "exhaust_mode_type"), ("sensor", "exhaust_mode"),
                ("sensor", "exhaust_alarm"), ("number", "exhaust_wind_level"), ("select", "exhaust_strategy")),
    "fan": (("sensor", "fan_level"), ("sensor", "fan_alarm"), ("number", "fan_manual_level"),
            ("switch", "fan_enable")),
    "humidifier": (("sensor", "humidifier_level"), ("sensor", "humidifier_alarm"), ("number", "humidifier_manual_level"),
                   ("switch", "humidifier_enable")),
    "dehumidifier": (("sensor", "dehumidifier_level"), ("sensor", "dehumidifier_alarm"),
                     ("binary_sensor", "dehumidifier_water_tank_full"), ("switch", "dehumidifier_enable"),
                     ("select", "dehumidifier_level_select")),
    "light1": (("sensor", "light1_level"), ("switch", "light1"), ("number", "light1_manual_level")),
    "light2": (("sensor", "light2_level"),)}
OUTLET_NAME = re.compile(r"(?:[^\W_]|[ -]){1,32}")
TIMER_NAME = re.compile(r"outlet_(o[1-4])_timer_(start|end)")
OUTLET_MODE_NAME = re.compile(r"outlet_(o[1-4])_mode_select")
# Selectable operating modes of an outlet. The bridge only switches out of all others (cycle, environment), never into them.
OUTLET_MODE_CHOICES = ("Manual", "Timer")
OUTLET_TIMER_MODE = 1
DEHUMIDIFIER_LEVELS = ("Low", "High")
MISSING = object()
# Raw alarm code of the dehumidifier that the manufacturer documentation calls "water tank full".
ALARM_WATER_TANK = 5
ALARM_MAX = 255
ALARM_EPOCH = (946684800, 4102444800)
# State fields whose entity is only created when the field first appears.
OPTIONAL = ("co2", "ppfd", "soil_temperature", "soil_humidity", "soil_ec", "humidifier_level", "dehumidifier_level",
            "exhaust_alarm", "fan_alarm", "humidifier_alarm", "dehumidifier_alarm",
            "dehumidifier_water_tank_full", "last_alarm")
# Fields of the system topic whose entity is only created when the field first appears (connection indicators).
OPTIONAL_SYSTEM = ("eth_connected", "wifi_connected", "mqtt_connected")
SENSOR_FIELDS = {"temp": "temperature", "humi": "humidity", "vpd": "vpd", "co2": "co2", "ppfd": "ppfd",
                 "tempSoil": "soil_temperature", "humiSoil": "soil_humidity", "ECSoil": "soil_ec"}


def timer_objects(outlet):
    return (f"outlet_{outlet.lower()}_timer_start", f"outlet_{outlet.lower()}_timer_end")


def outlet_mode_object(outlet):
    return f"outlet_{outlet.lower()}_mode_select"


# All entities that depend on the configuration file (schedule_outlets, switchable_outlets, switchable_devices), with every possibility.
CONFIG_DYNAMIC = tuple([("text", obj) for outlet in OUTLETS for obj in timer_objects(outlet)]
                         + [("select", outlet_mode_object(outlet)) for outlet in OUTLETS]
                         + [("switch", name + "_enable") for name in SWITCHABLE] + [("select", "dehumidifier_level_select")])
Command = namedtuple("Command", "kind name value queued_at")
Entity = namedtuple("Entity", "component obj payload")


class ConfigError(ValueError):
    """The configuration file is incomplete or invalid."""


class Shutdown(BaseException):
    """SIGTERM or SIGINT: shut down cleanly. Deliberately not an Exception, so no error path swallows it."""


class Rejection(Exception):
    """A command is invalid or not allowed: result with ok=false, nothing is sent."""

    def __init__(self, reason, value=None):
        super().__init__(reason)
        self.reason, self.value = reason, value


class Unknown(Exception):
    """A command names something the bridge does not know: log and ignore, no result."""


class BleSilent(ConnectionError):
    """The watchdog has not seen a valid getDevSta for a long time."""


# ---------------------------------------------------------------- Configuration

class Timings:
    """Time constants. The defaults are the production values; the tests shorten them in the advanced section."""
    FIELDS = (("watchdog_s", 45.0, 1, 600), ("backoff_min_s", 5.0, 0.05, 600), ("backoff_max_s", 60.0, 0.05, 3600),
              ("write_interval_s", 1.0, 0, 60), ("mqtt_backoff_min_s", 2.0, 0.05, 600),
              ("mqtt_backoff_max_s", 60.0, 0.05, 3600), ("mqtt_keepalive_s", 60.0, 1, 3600),
              ("system_min_s", 60.0, 0, 3600), ("once_limit_s", 90.0, 5, 600), ("mqtt_timeout_s", 5.0, 0.2, 60))

    def __init__(self, **values):
        for name, standard, _, _ in self.FIELDS:
            setattr(self, name, float(values.pop(name, standard)))
        if values:
            raise TypeError("Unknown timing value: " + ", ".join(values))


def parse_bool(text, name):
    value = text.strip().lower()
    if value in ("true", "yes", "on", "1"):
        return True
    if value in ("false", "no", "off", "0"):
        return False
    raise ConfigError(f"{name}: expected yes or no")


def read_secret(path, what):
    """Read a secret file: regular file, unreadable for group and others, one line."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError as error:
        raise ConfigError(f"{what} cannot be opened ({error.strerror})") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ConfigError(f"{what} is not a regular file")
        if info.st_mode & 0o077:
            raise ConfigError(f"{what} must not be readable by group or others (chmod 600)")
        raw = os.read(fd, 1025)
    finally:
        os.close(fd)
    if len(raw) > 1024:
        raise ConfigError(f"{what} is too large")
    try:
        value = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ConfigError(f"{what} is not UTF-8") from None
    value = value[:-1] if value.endswith("\n") else value
    if not value or "\n" in value or "\r" in value:
        raise ConfigError(f"{what} needs exactly one non-empty line")
    return value


class Config:
    SECTIONS = {
        "controller": ("address", "device_id", "adapter", "key_file"),
        "mqtt": ("host", "port", "username", "password", "password_file", "tls", "tls_ca", "prefix",
                 "discovery_prefix", "client_id"),
        "devices": ("switchable_outlets", "light_switchable", "config_interval_s", "schedule_outlets", "switchable_devices",
                    "outlet_names", "hidden"),
        "advanced": tuple(name for name, *_ in Timings.FIELDS),
    }

    def __init__(self, path):
        parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=None, delimiters=("=",))
        try:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
                info = os.fstat(handle.fileno())
            parser.read_string(text, source=path)
        except OSError as error:
            raise ConfigError(f"Configuration file {path} cannot be read ({error.strerror})") from None
        except (configparser.Error, UnicodeDecodeError) as error:
            raise ConfigError(f"Configuration file {path} is invalid: {error}") from None
        for section in parser.sections():
            if section not in self.SECTIONS:
                raise ConfigError(f"Unknown section [{section}]")
            for key in parser[section]:
                if key not in self.SECTIONS[section]:
                    raise ConfigError(f"Unknown option {key} in section [{section}]")
        get = lambda section, key, default=None: parser.get(section, key, fallback=default)  # noqa: E731
        self.address = (get("controller", "address") or "").strip()
        self.device_id = (get("controller", "device_id") or "").strip()
        self.adapter = (get("controller", "adapter", "hci0") or "").strip()
        self.key_file = (get("controller", "key_file") or "").strip()
        if not MAC.fullmatch(self.address):
            raise ConfigError("[controller] address is missing or not a BLE address")
        if not DEVICE_ID.fullmatch(self.device_id):
            raise ConfigError("[controller] device_id is missing or contains characters other than A-Z a-z 0-9 _ -")
        if not re.fullmatch(r"hci[0-9]+", self.adapter):
            raise ConfigError("[controller] adapter must be named hciN")
        self.host = (get("mqtt", "host") or "").strip()
        if not self.host or re.search(r"\s", self.host):
            raise ConfigError("[mqtt] host is missing")
        self.tls = parse_bool(get("mqtt", "tls", "no"), "[mqtt] tls")
        try:
            self.port = int(get("mqtt", "port", "8883" if self.tls else "1883"))
        except ValueError:
            raise ConfigError("[mqtt] port must be a number") from None
        if not 1 <= self.port <= 65535:
            raise ConfigError("[mqtt] port must be between 1 and 65535")
        self.username = get("mqtt", "username") or None
        self.password = get("mqtt", "password") or None
        self.password_file = (get("mqtt", "password_file") or "").strip() or None
        if self.password and self.password_file:
            raise ConfigError("[mqtt] password and password_file are mutually exclusive")
        if (self.password or self.password_file) and not self.username:
            raise ConfigError("[mqtt] a password needs a username")
        if self.password and info.st_mode & 0o077:
            raise ConfigError("The configuration file contains a password and must not be readable "
                              "by group or others (chmod 600)")
        self.tls_ca = (get("mqtt", "tls_ca") or "").strip() or None
        prefix = (get("mqtt", "prefix", "icontrol") or "").strip()
        self.discovery = (get("mqtt", "discovery_prefix", "homeassistant") or "").strip()
        if not PREFIX.fullmatch(prefix) or not PREFIX.fullmatch(self.discovery):
            raise ConfigError("[mqtt] prefix and discovery_prefix consist of A-Z a-z 0-9 _ - and slashes")
        self.topic = f"{prefix}/{self.device_id}"
        self.client_id = (get("mqtt", "client_id", f"icontrol-{self.device_id}") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", self.client_id):
            raise ConfigError("[mqtt] client_id is empty or contains invalid characters")
        def items(option, allowed, error_text, upper):
            names = []
            for part in re.split(r"[,\s]+", (get("devices", option, "") or "").strip()):
                if part:
                    name = part.upper() if upper else part.lower()
                    if name not in allowed:
                        raise ConfigError(f"[devices] {option}: {part!r} {error_text}")
                    if name not in names:
                        names.append(name)
            return tuple(names)

        self.switchable_outlets = items("switchable_outlets", OUTLETS, "is not an outlet (O1 to O4)", True)
        self.schedule_outlets = items("schedule_outlets", OUTLETS, "is not an outlet (O1 to O4)", True)
        self.switchable_devices = items("switchable_devices", SWITCHABLE, "is not a switchable device (" + ", ".join(SWITCHABLE) + ")",
                                       False)
        self.hidden = items("hidden", tuple(HIDEABLE), "cannot be hidden ("
                            + ", ".join(HIDEABLE) + ")", False)
        self.light_switchable = parse_bool(get("devices", "light_switchable", "no"), "[devices] light_switchable")
        duplicates = [name for name in self.switchable_devices if name in self.hidden]
        if duplicates:
            raise ConfigError(f"[devices] {duplicates[0]} is in both switchable_devices and hidden")
        if self.light_switchable and "light1" in self.hidden:
            raise ConfigError("[devices] light1 is in both light_switchable and hidden")
        self.outlet_names = {}
        for part in (get("devices", "outlet_names", "") or "").split(","):
            if part.strip():
                outlet, separator, name = part.partition(":")
                outlet, name = outlet.strip().upper(), name.strip()
                if not separator or outlet not in OUTLETS:
                    raise ConfigError(f"[devices] outlet_names: {part.strip()!r} does not have the form O1:Name (O1 to O4)")
                if not OUTLET_NAME.fullmatch(name):
                    raise ConfigError(f"[devices] outlet_names: the name for {outlet} consists of 1 to 32 letters, "
                                      "digits, spaces or hyphens")
                if outlet in self.outlet_names:
                    raise ConfigError(f"[devices] outlet_names: {outlet} appears twice")
                self.outlet_names[outlet] = name
        try:
            self.config_interval_s = int(get("devices", "config_interval_s", "300"))
        except ValueError:
            raise ConfigError("[devices] config_interval_s must be an integer") from None
        if not 10 <= self.config_interval_s <= 86400:
            raise ConfigError("[devices] config_interval_s must be between 10 and 86400")
        values = {}
        for name, _, low, high in Timings.FIELDS:
            text = get("advanced", name)
            if text is None:
                continue
            try:
                number = float(text)
            except ValueError:
                raise ConfigError(f"[advanced] {name} must be a number") from None
            if not low <= number <= high:
                raise ConfigError(f"[advanced] {name} must be between {low:g} and {high:g}")
            values[name] = number
        self.timings = Timings(**values)

    def preview(self):
        """The parsed configuration without password and key."""
        if self.password:
            password = "set"
        else:
            password = "from file" if self.password_file else "none"
        return {"controller": {"address": self.address, "device_id": self.device_id, "adapter": self.adapter,
                               "key_file": self.key_file or "environment variables"},
                "mqtt": {"host": self.host, "port": self.port, "username": self.username, "password": password,
                         "tls": self.tls, "tls_ca": self.tls_ca, "client_id": self.client_id, "base_topic": self.topic,
                         "discovery_prefix": self.discovery},
                "devices": {"switchable_outlets": list(self.switchable_outlets), "light_switchable": self.light_switchable,
                            "config_interval_s": self.config_interval_s,
                            "schedule_outlets": list(self.schedule_outlets), "switchable_devices": list(self.switchable_devices),
                            "hidden": list(self.hidden), "outlet_names": dict(self.outlet_names)}}


# ---------------------------------------------------------------- Messages and entities

def json_text(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def onoff(flag):
    return "ON" if flag else "OFF"


def build_state(fields, epoch):
    """The flat, stably named state object built from the validated fields of device_fields. Missing values are left out."""
    state = {}
    for key, name in SENSOR_FIELDS.items():
        entry = fields.get("sensors", {}).get(key)
        if entry is not None:
            state[name] = entry["value"]
    day = fields.get("day_status", {})
    for key, name in (("isDayEnvTarget", "day_target"), ("isDaySensor", "day_sensor")):
        if key in day:
            state[name] = onoff(day[key])
    lights = fields.get("lights", {})
    if lights.get("light"):
        light = lights["light"]
        state["light1_on"] = onoff(light.get("on", 0))
        if "level" in light:
            state["light1_level"] = light["level"]
    if lights.get("light2") and "level" in lights["light2"]:
        state["light2_level"] = lights["light2"]["level"]
    for block, prefix, switch in (("exhaust", "exhaust", False), ("fan", "fan", True),
                                  ("humidifier", "humidifier", False), ("dehumidifier", "dehumidifier", False)):
        values = fields.get(block)
        if not values:
            continue
        if "level" in values:
            state[prefix + "_level"] = values["level"]
        if "modeType" in values:
            state[prefix + "_mode_type"] = values["modeType"]
        if switch:
            state[prefix + "_on"] = onoff(values.get("on", 0))
    for port, values in fields.get("outlets", {}).items():
        name = "outlet_" + port.lower()
        if "on" in values:
            state[name] = onoff(values["on"])
        if "modeType" in values:
            state[name + "_mode_type"] = values["modeType"]
    state["device_time_unix"] = epoch
    return state


def alarm_fields(data):
    """Alarm codes of the bus devices, water tank and last alarm from the raw getDevSta data.

    A block without an alarm field counts as alarm-free (the firmware omits fields that are 0). An invalid code is
    missing from the result instead of being invented."""
    out = {}
    for name, (block, _) in DEVICES.items():
        values = data.get(block)
        if not isinstance(values, dict):
            continue
        code = values.get("alarm", 0)
        if type(code) is not int or not 0 <= code <= ALARM_MAX:
            continue
        out[name + "_alarm"] = code
        if name == "dehumidifier":
            out["dehumidifier_water_tank_full"] = onoff(code == ALARM_WATER_TANK)
    last_alarm = data.get("alarmLast")
    if isinstance(last_alarm, dict):
        epoch = last_alarm.get("epoch")
        if type(epoch) is int and ALARM_EPOCH[0] <= epoch <= ALARM_EPOCH[1]:
            out["last_alarm"] = datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds")
            out["last_alarm_attributes"] = {key: last_alarm[key] for key in ("id", "devType")
                                              if type(last_alarm.get(key)) is int and 0 <= last_alarm[key] <= 2 ** 31 - 1}
    return out


def build_system(data, epoch):
    fields = system_fields(data)
    if not fields:
        return None
    info, links = fields["system"], fields["network"]
    state = {"firmware": info["ver"]}
    for key, name in (("hwver", "hardware"), ("hwcode", "hwcode"), ("buildTime", "build")):
        if key in info:
            state[name] = info[key]
    for name, link in links.items():
        state[name + "_connected"] = bool(link["isConnect"])
        for key in ("ip", "mac"):
            if key in link:
                state[f"{name}_{key}"] = link[key]
    state["ip"] = state.get("eth_ip") or state.get("wifi_ip")
    if state["ip"] is None:
        del state["ip"]
    uptime = data["sys"].get("upTime")
    if type(uptime) is int and uptime >= 0:
        state["uptime_s"] = uptime
    state["device_time_unix"] = epoch
    return state


def number_or_none(config, path):
    try:
        return lookup(config, path)
    except ValueError:
        return None


def object_at_path(config, path):
    node = config
    for segment in path:
        node = node.get(segment) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else None


def hhmm(seconds):
    """Seconds since midnight as HH:MM. Only whole minutes within the day, otherwise None."""
    if type(seconds) is not int or not 0 <= seconds < 86400 or seconds % 60:
        return None
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}"


def mode(obj, table):
    if "modeType" not in obj:
        return "Manual"
    code = obj["modeType"]
    if type(code) is int and code in table:
        return table[code]
    return f"Unknown ({code})"


def outlet_choice(obj):
    """The selectable operating mode of an outlet: Manual (no modeType), Timer (modeType 1), otherwise None (cycle, environment, unknown)."""
    if obj is None:
        return None
    if "modeType" not in obj:
        return OUTLET_MODE_CHOICES[0]
    return OUTLET_MODE_CHOICES[1] if type(obj["modeType"]) is int and obj["modeType"] == OUTLET_TIMER_MODE else None


def has_active_program(obj):
    """Does timePeriod contain at least one phase with enabled equal to 1?"""
    phases = obj.get("timePeriod")
    return isinstance(phases, list) and any(isinstance(phase, dict) and type(phase.get("enabled")) is int
                                            and phase["enabled"] == 1 for phase in phases)


def switch_state(obj):
    if obj is None:
        return None
    return onoff(type(obj.get("mOnOff")) is int and obj["mOnOff"] == 1)


def level_state(obj):
    """Dehumidifier level from device.dehumidifier: mLevel missing = Low, mLevel 1 = High, anything else is unknown."""
    if obj is None:
        return None
    if "mLevel" not in obj:
        return DEHUMIDIFIER_LEVELS[0]
    return DEHUMIDIFIER_LEVELS[1] if type(obj["mLevel"]) is int and obj["mLevel"] == 1 else None


def timer_phase(obj):
    """(index of the only active phase of timePeriod, None) or (None, reason why there is none)."""
    phases = obj.get("timePeriod")
    if not isinstance(phases, list) or not all(isinstance(phase, dict) for phase in phases):
        return None, "The timer (timePeriod) is missing or does not consist of phases"
    active = [index for index, phase in enumerate(phases) if type(phase.get("enabled")) is int and phase["enabled"] == 1]
    if not active:
        return None, "No phase of the timer is active (enabled)"
    if len(active) > 1:
        return None, f"{len(active)} phases of the timer are active, exactly one is allowed"
    mask = phases[active[0]].get("weekmask")
    if type(mask) is not int or mask != 127:
        return None, "The active phase does not apply on all weekdays (weekmask is not 127)"
    return active[0], None


def timer_time(obj, field):
    """Start or end of the only active phase as HH:MM, otherwise None."""
    if obj is None:
        return None
    index, _ = timer_phase(obj)
    return None if index is None else hhmm(obj["timePeriod"][index].get(field))


def build_config(config, cfg):
    state = {}
    for key, (path, *_) in NUMBERS.items():
        value = number_or_none(config, path)
        if value is not None:
            state[key] = value
    for key, path in READ_ONLY.items():
        value = number_or_none(config, path)
        if value is not None:
            state[key] = value
    for key, (path, *_) in TEXTS.items():
        text = hhmm(number_or_none(config, path))
        if text is not None:
            state[key] = text
    devices = config.get("device") if isinstance(config.get("device"), dict) else {}
    ps4 = devices.get("ps4") if isinstance(devices.get("ps4"), dict) else {}
    for outlet in OUTLETS:
        if isinstance(ps4.get(outlet), dict):
            if outlet in cfg.switchable_outlets:
                state[f"outlet_{outlet.lower()}_manual"] = "modeType" not in ps4[outlet]
                state[outlet_mode_object(outlet)] = outlet_choice(ps4[outlet])
            state[f"outlet_{outlet.lower()}_mode"] = mode(ps4[outlet], OUTLET_MODE)
    if isinstance(devices.get("blower"), dict):
        blower = devices["blower"]
        code = blower.get("modeType")
        state["exhaust_strategy"] = EXHAUST_STRATEGIES.get(code) if type(code) is int else None
        state["exhaust_mode"] = mode(blower, EXHAUST_MODE)
    if cfg.light_switchable and isinstance(devices.get("light"), dict):
        state["light1_manual"] = "modeType" not in devices["light"]
    for outlet in cfg.schedule_outlets:
        if isinstance(ps4.get(outlet), dict):
            index, _ = timer_phase(ps4[outlet])
            if index is not None:
                for field, obj in zip(("startTime", "endTime"), timer_objects(outlet)):
                    text = hhmm(ps4[outlet]["timePeriod"][index].get(field))
                    if text is not None:
                        state[obj] = text
    for name in SWITCHABLE:
        if name in cfg.switchable_devices and isinstance(devices.get(DEVICES[name][0]), dict):
            state[name + "_enable"] = switch_state(devices[DEVICES[name][0]])
    if "dehumidifier" in cfg.switchable_devices and isinstance(devices.get("dehumidifier"), dict):
        state["dehumidifier_level_select"] = level_state(devices["dehumidifier"])
    state["raw"] = config
    return state


def entities(cfg, seen=(), sw_version=None, config_keys=None):
    """All Home Assistant entities that are created now. Optional sensors only once their field has been seen.

    config_keys names the keys from CONFIG_ENTITIES whose field the configuration read contains. Without it
    (preview) all apply. An empty set applies as long as the configuration has not been read yet."""
    p, device_id = cfg.topic, cfg.device_id
    device = {"identifiers": [f"icontrol_{device_id}"], "name": "Mars Hydro iControl", "manufacturer": "Mars Hydro",
              "model": "MH-CB43"}
    if sw_version:
        device["sw_version"] = sw_version
    out = []

    def da(key):
        return config_keys is None or key in config_keys

    hidden_set = {entry for device_name in cfg.hidden for entry in HIDEABLE[device_name]}

    def outlet_name(outlet):
        return f"{cfg.outlet_names[outlet]} ({outlet})" if outlet in cfg.outlet_names else f"Outlet {outlet}"

    def add(component, obj, name, **extra):
        if (component, obj) in hidden_set:
            return
        payload = {"name": name, "unique_id": f"icontrol_{device_id}_{obj}", "availability_topic": f"{p}/status",
                   "payload_available": "online", "payload_not_available": "offline", "device": device}
        payload.update(extra)
        out.append(Entity(component, obj, payload))

    def sensor(obj, name, field, unit=None, device_class=None, topic="state", category=None, measurement=True):
        extra = {"state_topic": f"{p}/{topic}", "value_template": "{{ value_json.%s }}" % field}
        if unit:
            extra["unit_of_measurement"] = unit
        if device_class:
            extra["device_class"] = device_class
        if measurement:
            extra["state_class"] = "measurement"
        if category:
            extra["entity_category"] = category
        add("sensor", obj, name, **extra)

    sensor("temperature", "Temperature", "temperature", "°C", "temperature")
    sensor("humidity", "Humidity", "humidity", "%", "humidity")
    sensor("vpd", "VPD", "vpd", "kPa")
    if "co2" in seen:
        sensor("co2", "CO₂", "co2", "ppm", "carbon_dioxide")
    if "ppfd" in seen:
        sensor("ppfd", "PPFD", "ppfd", "µmol/m²/s")
    if "soil_temperature" in seen:
        sensor("soil_temperature", "Soil temperature", "soil_temperature", "°C", "temperature")
    if "soil_humidity" in seen:
        sensor("soil_humidity", "Soil humidity", "soil_humidity", "%", "moisture")
    if "soil_ec" in seen:
        sensor("soil_ec", "Soil EC", "soil_ec", "mS/cm")
    sensor("exhaust_level", "Exhaust level", "exhaust_level", "%")
    sensor("fan_level", "Fan level", "fan_level")
    sensor("light1_level", "Light 1 level", "light1_level", "%")
    sensor("light2_level", "Light 2 level", "light2_level", "%")
    if "humidifier_level" in seen:
        sensor("humidifier_level", "Humidifier level", "humidifier_level")
    if "dehumidifier_level" in seen:
        sensor("dehumidifier_level", "Dehumidifier level", "dehumidifier_level")
    for name, (_, display_name) in DEVICES.items():
        if name + "_alarm" in seen:
            sensor(name + "_alarm", display_name + " alarm", name + "_alarm", category="diagnostic", measurement=False)
    if "last_alarm" in seen:
        add("sensor", "last_alarm", "Last alarm", state_topic=f"{p}/state", device_class="timestamp",
            value_template="{{ value_json.last_alarm }}", entity_category="diagnostic",
            json_attributes_topic=f"{p}/state", json_attributes_template="{{ value_json.last_alarm_attributes | tojson }}")
    sensor("firmware", "Firmware", "firmware", topic="system", category="diagnostic", measurement=False)
    sensor("ip", "IP address", "ip", topic="system", category="diagnostic", measurement=False)
    sensor("exhaust_mode_type", "Exhaust mode type", "exhaust_mode_type", category="diagnostic", measurement=False)
    if da("exhaust_mode"):
        sensor("exhaust_mode", "Exhaust mode", "exhaust_mode", topic="config",
               category="diagnostic", measurement=False)
    for outlet in OUTLETS:
        obj = f"outlet_{outlet.lower()}_mode"
        if da(obj):
            sensor(obj, f"{outlet_name(outlet)} mode", obj, topic="config", category="diagnostic",
                   measurement=False)
    for outlet in OUTLETS:
        if outlet not in cfg.switchable_outlets:
            obj = "outlet_" + outlet.lower()
            add("binary_sensor", obj, outlet_name(outlet), state_topic=f"{p}/state", device_class="power",
                value_template="{{ value_json.%s }}" % obj, payload_on="ON", payload_off="OFF")
    add("binary_sensor", "day_mode", "Day mode", state_topic=f"{p}/state", payload_on="ON", payload_off="OFF",
        value_template="{{ value_json.day_target }}")
    if "dehumidifier_water_tank_full" in seen:
        add("binary_sensor", "dehumidifier_water_tank_full", "Dehumidifier water tank full",
            state_topic=f"{p}/state", device_class="problem", payload_on="ON", payload_off="OFF",
            value_template="{{ value_json.dehumidifier_water_tank_full }}")
    for field, obj, name in (("eth_connected", "ethernet_connected", "Ethernet connected"),
                               ("wifi_connected", "wifi_connected", "WiFi connected"),
                               ("mqtt_connected", "cloud_connected", "Cloud connected")):
        if field in seen:
            add("binary_sensor", obj, name, state_topic=f"{p}/system", device_class="connectivity",
                entity_category="diagnostic", payload_on="ON", payload_off="OFF",
                value_template="{{ 'ON' if value_json.%s else 'OFF' }}" % field)
    for key, (_, low, high, name, unit) in NUMBERS.items():
        if not da(key) or (key == "light1_manual_level" and not cfg.light_switchable):
            continue
        extra = {"unit_of_measurement": unit} if unit else {}
        add("number", key, name, state_topic=f"{p}/config", command_topic=f"{p}/set/number/{key}",
            value_template="{{ value_json.%s }}" % key, min=low, max=high, step=1, mode="box", **extra)
    for key, (_, name, _) in TEXTS.items():
        if da(key):
            add("text", key, name, state_topic=f"{p}/config", command_topic=f"{p}/set/text/{key}",
                value_template="{{ value_json.%s }}" % key, min=5, max=5, pattern="^" + TIME_PATTERN + "$", mode="text")
    for key, (_, options, name) in SELECTS.items():
        if da(key):
            # Without an environment strategy the config topic holds null. The template turns that into None, Home Assistant shows unknown.
            add("select", key, name, state_topic=f"{p}/config", command_topic=f"{p}/set/select/{key}",
                value_template="{{ value_json.%s | default('None', true) }}" % key, options=list(options.values()))
    for outlet in cfg.switchable_outlets:
        obj = "outlet_" + outlet.lower()
        add("switch", obj, outlet_name(outlet), state_topic=f"{p}/state", command_topic=f"{p}/set/switch/{obj}",
            value_template="{{ value_json.%s }}" % obj, payload_on="ON", payload_off="OFF", state_on="ON",
            state_off="OFF", device_class="outlet")
    if cfg.light_switchable:
        add("switch", "light1", "Light 1", state_topic=f"{p}/state", command_topic=f"{p}/set/switch/light1",
            value_template="{{ value_json.light1_on }}", payload_on="ON", payload_off="OFF", state_on="ON",
            state_off="OFF")
    for outlet in cfg.switchable_outlets:
        obj = outlet_mode_object(outlet)
        if da(obj):
            # Without Manual or Timer (cycle, environment) the config topic holds null, Home Assistant shows unknown.
            add("select", obj, f"{outlet_name(outlet)} mode select", state_topic=f"{p}/config",
                command_topic=f"{p}/set/select/{obj}",
                value_template="{{ value_json.%s | default('None', true) }}" % obj, options=list(OUTLET_MODE_CHOICES))
    for outlet in cfg.schedule_outlets:
        for obj, end in zip(timer_objects(outlet), (False, True)):
            if da(obj):
                add("text", obj, f"{outlet_name(outlet)} timer {'end' if end else 'start'}", state_topic=f"{p}/config",
                    command_topic=f"{p}/set/text/{obj}", value_template="{{ value_json.%s }}" % obj, min=5,
                    max=5, pattern="^" + TIME_PATTERN + "$", mode="text")
    for name in cfg.switchable_devices:
        obj = name + "_enable"
        if da(obj):
            # The state comes from the configuration (mOnOff present), not from the live state: the enable flag is
            # not the same as what the control loop is doing right now.
            add("switch", obj, DEVICES[name][1] + " enable", state_topic=f"{p}/config",
                command_topic=f"{p}/set/switch/{obj}", value_template="{{ value_json.%s }}" % obj,
                payload_on="ON", payload_off="OFF", state_on="ON", state_off="OFF")
    if "dehumidifier" in cfg.switchable_devices and da("dehumidifier_level_select"):
        add("select", "dehumidifier_level_select", "Dehumidifier level select", state_topic=f"{p}/config",
            command_topic=f"{p}/set/select/dehumidifier_level_select",
            value_template="{{ value_json.dehumidifier_level_select | default('None', true) }}",
            options=list(DEHUMIDIFIER_LEVELS))
    return out


def removed_entities(cfg, config_keys=None):
    """Entities that an earlier configuration may have created and that no longer apply.

    config_keys as for entities(). None means the configuration has not been read yet, so nothing is dropped for that reason."""
    out = []
    for outlet in OUTLETS:
        out.append(("switch" if outlet not in cfg.switchable_outlets else "binary_sensor", "outlet_" + outlet.lower()))
    if not cfg.light_switchable:
        out += [("switch", "light1"), ("number", "light1_manual_level")]
    out += [entry for device_name in cfg.hidden for entry in HIDEABLE[device_name]]
    valid = [("text", obj) for outlet in cfg.schedule_outlets for obj in timer_objects(outlet)]
    valid += [("select", outlet_mode_object(outlet)) for outlet in cfg.switchable_outlets]
    valid += [("switch", name + "_enable") for name in cfg.switchable_devices]
    valid += [("select", "dehumidifier_level_select")] if "dehumidifier" in cfg.switchable_devices else []
    out += [entry for entry in CONFIG_DYNAMIC if entry not in valid]
    if config_keys is not None:
        out += [entry for entry in CONFIG_ENTITIES + tuple(valid) if entry[1] not in config_keys]
    return list(dict.fromkeys(out))


def discovery_topic(cfg, component, obj):
    return f"{cfg.discovery}/{component}/icontrol_{cfg.device_id}/{obj}/config"


def preview(cfg, once=False):
    items = [{"component": e.component, "object_id": e.obj, "name": e.payload["name"],
              "discovery_topic": discovery_topic(cfg, e.component, e.obj)} for e in entities(cfg)]
    immediate = {(e.component, e.obj) for e in entities(cfg)}
    deferred = [e.obj for e in entities(cfg, OPTIONAL + OPTIONAL_SYSTEM) if (e.component, e.obj) not in immediate]
    topics = {"status": f"{cfg.topic}/status", "state": f"{cfg.topic}/state", "system": f"{cfg.topic}/system",
              "config": f"{cfg.topic}/config", "result": f"{cfg.topic}/result",
              "commands": f"{cfg.topic}/set/#"}
    return {"dry_run": True, "once": once, "config": cfg.preview(), "topics": topics,
            "entities": items, "entities_deferred": deferred,
            "numbers": {key: {"min": low, "max": high} for key, (_, low, high, *_) in NUMBERS.items()
                        if key != "light1_manual_level" or cfg.light_switchable},
            "texts": dict({key: {"pattern": TIME_PATTERN} for key in TEXTS},
                          **{obj: {"pattern": TIME_PATTERN} for outlet in cfg.schedule_outlets
                             for obj in timer_objects(outlet)}),
            "selects": dict({key: list(options.values()) for key, (_, options, _) in SELECTS.items()},
                            **{outlet_mode_object(outlet): list(OUTLET_MODE_CHOICES) for outlet in cfg.switchable_outlets},
                            **({"dehumidifier_level_select": list(DEHUMIDIFIER_LEVELS)} if "dehumidifier" in cfg.switchable_devices else {})),
            "after_config": [obj for _, obj in CONFIG_ENTITIES]
                                  + [outlet_mode_object(outlet) for outlet in cfg.switchable_outlets]
                                  + [name + "_enable" for name in cfg.switchable_devices]
                                  + [obj for outlet in cfg.schedule_outlets for obj in timer_objects(outlet)]
                                  + (["dehumidifier_level_select"] if "dehumidifier" in cfg.switchable_devices else [])}


# ---------------------------------------------------------------- Service

class GattSession(Session):
    """gatttool session that also serves the MQTT socket while waiting on the pipe and honours the stop request."""

    def __init__(self, process, deadline, bridge):
        super().__init__(process, deadline)
        self.bridge = bridge

    def line(self, deadline):
        while b"\n" not in self.pending:
            self.bridge.check_stop()
            remaining = min(deadline, self.deadline) - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Time window expired without a matching GATT reply")
            if self.process.stdout not in self.bridge.wait_for([self.process.stdout], min(remaining, TICK)):
                continue
            data = os.read(self.process.stdout.fileno(), 8192)
            if not data:
                raise ConnectionError("Bluetooth connection closed")
            self.pending += data
            if len(self.pending) > 32768:
                raise ValueError("Unexpected BlueZ output")
        line, _, self.pending = self.pending.partition(b"\n")
        line = re.sub(rb"\x1b\[[0-9;]*[A-Za-z]", b"", line)
        return line.decode(errors="replace").strip()


class Bridge:
    def __init__(self, cfg, key, iv, password=None, once=False, mqtt_factory=MqttClient):
        self.cfg, self.key, self.iv, self.password = cfg, key, iv, password
        self.timings = cfg.timings
        self.once = once
        self.mqtt_factory = mqtt_factory
        self.mqtt = None
        self.mqtt_next = 0.0
        self.mqtt_backoff = self.timings.mqtt_backoff_min_s
        self.stop = False
        self.link = None
        self.ready = False
        self.backoff = self.timings.backoff_min_s
        self.last_devsta = None
        self.relay = {}
        self.ble_since = 0.0
        self.next_config = 0.0
        self.last_write_request = -1e9
        self.commands = deque()
        self.cache = {}
        self.seen = set()
        self.config_keys = None
        self.sw_version = None
        self.status_sent = None
        self.status_reported = None
        self.system_signature = None
        self.system_time = -1e9
        self.has_state = self.has_system = self.has_config = False
        self.done = False
        self.exit_code = 0
        self.start = time.monotonic()

    # -- Flow control

    def request_stop(self):
        self.stop = True

    def check_stop(self):
        if self.stop:
            raise Shutdown()

    def wait_for(self, read_fds, timeout):
        """Wait on read descriptors and the MQTT socket, then serve MQTT. Returns the ready read descriptors."""
        read_fds = list(read_fds)
        write_fds = []
        if self.mqtt is not None:
            read_fds.append(self.mqtt)
            if self.mqtt.wants_write():
                write_fds.append(self.mqtt)
        try:
            ready = select.select(read_fds, write_fds, [], max(0.0, timeout))[0]
        except (ValueError, OSError):
            ready = []
        self.mqtt_service()
        return ready

    def sleep_for(self, seconds):
        end = time.monotonic() + seconds
        while True:
            self.check_stop()
            rest = end - time.monotonic()
            if rest <= 0:
                return
            self.wait_for([], min(rest, TICK))

    def pause(self, seconds):
        """Like sleep_for, but with BLE messages: states keep arriving in the meantime."""
        end = time.monotonic() + seconds
        while True:
            rest = end - time.monotonic()
            if rest <= 0:
                return
            try:
                frame = self.link.next_frame(min(end, time.monotonic() + TICK))
            except TimeoutError:
                continue
            self.on_frame(frame)

    def run(self):
        try:
            self.mqtt_connect()
            if self.once and self.mqtt is None:
                LOG.error("MQTT broker unreachable, nothing was published")
                self.exit_code = 2
                return self.exit_code
            while not self.done:
                try:
                    self.ble_session()
                except Shutdown:
                    raise
                except (OSError, ValueError, RuntimeError, MqttError) as error:
                    LOG.warning("BLE session ended: %s", error)
                except Exception:
                    LOG.exception("Unexpected error in the BLE session")
                self.ble_lost()
                if self.done:
                    break
                if self.once:
                    LOG.error("BLE connection failed, aborting (--once)")
                    self.exit_code = 2
                    break
                LOG.info("BLE reconnect in %.0f s", self.backoff)
                self.sleep_for(self.backoff)
                self.backoff = min(self.timings.backoff_max_s, self.backoff * 2)
        except Shutdown:
            LOG.info("Shutdown requested")
            self.ble_lost()
        finally:
            self.finalize()
        return self.exit_code

    def finalize(self):
        if self.mqtt is not None:
            if self.status_sent != "offline":
                try:
                    self.mqtt.publish(f"{self.cfg.topic}/status", "offline", True)
                except MqttError:
                    pass
            self.mqtt.disconnect()
            self.mqtt = None

    # -- MQTT

    def mqtt_connect(self):
        cfg = self.cfg
        client = self.mqtt_factory(cfg.host, cfg.port, cfg.client_id, cfg.username, self.password,
                                   int(self.timings.mqtt_keepalive_s), (f"{cfg.topic}/status", "offline", True),
                                   cfg.tls, cfg.tls_ca, self.timings.mqtt_timeout_s)
        try:
            client.connect()
            client.subscribe(f"{cfg.topic}/set/#")
        except (OSError, MqttError) as error:
            client.close()
            LOG.warning("MQTT connection to %s:%s failed: %s (retrying in %.0f s)", cfg.host, cfg.port,
                        error, self.mqtt_backoff)
            self.mqtt_next = time.monotonic() + self.mqtt_backoff
            self.mqtt_backoff = min(self.timings.mqtt_backoff_max_s, self.mqtt_backoff * 2)
            return
        self.mqtt = client
        self.mqtt_backoff = self.timings.mqtt_backoff_min_s
        LOG.info("MQTT connected to %s:%s", cfg.host, cfg.port)
        self.status_sent = None
        self.update_status()
        self.send_discovery()
        for suffix, text in self.cache.items():
            self.pub(f"{cfg.topic}/{suffix}", text, True)

    def mqtt_lost(self, error):
        LOG.warning("MQTT connection lost: %s", error)
        if self.mqtt is not None:
            self.mqtt.close()
        self.mqtt = None
        self.status_sent = None
        self.mqtt_next = time.monotonic() + self.mqtt_backoff

    def mqtt_service(self):
        if self.mqtt is None:
            if time.monotonic() >= self.mqtt_next:
                self.mqtt_connect()
            return
        try:
            self.mqtt.service()
        except MqttError as error:
            self.mqtt_lost(error)
            return
        for message in self.mqtt.pop_messages():
            self.on_mqtt_message(message)

    def pub(self, topic, text, retain):
        if self.mqtt is None:
            return False
        try:
            self.mqtt.publish(topic, text, retain)
        except MqttError as error:
            self.mqtt_lost(error)
            return False
        return True

    def publish_value(self, suffix, value):
        try:
            text = json_text(value)
        except ValueError:
            if not (isinstance(value, dict) and "raw" in value):
                LOG.error("Discarded values for %s that cannot be serialised", suffix)
                return
            LOG.warning("Raw configuration contains invalid numbers and is omitted")
            text = json_text({key: item for key, item in value.items() if key != "raw"})
        self.cache[suffix] = text
        self.pub(f"{self.cfg.topic}/{suffix}", text, True)

    def send_discovery(self):
        cfg = self.cfg
        config_keys = self.config_keys
        for entity in entities(cfg, self.seen, self.sw_version, frozenset() if config_keys is None else config_keys):
            self.pub(discovery_topic(cfg, entity.component, entity.obj), json_text(entity.payload), True)
        for component, obj in removed_entities(cfg, config_keys):
            self.pub(discovery_topic(cfg, component, obj), "", True)

    def update_status(self):
        now = time.monotonic()
        current = (self.link is not None and self.last_devsta is not None
                   and now - self.last_devsta <= self.timings.watchdog_s)
        desired = "online" if current else "offline"
        if desired != self.status_reported:
            LOG.info("Status: %s", desired)
            self.status_reported = desired
        if desired != self.status_sent and self.pub(f"{self.cfg.topic}/status", desired, True):
            self.status_sent = desired

    def publish_result(self, command, value, ok, **extra):
        result = {"command": command, "value": value, "ok": ok}
        result.update(extra)
        result["time_unix"] = int(time.time())
        LOG.info("Result %s=%s: %s", command, value, "ok" if ok else extra.get("reason", "rejected"))
        self.pub(f"{self.cfg.topic}/result", json_text(result), False)

    # -- Commands from MQTT

    def on_mqtt_message(self, message):
        if message.retain:
            LOG.warning("Retained command on %s ignored", message.topic)
            return
        prefix = self.cfg.topic + "/set/"
        parts = message.topic[len(prefix):].split("/") if message.topic.startswith(prefix) else []
        if len(parts) != 2 or parts[0] not in COMMAND_KINDS:
            LOG.warning("Unknown command topic %s ignored", message.topic)
            return
        kind, name = parts
        try:
            if len(message.payload) > 32:
                raise ValueError
            text = message.payload.decode("utf-8").strip()
        except (UnicodeDecodeError, ValueError):
            LOG.warning("Invalid payload on %s ignored", message.topic)
            return
        topic = f"{kind}/{name}"
        try:
            value = getattr(self, "check_" + kind)(name, text)
        except Unknown as error:
            LOG.warning("%s %s ignored", error, topic)
            return
        except Rejection as error:
            return self.publish_result(topic, text if error.value is None else error.value, False, reason=error.reason)
        if not self.ready:
            return self.publish_result(topic, value, False, reason="BLE not connected, command discarded")
        if len(self.commands) >= MAX_COMMANDS:
            return self.publish_result(topic, value, False, reason="Command queue full, command discarded")
        self.commands.append(Command(kind, name, value, time.monotonic()))

    # The checks before the queue only know the command and the enable settings, not the state of the device.

    def check_number(self, name, text):
        if name not in NUMBERS:
            raise Unknown("Unknown key")
        _, low, high, *_ = NUMBERS[name]
        if name == "light1_manual_level" and not self.cfg.light_switchable:
            raise Rejection("Light 1 is not enabled for switching commands")
        if not re.fullmatch(r"-?[0-9]{1,6}(?:\.0+)?", text):
            raise Rejection("Only integers are allowed")
        value = int(float(text))
        if not low <= value <= high:
            raise Rejection(f"Value outside {low} to {high}", value)
        return value

    def check_switch(self, name, text):
        match = DEVICE_SWITCH.fullmatch(name)
        if not (match or re.fullmatch(r"light1|outlet_o[1-4]", name)):
            raise Unknown("Unknown switch")
        if match and match.group(1) not in self.cfg.switchable_devices:
            raise Rejection(f"{DEVICES[match.group(1)][1]} is not enabled for switching commands")
        if name == "light1" and not self.cfg.light_switchable:
            raise Rejection("Light 1 is not enabled for switching commands")
        if not match and name != "light1" and name[-2:].upper() not in self.cfg.switchable_outlets:
            raise Rejection(f"Outlet {name[-2:].upper()} is not enabled for switching commands")
        value = text.upper()
        if value not in ("ON", "OFF"):
            raise Rejection("Only ON and OFF are allowed")
        return value

    def check_text(self, name, text):
        timer = TIMER_NAME.fullmatch(name)
        if name not in TEXTS and not timer:
            raise Unknown("Unknown key")
        if timer and timer.group(1).upper() not in self.cfg.schedule_outlets:
            raise Rejection(f"The timer of outlet {timer.group(1).upper()} is not enabled for time changes")
        if not re.fullmatch(TIME_PATTERN, text):
            raise Rejection("Expected a time as HH:MM from 00:00 to 23:59")
        return text

    def check_select(self, name, text):
        outlet = OUTLET_MODE_NAME.fullmatch(name)
        if outlet:
            if outlet.group(1).upper() not in self.cfg.switchable_outlets:
                raise Rejection(f"Outlet {outlet.group(1).upper()} is not enabled for switching commands")
            options = OUTLET_MODE_CHOICES
        elif name == "dehumidifier_level_select":
            if "dehumidifier" not in self.cfg.switchable_devices:
                raise Rejection("The dehumidifier is not enabled for switching commands")
            options = DEHUMIDIFIER_LEVELS
        elif name in SELECTS:
            options = tuple(SELECTS[name][1].values())
        else:
            raise Unknown("Unknown key")
        if text not in options:
            raise Rejection("Unknown option, allowed are " + ", ".join(options))
        return text

    def discard_commands(self, reason):
        while self.commands:
            command = self.commands.popleft()
            self.publish_result(f"{command.kind}/{command.name}", command.value, False, reason=reason)

    def process_commands(self):
        while self.commands:
            self.check_stop()
            command = self.commands.popleft()
            topic = f"{command.kind}/{command.name}"
            if time.monotonic() - command.queued_at > COMMAND_MAX_AGE_S:
                self.publish_result(topic, command.value, False, reason="Command expired, discarded")
                continue
            try:
                getattr(self, "set_" + command.kind)(topic, command.name, command.value)
            except ConnectionError:
                self.publish_result(topic, command.value, False, reason="BLE connection lost, state unknown, "
                                                                "not repeated")
                raise

    def write(self, params):
        """Send exactly one setConfigField. Returns the reply, or None if the acknowledgement did not arrive."""
        self.pause(self.last_write_request + self.timings.write_interval_s - time.monotonic())
        self.last_write_request = time.monotonic()
        try:
            reply, _ = self.link.order("setConfigField", params, self.cfg.device_id)
        except (TimeoutError, ValueError) as error:
            LOG.warning("No acknowledgement for setConfigField: %s", error)
            return None
        finally:
            self.last_write_request = time.monotonic()
        return reply

    def apply_change(self, topic, value, path, desired, before, read_value, show):
        """Common write flow: exactly one request, check the code, read back on the same connection."""
        reply = self.write({"pid": self.cfg.device_id, "keyPath": path, path[-1]: desired})
        extra = {"write_sent": True, "before": before}
        if reply is None:
            reason = "No acknowledgement from the controller, state unknown, not repeated"
        elif reply.get("code") != 200:
            reason = f"Controller rejects (code {reply.get('code')}), not repeated"
            extra["code"] = reply.get("code")
        else:
            reason = None
            extra["code"] = 200
        try:
            read_back = read_value(self.fetch_config_file())
        except (TimeoutError, ValueError) as error:
            read_back = None
            reason = reason or f"Read-back failed ({error})"
        extra["after"] = show(read_back)
        if reason is None and read_back != desired:
            reason = "Read-back differs from the value that was set"
        if reason:
            return self.publish_result(topic, value, False, reason=reason, **extra)
        self.publish_result(topic, value, True, **extra)

    def read_current(self, topic, value):
        """Fetch the fresh configuration. On failure the result is already reported and None is returned."""
        try:
            return self.fetch_config_file()
        except (TimeoutError, ValueError) as error:
            self.publish_result(topic, value, False, reason=f"Current configuration not readable ({error})")
            return None

    def set_number(self, topic, name, value):
        path = NUMBERS[name][0]
        config = self.read_current(topic, value)
        if config is None:
            return
        try:
            old = lookup(config, path)
        except ValueError as error:
            return self.publish_result(topic, value, False, reason=f"The field is missing from the configuration or is not a number ({error})")
        if old == value:
            return self.publish_result(topic, value, True, write_sent=False, before=old, after=old)
        self.apply_change(topic, value, path, value, old, lambda config: number_or_none(config, path), lambda read_back: read_back)

    def set_text(self, topic, name, value):
        if name not in TEXTS:
            return self.set_timer(topic, name, value)
        path, _, other_key = TEXTS[name]
        config = self.read_current(topic, value)
        if config is None:
            return
        try:
            old, other_value = lookup(config, path), lookup(config, TEXTS[other_key][0])
        except ValueError as error:
            return self.publish_result(topic, value, False, reason=f"The field is missing from the configuration or is not a number ({error})")
        if type(old) is not int or type(other_value) is not int:
            return self.publish_result(topic, value, False, reason="The time of day in the configuration is not an integer")
        seconds = int(value[:2]) * 3600 + int(value[3:]) * 60
        if seconds == other_value:
            return self.publish_result(topic, value, False, reason="Start and end of the day must not be equal")
        if old == seconds:
            return self.publish_result(topic, value, True, write_sent=False, before=hhmm(old), after=hhmm(old))
        self.apply_change(topic, value, path, seconds, hhmm(old), lambda config: number_or_none(config, path), hhmm)

    def set_timer(self, topic, name, value):
        """Start or end of the one active phase in the timer of an outlet: the whole outlet object is replaced."""
        match = TIMER_NAME.fullmatch(name)
        outlet, start = match.group(1).upper(), match.group(2) == "start"
        field, other_key = ("startTime", "endTime") if start else ("endTime", "startTime")
        path = ["device", "ps4", outlet]
        config = self.read_current(topic, value)
        if config is None:
            return
        obj = object_at_path(config, path)
        if obj is None:
            return self.publish_result(topic, value, False, reason="The device is missing from the configuration")
        index, reason = timer_phase(obj)
        if index is None:
            LOG.warning("The timer of outlet %s is ambiguous (%s), command rejected", outlet, reason)
            return self.publish_result(topic, value, False, reason=reason)
        old, other_value = obj["timePeriod"][index].get(field), obj["timePeriod"][index].get(other_key)
        if type(old) is not int or type(other_value) is not int:
            return self.publish_result(topic, value, False, reason="Start or end of the timer in the configuration is not an integer")
        seconds = int(value[:2]) * 3600 + int(value[3:]) * 60
        if seconds == other_value:
            return self.publish_result(topic, value, False, reason="Start and end of the timer must not be equal")
        if old == seconds:
            return self.publish_result(topic, value, True, write_sent=False, before=hhmm(old), after=hhmm(old))
        # Everything else stays as it is: the other phases, modeType, mOnOff and further fields.
        new = copy.deepcopy(obj)
        new["timePeriod"][index][field] = seconds
        self.apply_change(topic, value, path, new, hhmm(old), lambda config: object_at_path(config, path),
                    lambda read_back: timer_time(read_back, field))

    def set_select(self, topic, name, value):
        if OUTLET_MODE_NAME.fullmatch(name):
            return self.set_outlet_mode(topic, OUTLET_MODE_NAME.fullmatch(name).group(1).upper(), value)
        if name == "dehumidifier_level_select":
            return self.set_dehumidifier_level(topic, value)
        path, options, _ = SELECTS[name]
        config = self.read_current(topic, value)
        if config is None:
            return
        obj = object_at_path(config, path[:-1])
        if obj is None:
            return self.publish_result(topic, value, False, reason="The device is missing from the configuration")
        code = obj.get(path[-1])
        if type(code) is not int or code not in options:
            LOG.warning("%s is not in a selectable strategy (modeType=%s), command rejected", name, code)
            return self.publish_result(topic, value, False, reason=f"Current operating mode is {mode(obj, EXHAUST_MODE)}, "
                                                           "switching is only allowed between the environment strategies, "
                                                           "changing the mode is not part of the bridge")
        desired = next(key for key, option in options.items() if option == value)
        if code == desired:
            return self.publish_result(topic, value, True, write_sent=False, before=options[code], after=options[code])
        self.apply_change(topic, value, path, desired, options[code], lambda config: number_or_none(config, path),
                    lambda read_back: options.get(read_back) if type(read_back) is int else None)

    def fresh_live_state(self):
        return (self.link is not None and self.last_devsta is not None
                and time.monotonic() - self.last_devsta <= self.timings.watchdog_s)

    def set_outlet_mode(self, topic, outlet, value):
        """Manual or Timer of an outlet: the whole object device.ps4.Ox is replaced, the stored program stays.

        Timer is only possible with an active program. For Manual the bridge carries over the current relay position from the
        live state (mOnOff 1 or missing), so the outlet does not switch during the change."""
        path = ["device", "ps4", outlet]
        config = self.read_current(topic, value)
        if config is None:
            return
        obj = object_at_path(config, path)
        if obj is None:
            return self.publish_result(topic, value, False, reason="The device is missing from the configuration")
        before = mode(obj, OUTLET_MODE)
        if outlet_choice(obj) == value:
            return self.publish_result(topic, value, True, write_sent=False, before=before, after=before)
        if value == OUTLET_MODE_CHOICES[1]:
            if not has_active_program(obj):
                return self.publish_result(topic, value, False, reason="No active schedule stored (no phase in "
                                                               "timePeriod with enabled 1), timer not selectable")
            # modeType comes first like in the app. Everything else, including mOnOff and timePeriod, stays unchanged.
            new = dict({"modeType": OUTLET_TIMER_MODE}, **{key: item for key, item in obj.items() if key != "modeType"})
        else:
            relay = self.relay.get(outlet) if self.fresh_live_state() else None
            if relay is None:
                return self.publish_result(topic, value, False, reason="No fresh live state of the outlet, the relay position "
                                                               "is unknown, switching to Manual is not safe")
            new = {key: item for key, item in obj.items() if key not in ("modeType", "mOnOff")}
            if relay:
                new["mOnOff"] = 1
        self.apply_change(topic, value, path, new, before, lambda config: object_at_path(config, path),
                    lambda read_back: None if read_back is None else mode(read_back, OUTLET_MODE))

    def set_dehumidifier_level(self, topic, value):
        """High means mLevel 1, Low means the field is missing. device.dehumidifier.level stays as it is."""
        path = ["device", "dehumidifier"]
        config = self.read_current(topic, value)
        if config is None:
            return
        obj = object_at_path(config, path)
        if obj is None:
            return self.publish_result(topic, value, False, reason="The device is missing from the configuration")
        before = level_state(obj)
        if before is None:
            return self.publish_result(topic, value, False, reason=f"mLevel has the unexpected value "
                                                           f"{obj['mLevel']!r} in the configuration, neither Low nor High")
        if value == DEHUMIDIFIER_LEVELS[1]:
            new = dict(obj, mLevel=1)
        else:
            new = {key: item for key, item in obj.items() if key != "mLevel"}
        if new == obj:
            return self.publish_result(topic, value, True, write_sent=False, before=before, after=before)
        self.apply_bus_device(topic, value, path, obj, new, before, level_state)

    def set_bus_device(self, topic, name, value):
        """Enable flag of a bus device: mOnOff 1 or remove the field. A modeType does not prevent this."""
        block = DEVICES[name[:-7] if name.endswith("_enable") else name][0]
        path = ["device", block]
        config = self.read_current(topic, value)
        if config is None:
            return
        obj = object_at_path(config, path)
        if obj is None:
            return self.publish_result(topic, value, False, reason="The device is missing from the configuration")
        new = dict(obj, mOnOff=1) if value == "ON" else {key: item for key, item in obj.items() if key != "mOnOff"}
        before = switch_state(obj)
        if new == obj:
            return self.publish_result(topic, value, True, write_sent=False, before=before, after=before)
        self.apply_bus_device(topic, value, path, obj, new, before, switch_state)

    def apply_bus_device(self, topic, value, path, old, new, before, show):
        """Replace the whole object. Iron rule: device.dehumidifier.level is never added, changed or removed."""
        if path[-1] == "dehumidifier" and old.get("level", MISSING) != new.get("level", MISSING):
            LOG.error("Internal error: %s would change device.dehumidifier.level, command rejected", topic)
            return self.publish_result(topic, value, False, reason="Internal safeguard: device.dehumidifier.level is never written")
        self.apply_change(topic, value, path, new, before, lambda config: object_at_path(config, path), show)

    def set_switch(self, topic, name, value):
        if DEVICE_SWITCH.fullmatch(name):
            return self.set_bus_device(topic, name, value)
        path = ["device", "light"] if name == "light1" else ["device", "ps4", name[-2:].upper()]
        config = self.read_current(topic, value)
        if config is None:
            return
        obj = object_at_path(config, path)
        if obj is None:
            return self.publish_result(topic, value, False, reason="The device is missing from the configuration")
        if "modeType" in obj:
            LOG.warning("%s is not in manual mode (modeType=%s), command rejected", name, obj["modeType"])
            if name == "light1":
                return self.publish_result(topic, value, False, reason="Not in manual mode (modeType set), "
                                                               "changing the mode is not part of the bridge")
            return self.publish_result(topic, value, False, reason="Not in manual mode (modeType set). The operating mode of the "
                                                           "outlet can be set to Manual first "
                                                           f"({outlet_mode_object(name[-2:].upper())})")
        # Manual ON means mOnOff=1, manual OFF means the field is missing. All other fields stay unchanged.
        if value == "ON":
            new = dict(obj, mOnOff=1)
        else:
            new = {key: item for key, item in obj.items() if key != "mOnOff"}
        before = switch_state(obj)
        if new == obj:
            return self.publish_result(topic, value, True, write_sent=False, before=before, after=before)
        self.apply_change(topic, value, path, new, before, lambda config: object_at_path(config, path), switch_state)

    # -- BLE

    def ble_session(self):
        cfg = self.cfg
        args = SimpleNamespace(adapter=cfg.adapter, address=cfg.address)
        deadline = time.monotonic() + 10 ** 9
        LOG.info("Establishing BLE connection to %s", cfg.address)
        with connection(args, deadline, self.key, self.iv, lambda process, limit: GattSession(process, limit, self)) as link:
            self.link = link
            link.on_frame = self.on_frame
            self.ble_since = time.monotonic()
            self.last_devsta = None
            self.relay = {}
            LOG.info("BLE connected, MTU %s", link.mtu)
            self.load_config()
            self.ready = True
            while not self.done:
                self.check_stop()
                try:
                    frame = link.next_frame(time.monotonic() + TICK)
                except TimeoutError:
                    frame = None
                if frame is not None:
                    self.on_frame(frame)
                self.process_commands()
                self.tick_timers()

    def ble_lost(self):
        self.ready = False
        if self.link is not None:
            LOG.info("BLE disconnected")
        self.link = None
        self.last_devsta = None
        self.relay = {}
        self.discard_commands("BLE not connected, command discarded")
        self.update_status()

    def tick_timers(self):
        now = time.monotonic()
        reference = self.ble_since if self.last_devsta is None else self.last_devsta
        if now - reference > self.timings.watchdog_s:
            raise BleSilent(f"No valid getDevSta for {now - reference:.0f} s")
        self.update_status()
        if now >= self.next_config:
            self.load_config()
        if self.once:
            if self.has_state and self.has_system and self.has_config:
                self.done = True
            elif now - self.start > self.timings.once_limit_s:
                LOG.error("Not all messages received within %.0f s (state %s, system %s, config %s)",
                          self.timings.once_limit_s, self.has_state, self.has_system, self.has_config)
                self.exit_code = 2
                self.done = True

    def fetch_config_file(self):
        """Request getConfigFile, publish it and return it. Errors: TimeoutError, ValueError, ConnectionError."""
        frame, _ = self.link.configuration(self.cfg.device_id)
        config = frame["data"]["configFile"]
        self.has_config = True
        self.next_config = time.monotonic() + self.cfg.config_interval_s
        state = build_config(config, self.cfg)
        self.publish_value("config", state)
        config_key_set = frozenset(obj for _, obj in CONFIG_ENTITIES + CONFIG_DYNAMIC if obj in state)
        if config_key_set != self.config_keys:
            self.config_keys = config_key_set
            self.send_discovery()
        return config

    def load_config(self):
        try:
            self.fetch_config_file()
        except ConnectionError:
            raise
        except (TimeoutError, ValueError) as error:
            LOG.warning("Configuration not read: %s", error)
            self.next_config = time.monotonic() + min(30.0, self.cfg.config_interval_s)

    def on_frame(self, frame):
        if frame.get("pid") != self.cfg.device_id or frame.get("code") != 200:
            return
        epoch, data = frame.get("UTC"), frame.get("data")
        if type(epoch) is not int or not isinstance(data, dict):
            return
        if frame.get("method") == "getDevSta":
            self.on_devsta(data, epoch)
        elif frame.get("method") == "getSysSta":
            self.on_syssta(data, epoch)

    def on_devsta(self, data, epoch):
        fields = device_fields(data)
        if not fields:
            return
        state = build_state(fields, epoch)
        state.update(alarm_fields(data))
        if self.last_devsta is None:
            LOG.info("First valid device status")
            self.backoff = self.timings.backoff_min_s
        self.last_devsta = time.monotonic()
        # Relay position of the outlets from exactly this getDevSta. Whatever is missing from it is unknown.
        self.relay = {outlet: state[f"outlet_{outlet.lower()}"] == "ON" for outlet in OUTLETS if f"outlet_{outlet.lower()}" in state}
        self.has_state = True
        new = {key for key in OPTIONAL if key in state} - self.seen
        self.seen |= new
        self.publish_value("state", state)
        if new:
            LOG.info("New measurements detected: %s", ", ".join(sorted(new)))
            self.send_discovery()
        self.update_status()

    def on_syssta(self, data, epoch):
        state = build_system(data, epoch)
        if state is None:
            return
        self.has_system = True
        now = time.monotonic()
        signature = json_text({key: value for key, value in state.items() if key not in ("uptime_s", "device_time_unix")})
        if signature == self.system_signature and now - self.system_time < self.timings.system_min_s:
            return
        self.system_signature, self.system_time = signature, now
        self.publish_value("system", state)
        new = {key for key in OPTIONAL_SYSTEM if key in state} - self.seen
        self.seen |= new
        if state["firmware"] != self.sw_version or new:
            self.sw_version = state["firmware"]
            self.send_discovery()


def setup_logging(verbose):
    logging.basicConfig(stream=sys.stderr, level=logging.DEBUG if verbose else logging.INFO,
                        format="%(levelname)s %(message)s")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", required=True, metavar="PATH", help="INI file, example: tools/icontrol-bridge.conf.example")
    p.add_argument("--once", action="store_true",
                   help="With --execute: connect, publish state, system, config and discovery once, then exit")
    p.add_argument("--verbose", action="store_true", help="More messages on stderr")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--execute", action="store_true")
    a = p.parse_args()
    try:
        cfg = Config(a.config)
        if not a.execute:
            print(json.dumps(preview(cfg, a.once), ensure_ascii=False))
            return 0
        setup_logging(a.verbose)
        key, iv = load_key(cfg.key_file or None)
        password = cfg.password or (read_secret(cfg.password_file, "The password file") if cfg.password_file else None)
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 2
    bridge = Bridge(cfg, key, iv, password, a.once)
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: bridge.request_stop())
    return bridge.run()


if __name__ == "__main__":
    sys.exit(main())
