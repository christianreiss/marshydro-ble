"""The BLE-MQTT bridge against a simulated broker and a simulated gatttool partner."""
import copy
import json
import logging
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import ble_command
import ble_bridge
from ble_bridge import Bridge, Config, ConfigError
from simulation import ADDRESS, APP, CONFIG, IV, KEY, DEVICE_ID, Broker, Partner, wait_for


ROOT = APP.parent
PREFIX = "icontrol/" + DEVICE_ID
STATUS = PREFIX + "/status"
# Short times so the suite stays fast. The production values are the defaults in ble_bridge.Timings.
TIMINGS = {"watchdog_s": 3, "backoff_min_s": 0.2, "backoff_max_s": 0.8, "write_interval_s": 0.3,
          "mqtt_backoff_min_s": 0.2, "mqtt_backoff_max_s": 0.5, "mqtt_keepalive_s": 5, "system_min_s": 30,
          "once_limit_s": 30, "mqtt_timeout_s": 2}
EXPECTED_STATE = {
    "temperature": 23.3, "humidity": 66, "vpd": 0.97, "day_target": "ON", "day_sensor": "ON", "light1_on": "OFF",
    "light1_level": 0, "light2_level": 0, "exhaust_level": 0, "exhaust_mode_type": 8, "fan_level": 1,
    "fan_on": "ON", "dehumidifier_level": 0, "dehumidifier_mode_type": 4, "outlet_o1": "ON", "outlet_o2": "ON",
    "outlet_o3": "ON", "outlet_o3_mode_type": 1, "outlet_o4": "ON", "exhaust_alarm": 0, "fan_alarm": 0,
    "dehumidifier_alarm": 0, "dehumidifier_water_tank_full": "OFF", "last_alarm": "2026-12-20T11:19:27+00:00",
    "last_alarm_attributes": {"id": 17, "devType": 26}}
DEFAULT_ENTITIES = {
    "sensor": {"temperature", "humidity", "vpd", "exhaust_level", "fan_level", "light1_level", "light2_level",
               "firmware", "ip", "exhaust_mode_type", "dehumidifier_level", "exhaust_mode", "outlet_o1_mode",
               "outlet_o2_mode", "outlet_o3_mode", "outlet_o4_mode", "exhaust_alarm", "fan_alarm",
               "dehumidifier_alarm", "last_alarm"},
    "binary_sensor": {"outlet_o1", "outlet_o2", "outlet_o3", "day_mode", "dehumidifier_water_tank_full",
                      "ethernet_connected", "wifi_connected", "cloud_connected"},
    "number": {"temp_day", "temp_night", "temp_deadband", "humidity_day", "humidity_night", "humidity_deadband",
               "light1_manual_level", "co2_day", "co2_night", "co2_deadband", "exhaust_wind_level", "fan_manual_level",
               "humidifier_manual_level"},
    "switch": {"outlet_o4", "light1"},
    "text": {"day_start", "day_end"},
    "select": {"exhaust_strategy", "outlet_o4_mode_select"}}
ENTITY_COUNT = sum(len(v) for v in DEFAULT_ENTITIES.values())
# Entities that only appear after the first live state or system status and are therefore missing from the preview.
DEFERRED = 9
STRATEGIES = ["Temperature priority", "Humidity priority", "Temperature and humidity"]


def ini_text(port, *, switchable_outlets="O4", light="yes", password=None, password_file=None, username="icontrol", key_path=None,
             advanced=None, host="127.0.0.1", tls="no", schedule=None, switchable_devices=None, names=None, hidden=None):
    timings = dict(TIMINGS, **(advanced or {}))
    lines_list = ["[controller]", f"address = {ADDRESS}", f"device_id = {DEVICE_ID}", "adapter = hci0"]
    if key_path:
        lines_list.append(f"key_file = {key_path}")
    lines_list += ["[mqtt]", f"host = {host}", f"port = {port}", f"username = {username}", f"tls = {tls}"]
    if password:
        lines_list.append(f"password = {password}")
    if password_file:
        lines_list.append(f"password_file = {password_file}")
    lines_list += ["[devices]", f"switchable_outlets = {switchable_outlets}", f"light_switchable = {light}", "config_interval_s = 300"]
    for option, value in (("schedule_outlets", schedule), ("switchable_devices", switchable_devices), ("outlet_names", names),
                         ("hidden", hidden)):
        if value is not None:
            lines_list.append(f"{option} = {value}")
    lines_list += ["[advanced]"] + [f"{name} = {value}" for name, value in timings.items()]
    return "\n".join(lines_list) + "\n"


class ListHandler(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines_list = []

    def emit(self, record):
        self.lines_list.append(f"{record.levelname} {record.getMessage()}")


class Rig:
    """A test rig made of broker, gatttool partner and configuration file. The bridge runs in a thread."""

    def __init__(self, test, peer_config=None, autostart=True, **ini_args):
        self.test = test
        self.temp = tempfile.TemporaryDirectory()
        test.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.broker = Broker()
        test.addCleanup(self.broker.close)
        self.partner = Partner(self.dir / "sim", peer_config)
        self.key_path = self.dir / "key"
        self.key_path.write_text(f"{KEY}\n{IV}\n")
        self.key_path.chmod(0o600)
        self.ini_args = dict({"key_path": str(self.key_path)}, **ini_args)
        self.path = self.dir / "bridge.conf"
        self.write_ini()
        env = mock.patch.dict(os.environ, {"PATH": f"{self.partner.bin}{os.pathsep}{os.environ['PATH']}"})
        env.start()
        test.addCleanup(env.stop)
        self.handler = ListHandler()
        log = logging.getLogger("icontrol-bridge")
        log.addHandler(self.handler)
        log.setLevel(logging.DEBUG)
        log.propagate = False
        test.addCleanup(log.removeHandler, self.handler)
        self.thread = self.bridge = self.exit_code = None
        self.basis = 0
        test.addCleanup(self.stop_rig)
        if autostart:
            self.start_rig()

    @property
    def logs(self):
        return "\n".join(self.handler.lines_list)

    def write_ini(self):
        self.path.write_text(ini_text(self.broker.port, **self.ini_args))
        self.path.chmod(0o600)

    def start_rig(self, wait=True):
        cfg = Config(str(self.path))
        self.bridge = Bridge(cfg, KEY.encode(), IV.encode(), cfg.password)
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        if wait:
            self.wait_online()
            # Online is already set while the configuration is still being read. The bridge only accepts commands after that.
            wait_for(lambda: self.bridge.ready, 15, "Bridge ready for commands")
            self.basis = len(self.partner.requests())

    def run(self):
        self.exit_code = self.bridge.run()

    def stop_rig(self):
        if self.thread is None:
            return
        self.bridge.request_stop()
        self.thread.join(20)
        self.test.assertFalse(self.thread.is_alive(), "Bridge did not exit")
        self.thread = None

    def wait_online(self, timeout=15):
        wait_for(lambda: self.broker.retained.get(STATUS) == "online", timeout, "Status online")

    def wait_status(self, value, timeout=15):
        wait_for(lambda: self.broker.retained.get(STATUS) == value, timeout, "Status " + value)

    def state(self):
        return self.broker.last_json(PREFIX + "/state")

    def config(self):
        return self.broker.last_json(PREFIX + "/config")

    def discovery(self, component, obj):
        text = self.broker.retained.get(f"homeassistant/{component}/icontrol_{DEVICE_ID}/{obj}/config")
        return json.loads(text) if text else None

    def wait_entities(self, count=ENTITY_COUNT, timeout=15):
        """Wait until exactly this many discovery entries are retained and all of them carry the firmware version."""
        def done():
            entries = [json.loads(t) for k, t in dict(self.broker.retained).items() if k.startswith("homeassistant/")]
            return len(entries) == count and all(e["device"].get("sw_version") == "3.8" for e in entries)
        wait_for(done, timeout, f"{count} discovery entries with firmware version")

    def command(self, kind, name, payload):
        self.broker.send(f"{PREFIX}/set/{kind}/{name}", payload)

    def results(self):
        return [json.loads(n["payload"]) for n in self.broker.topics(PREFIX + "/result")]

    def wait_results(self, count, timeout=15):
        return wait_for(lambda: len(self.results()) >= count and self.results(), timeout, f"{count} Ergebnisse")

    def barrier(self):
        """Send a harmless command afterwards: once its result is there, all earlier ones have been processed."""
        count = len(self.results())
        deadband = self.partner.config_keys()["target"]["temp"]["deadband"]
        self.command("number", "temp_deadband", str(deadband))
        return self.wait_results(count + 1)[-1]

    def write_requests(self):
        return self.partner.requests("setConfigField")


class BridgeTestCase(unittest.TestCase):
    def tearDown(self):
        # No test may end the simulated partner with a protocol error.
        for rig in getattr(self, "staende", []):
            self.assertEqual(rig.partner.error(), [])

    def rig(self, *args, **kwargs):
        rig = Rig(self, *args, **kwargs)
        self.rigs = getattr(self, "staende", []) + [rig]
        return rig


class PureFunctionsTest(unittest.TestCase):
    def fields(self, data):
        from ble_status import device_fields
        return ble_bridge.build_state(device_fields(data), 1234)

    def test_state_omits_missing_and_treats_missing_on_as_off(self):
        state = self.fields({"sensor": {"temp": 21.5}, "light": {"level": 0}, "blower": {"modeType": 8, "level": 30},
                               "ps4": {"O1": {"on": 1}, "O2": {"modeType": 1}}})
        self.assertEqual(state, {"temperature": 21.5, "light1_on": "OFF", "light1_level": 0, "exhaust_level": 30,
                                   "exhaust_mode_type": 8, "outlet_o1": "ON", "outlet_o2_mode_type": 1, "device_time_unix": 1234})
        for missing in ("humidity", "vpd", "co2", "light2_level", "fan_level", "humidifier_level", "outlet_o3",
                      "day_target"):
            self.assertNotIn(missing, state)

    def test_state_with_all_optional_blocks(self):
        state = self.fields({"sensor": {"temp": 20, "humi": 50, "vpd": 1.1, "co2": 700, "ppfd": 600, "tempSoil": 19.5,
                                          "humiSoil": 40, "ECSoil": 1.4, "isDayEnvTarget": 0, "isDaySensor": 1},
                               "light": {"on": 1, "level": 40}, "light2": {"level": 20},
                               "humidifier": {"modeType": 4, "level": 2}, "fan": {"level": 0}})
        self.assertEqual({k: state[k] for k in ("co2", "ppfd", "soil_temperature", "soil_humidity", "soil_ec")},
                         {"co2": 700, "ppfd": 600, "soil_temperature": 19.5, "soil_humidity": 40, "soil_ec": 1.4})
        self.assertEqual((state["day_target"], state["day_sensor"], state["light1_on"], state["light1_level"],
                          state["light2_level"], state["humidifier_level"], state["humidifier_mode_type"],
                          state["fan_on"]), ("OFF", "ON", "ON", 40, 20, 2, 4, "OFF"))

    def test_system_and_config(self):
        system = ble_bridge.build_system({"sys": {"ver": "3.8", "hwver": "V54", "hwcode": 2, "upTime": 77,
                                                 "eth": {"isConnect": 1, "ip": "192.0.2.7", "mac": "02:00:00:00:00:01"},
                                                 "wifi": {"isConnect": 0}, "bluetooth": {"isConnect": 1}}}, 5)
        self.assertEqual(system, {"firmware": "3.8", "hardware": "V54", "hwcode": 2, "eth_connected": True,
                                  "eth_ip": "192.0.2.7", "eth_mac": "02:00:00:00:00:01", "wifi_connected": False,
                                  "bluetooth_connected": True, "ip": "192.0.2.7", "uptime_s": 77,
                                  "device_time_unix": 5})
        self.assertIsNone(ble_bridge.build_system({"sys": {"eth": {"isConnect": 1}}}, 5))

    def test_invalid_numbers_never_end_up_in_json(self):
        class Fake:
            def __init__(self):
                self.sent = []

            def publish(self, topic, payload, retain=False):
                self.sent.append((topic, payload))

        rig = Config.__new__(Config)
        rig.topic, rig.timings = PREFIX, ble_bridge.Timings()
        bridge = Bridge.__new__(Bridge)
        bridge.cfg, bridge.mqtt, bridge.cache = rig, Fake(), {}
        with self.assertLogs("icontrol-bridge", "WARNING"):
            bridge.publish_value("config", {"temp_day": 26, "raw": {"x": float("nan")}})
        (topic, text), = bridge.mqtt.sent
        self.assertEqual(json.loads(text), {"temp_day": 26})
        self.assertNotIn("NaN", text)
        with self.assertLogs("icontrol-bridge", "ERROR"):
            bridge.publish_value("state", {"temperature": float("inf")})
        self.assertEqual(len(bridge.mqtt.sent), 1)


    def config_from(self, device=None, target=None, switchable_outlets=("O4",)):
        config = {"target": target or {}, "device": device or {}}
        return ble_bridge.build_config(config, SimpleNamespace(switchable_outlets=switchable_outlets, light_switchable=False, schedule_outlets=(), switchable_devices=()))

    def test_exhaust_mode_and_strategy(self):
        cases = [(None, "Manual", None), (1, "Timer", None), (2, "Cycle", None),
                  (7, "Environment", "Temperature priority"), (8, "Environment", "Humidity priority"),
                  (13, "Environment", "Temperature and humidity"), (3, "Unknown (3)", None), (99, "Unknown (99)", None),
                  ("8", "Unknown (8)", None), (True, "Unknown (True)", None), ([7], "Unknown ([7])", None)]
        for code, mode, strategy in cases:
            with self.subTest(code=code):
                blower = {} if code is None else {"modeType": code}
                config_keys = self.config_from({"blower": blower})
                self.assertEqual((config_keys["exhaust_mode"], config_keys["exhaust_strategy"]), (mode, strategy))
                self.assertIn("exhaust_strategy", config_keys)
        config_keys = self.config_from({})
        self.assertNotIn("exhaust_mode", config_keys)
        self.assertNotIn("exhaust_strategy", config_keys)

    def test_outlet_mode_even_without_enable(self):
        ps4 = {"O1": {"mOnOff": 1}, "O2": {"modeType": 1}, "O3": {"modeType": 2}, "O4": {"modeType": 3},
               "extra": {}}
        config_keys = self.config_from({"ps4": ps4}, switchable_outlets=())
        self.assertEqual([config_keys[f"outlet_o{n}_mode"] for n in (1, 2, 3, 4)],
                         ["Manual", "Timer", "Cycle", "Environment temperature"])
        self.assertFalse(any(key.endswith("_manuell") for key in config_keys))
        for code, text in ((4, "Environment humidity"), (5, "Unknown (5)"), (0, "Unknown (0)")):
            config_keys = self.config_from({"ps4": {"O1": {"modeType": code}}})
            self.assertEqual(config_keys["outlet_o1_mode"], text)
            self.assertNotIn("outlet_o1_manual", config_keys)
        self.assertNotIn("outlet_o2_mode", config_keys)

    def test_time_from_seconds_whole_minutes_only(self):
        for seconds, text in ((0, "00:00"), (28800, "08:00"), (27000, "07:30"), (86340, "23:59"), (60, "00:01")):
            self.assertEqual(ble_bridge.hhmm(seconds), text)
        for seconds in (28830, -60, 86400, 28800.0, True, "28800", None):
            self.assertIsNone(ble_bridge.hhmm(seconds), seconds)
        config_keys = self.config_from(target={"dayTime": {"startTime": 28830, "endTime": 72000}})
        self.assertNotIn("day_start", config_keys)
        self.assertEqual((config_keys["day_start_s"], config_keys["day_end"]), (28830, "20:00"))

    def test_config_entities_only_if_the_field_exists(self):
        cfg = SimpleNamespace(topic=PREFIX, device_id=DEVICE_ID, switchable_outlets=("O4",), light_switchable=True, schedule_outlets=(), switchable_devices=(),
                          hidden=(), outlet_names={})
        objs = lambda config_keys: {(e.component, e.obj) for e in ble_bridge.entities(cfg, config_keys=config_keys)}
        all_items = objs(None)
        for entry in ble_bridge.CONFIG_ENTITIES:
            self.assertIn(entry, all_items)
        # Before the first configuration there are none of them, not even for deleting.
        # In addition there is the mode selector of the enabled outlet, which depends on the enable setting and is therefore not in the table.
        self.assertTrue(all_items - objs(frozenset()) == set(ble_bridge.CONFIG_ENTITIES) | {("select", "outlet_o4_mode_select")})
        self.assertEqual(objs(frozenset({"co2_day"})) & set(ble_bridge.CONFIG_ENTITIES), {("number", "co2_day")})
        without = ble_bridge.removed_entities(cfg, frozenset({"co2_day"}))
        self.assertNotIn(("number", "co2_day"), without)
        self.assertEqual(len(without), len(set(without)))
        for entry in ble_bridge.CONFIG_ENTITIES:
            if entry != ("number", "co2_day"):
                self.assertIn(entry, without)
        self.assertFalse(set(ble_bridge.CONFIG_ENTITIES) & set(ble_bridge.removed_entities(cfg, None)))
        # Without the enable for the light the manual level is dropped even if the configuration has the field.
        cfg.light_switchable = False
        self.assertNotIn(("number", "light1_manual_level"), objs(frozenset({"light1_manual_level"})))
        self.assertEqual(ble_bridge.removed_entities(cfg, frozenset({"light1_manual_level"})).count(
            ("number", "light1_manual_level")), 1)


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def file(self, text, mode=0o600):
        path = Path(self.temp.name) / "bridge.conf"
        path.unlink(missing_ok=True)
        path.write_text(text)
        path.chmod(mode)
        return str(path)

    def test_valid_config_and_defaults(self):
        cfg = Config(self.file(f"[controller]\naddress = {ADDRESS}\ndevice_id = {DEVICE_ID}\n[mqtt]\nhost = broker.example\n"
                                "[devices]\nswitchable_outlets = o4, O2\nlight_switchable = yes\n"))
        self.assertEqual((cfg.adapter, cfg.port, cfg.topic, cfg.discovery, cfg.switchable_outlets, cfg.light_switchable,
                          cfg.config_interval_s), ("hci0", 1883, PREFIX, "homeassistant", ("O4", "O2"), True, 300))
        self.assertEqual((cfg.timings.watchdog_s, cfg.timings.backoff_min_s, cfg.timings.backoff_max_s), (45, 5, 60))
        self.assertEqual(Config(self.file(f"[controller]\naddress = {ADDRESS}\ndevice_id = {DEVICE_ID}\n[mqtt]\n"
                                           "host = h\ntls = yes\n")).port, 8883)

    def test_password_may_contain_semicolon_and_percent(self):
        cfg = Config(self.file(f"[controller]\naddress = {ADDRESS}\ndevice_id = {DEVICE_ID}\n[mqtt]\nhost = h\n"
                                "username = u\npassword = a;b#c%d\n"))
        self.assertEqual(cfg.password, "a;b#c%d")

    def test_errors(self):
        basis = f"[controller]\naddress = {ADDRESS}\ndevice_id = {DEVICE_ID}\n[mqtt]\nhost = h\n"
        cases = [
            ("", "address"),
            (basis.replace(ADDRESS, "xyz"), "address"),
            (basis.replace(DEVICE_ID, "a b"), "device_id"),
            (basis.replace("host = h", "host ="), "host"),
            (basis + "port = 0\n", "port"),
            (basis + "port = x\n", "port"),
            (basis + "unknown = 1\n", "Unknown option"),
            (basis + "[foreign]\na = 1\n", "Unknown section"),
            (basis + "[devices]\nswitchable_outlets = O5\n", "is not an outlet"),
            (basis + "[devices]\nswitchable_outlets = O4 ; comment\n", "is not an outlet"),
            (basis + "[devices]\nlight_switchable = maybe\n", "yes or no"),
            (basis + "[devices]\nconfig_interval_s = 1\n", "config_interval_s"),
            (basis + "prefix = /a\n", "prefix"),
            (basis + "password = x\n", "needs a username"),
            (basis + "username = u\npassword = x\npassword_file = /p\n", "mutually exclusive"),
            (basis + "[advanced]\nwatchdog_s = 0\n", "watchdog_s"),
            (basis + "[advanced]\nwatchdog_s = abc\n", "watchdog_s"),
            (basis + "[mqtt]\nhost = twice\n", "invalid"),
        ]
        for text, pattern in cases:
            with self.subTest(pattern=pattern, text=text[-40:]):
                with self.assertRaisesRegex(ConfigError, pattern):
                    Config(self.file(text))
        with self.assertRaisesRegex(ConfigError, "cannot be read"):
            Config(str(Path(self.temp.name) / "missing"))

    def test_file_with_password_must_be_private(self):
        text = f"[controller]\naddress = {ADDRESS}\ndevice_id = {DEVICE_ID}\n[mqtt]\nhost = h\nusername = u\npassword = x\n"
        for mode in (0o640, 0o604, 0o644):
            with self.assertRaisesRegex(ConfigError, "group or others"):
                Config(self.file(text, mode))
        Config(self.file(text, 0o400))
        # Without a password the file may be open (that is how the example file is in the repository).
        Config(self.file(text.replace("password = x\n", ""), 0o644))

    def test_password_file_permissions_and_content(self):
        path = Path(self.temp.name) / "pw"
        for content, mode, pattern in (("secret\n", 0o644, "group or others"), ("a\nb\n", 0o600, "exactly one"),
                                     ("\n", 0o600, "exactly one"), ("x" * 2000, 0o600, "too large")):
            path.write_text(content)
            path.chmod(mode)
            with self.assertRaisesRegex(ConfigError, pattern) as error:
                ble_bridge.read_secret(str(path), "The password file")
            self.assertNotIn("secret", str(error.exception))
        path.write_text("secret\n")
        path.chmod(0o600)
        self.assertEqual(ble_bridge.read_secret(str(path), "x"), "secret")
        with self.assertRaisesRegex(ConfigError, "cannot be opened"):
            ble_bridge.read_secret(str(path) + "x", "The password file")

    def test_example_file_unit_and_file_names(self):
        example = ROOT / "tools" / "icontrol-bridge.conf.example"
        cfg = Config(str(example))
        self.assertEqual((cfg.switchable_outlets, cfg.light_switchable), (("O4",), True))
        self.assertIsNone(cfg.password)
        unit = (ROOT / "tools" / "icontrol-bridge.service").read_text()
        line_text = next(z for z in unit.splitlines() if z.startswith("ExecStart="))
        parts = line_text.split()
        self.assertEqual(parts[1:4], ["-I", "-S", "-B"])
        self.assertEqual(Path(parts[4]).name, "ble_bridge.py")
        self.assertTrue((APP / "ble_bridge.py").is_file())
        for module_name in ("ble_status.py", "aes128.py", "ble_command.py", "mqtt_lite.py"):
            self.assertTrue((APP / module_name).is_file())
        self.assertEqual(parts[parts.index("--config") + 1], "/etc/icontrol/bridge.conf")
        for required in ("Restart=always", "RestartSec=10", "NoNewPrivileges=yes", "ProtectSystem=strict",
                        "PrivateTmp=yes", "After=bluetooth.service network-online.target"):
            self.assertIn(required, unit)


class DiscoveryTest(BridgeTestCase):
    def test_discovery_topics_content_and_availability(self):
        rig = self.rig()
        rig.wait_entities()
        found = {}
        for topic, text in rig.broker.retained.items():
            parts = topic.split("/")
            if parts[0] == "homeassistant" and parts[2] == "icontrol_EXAMPLE" and parts[4] == "config":
                found.setdefault(parts[1], set()).add(parts[3])
        self.assertEqual(found, DEFAULT_ENTITIES)
        messages = [n for n in rig.broker.topics() if n["topic"].startswith("homeassistant/")]
        self.assertTrue(all(n["retain"] for n in messages))
        ids = set()
        for topic, text in rig.broker.retained.items():
            if not topic.startswith("homeassistant/"):
                continue
            payload = json.loads(text)
            self.assertEqual(payload["availability_topic"], STATUS)
            self.assertEqual((payload["payload_available"], payload["payload_not_available"]), ("online", "offline"))
            self.assertEqual(payload["device"]["identifiers"], ["icontrol_EXAMPLE"])
            self.assertEqual((payload["device"]["name"], payload["device"]["manufacturer"], payload["device"]["model"],
                              payload["device"]["sw_version"]), ("Mars Hydro iControl", "Mars Hydro", "MH-CB43", "3.8"))
            obj = topic.split("/")[3]
            self.assertEqual(payload["unique_id"], "icontrol_EXAMPLE_" + obj)
            ids.add(payload["unique_id"])
            self.assertIn(payload["state_topic"].rsplit("/", 1)[1], ("state", "system", "config"))
            self.assertRegex(payload["value_template"], r"^\{\{ (value_json\.[a-z0-9_]+( \| default\('None', true\))?"
                                                     r"|'ON' if value_json\.[a-z0-9_]+ else 'OFF') \}\}$")
            replacement = json.dumps(payload, ensure_ascii=False, allow_nan=False)
            self.assertNotIn("NaN", replacement)
        self.assertEqual(len(ids), ENTITY_COUNT)

    def test_entity_details(self):
        rig = self.rig()
        rig.wait_entities()
        g = lambda comp, obj: json.loads(rig.broker.retained[f"homeassistant/{comp}/icontrol_EXAMPLE/{obj}/config"])
        temperature = g("sensor", "temperature")
        self.assertEqual((temperature["device_class"], temperature["unit_of_measurement"], temperature["state_class"],
                          temperature["name"], temperature["state_topic"]),
                         ("temperature", "°C", "measurement", "Temperature", PREFIX + "/state"))
        self.assertEqual(g("sensor", "humidity")["device_class"], "humidity")
        vpd = g("sensor", "vpd")
        self.assertEqual((vpd["unit_of_measurement"], vpd["state_class"], "device_class" in vpd), ("kPa", "measurement", False))
        for obj in ("firmware", "ip", "exhaust_mode_type"):
            self.assertEqual(g("sensor", obj)["entity_category"], "diagnostic")
        self.assertEqual(g("sensor", "firmware")["state_topic"], PREFIX + "/system")
        self.assertEqual(g("binary_sensor", "outlet_o1")["device_class"], "power")
        self.assertEqual(g("binary_sensor", "day_mode")["value_template"], "{{ value_json.day_target }}")
        switch_payload = g("switch", "outlet_o4")
        self.assertEqual((switch_payload["command_topic"], switch_payload["state_topic"], switch_payload["payload_on"],
                          switch_payload["payload_off"], switch_payload["value_template"], switch_payload["name"]),
                         (PREFIX + "/set/switch/outlet_o4", PREFIX + "/state", "ON", "OFF",
                          "{{ value_json.outlet_o4 }}", "Outlet O4"))
        self.assertEqual(g("switch", "light1")["command_topic"], PREFIX + "/set/switch/light1")
        number = g("number", "humidity_day")
        self.assertEqual((number["min"], number["max"], number["step"], number["mode"], number["unit_of_measurement"],
                          number["command_topic"], number["state_topic"]),
                         (20, 95, 1, "box", "%", PREFIX + "/set/number/humidity_day", PREFIX + "/config"))
        self.assertEqual((g("number", "temp_deadband")["min"], g("number", "temp_deadband")["max"]), (1, 10))
        self.assertEqual((g("number", "light1_manual_level")["min"], g("number", "light1_manual_level")["max"]), (10, 100))
        for obj, (low, high, unit) in {"co2_day": (300, 2000, "ppm"), "co2_night": (300, 2000, "ppm"),
                                             "co2_deadband": (10, 500, "ppm"), "exhaust_wind_level": (25, 100, "%"),
                                             "fan_manual_level": (1, 10, None),
                                             "humidifier_manual_level": (1, 4, None)}.items():
            with self.subTest(obj=obj):
                number = g("number", obj)
                self.assertEqual((number["min"], number["max"], number["step"], number["mode"], number["state_topic"],
                                  number["command_topic"], number["value_template"], number.get("unit_of_measurement")),
                                 (low, high, 1, "box", PREFIX + "/config", f"{PREFIX}/set/number/{obj}",
                                  "{{ value_json.%s }}" % obj, unit))
        for obj, name in (("day_start", "Day start"), ("day_end", "Day end")):
            with self.subTest(obj=obj):
                text = g("text", obj)
                self.assertEqual((text["name"], text["min"], text["max"], text["mode"], text["state_topic"],
                                  text["command_topic"], text["value_template"]),
                                 (name, 5, 5, "text", PREFIX + "/config", f"{PREFIX}/set/text/{obj}",
                                  "{{ value_json.%s }}" % obj))
                self.assertEqual(text["pattern"], "^([01][0-9]|2[0-3]):[0-5][0-9]$")
                for good in ("00:00", "08:00", "19:59", "23:59"):
                    self.assertTrue(re.match(text["pattern"], good), good)
                for bad in ("24:00", "8:00", "08:60", "08:00:30", "0800", ""):
                    self.assertFalse(re.match(text["pattern"], bad), bad)
        select_payload = g("select", "exhaust_strategy")
        self.assertEqual((select_payload["name"], select_payload["options"], select_payload["state_topic"], select_payload["command_topic"]),
                         ("Exhaust strategy", STRATEGIES, PREFIX + "/config",
                          PREFIX + "/set/select/exhaust_strategy"))
        # If it holds null (manual, timer, cycle), the template must deliver "None" so Home Assistant shows unknown.
        self.assertEqual(select_payload["value_template"], "{{ value_json.exhaust_strategy | default('None', true) }}")
        for obj, name in (("exhaust_mode", "Exhaust mode"), ("outlet_o1_mode", "Outlet O1 mode"),
                             ("outlet_o4_mode", "Outlet O4 mode")):
            with self.subTest(obj=obj):
                sensor = g("sensor", obj)
                self.assertEqual((sensor["name"], sensor["entity_category"], sensor["state_topic"],
                                  sensor["value_template"]),
                                 (name, "diagnostic", PREFIX + "/config", "{{ value_json.%s }}" % obj))
                for missing in ("state_class", "unit_of_measurement", "device_class"):
                    self.assertNotIn(missing, sensor)
        self.assertEqual(g("sensor", "exhaust_mode_type")["name"], "Exhaust mode type")
        # A switchable outlet does not additionally appear as a binary_sensor. The old entry is cleared.
        self.assertNotIn("homeassistant/binary_sensor/icontrol_EXAMPLE/outlet_o4/config", rig.broker.retained)
        self.assertIn("", [n["payload"] for n in rig.broker.topics(
            "homeassistant/binary_sensor/icontrol_EXAMPLE/outlet_o4/config")])
        self.assertNotIn("homeassistant/switch/icontrol_EXAMPLE/outlet_o1/config", rig.broker.retained)

    def test_without_enables_there_are_no_switches(self):
        rig = self.rig(switchable_outlets="", light="no")
        # Two switches, the light manual level and the mode selector of the outlet are dropped, in return the binary sensor for outlet O4 appears.
        rig.wait_entities(ENTITY_COUNT - 4 + 1)
        kinds = {t.split("/")[1] for t in rig.broker.retained if t.startswith("homeassistant/")}
        self.assertEqual(kinds, {"sensor", "binary_sensor", "number", "text", "select"})
        self.assertIn("homeassistant/binary_sensor/icontrol_EXAMPLE/outlet_o4/config", rig.broker.retained)
        self.assertNotIn("homeassistant/number/icontrol_EXAMPLE/light1_manual_level/config", rig.broker.retained)

    def test_optional_sensors_are_added_later(self):
        rig = self.rig()
        topic = "homeassistant/sensor/icontrol_EXAMPLE/{}/config"
        for obj in ("co2", "ppfd", "soil_ec", "humidifier_level"):
            self.assertNotIn(topic.format(obj), rig.broker.retained)
        rig.partner.control(sensor_extra={"co2": 800, "ppfd": 550, "tempSoil": 21.5, "humiSoil": 40, "ECSoil": 1.2},
                              humidifier=True)
        wait_for(lambda: topic.format("humidifier_level") in rig.broker.retained, 10, "humidifier sensor")
        state = rig.state()
        self.assertEqual((state["co2"], state["ppfd"], state["soil_temperature"], state["soil_humidity"],
                          state["soil_ec"], state["humidifier_level"], state["humidifier_mode_type"]),
                         (800, 550, 21.5, 40, 1.2, 2, 4))
        co2 = json.loads(rig.broker.retained[topic.format("co2")])
        self.assertEqual((co2["device_class"], co2["unit_of_measurement"]), ("carbon_dioxide", "ppm"))
        for obj in ("ppfd", "soil_temperature", "soil_humidity", "soil_ec"):
            self.assertIn(topic.format(obj), rig.broker.retained)


class PublishTest(BridgeTestCase):
    def test_state_system_config_and_status(self):
        rig = self.rig()
        wait_for(lambda: rig.broker.last(PREFIX + "/system") and rig.broker.last(PREFIX + "/config"),
              10, "system and configuration")
        for suffix in ("status", "state", "system", "config"):
            topic = f"{PREFIX}/{suffix}"
            self.assertTrue(all(n["retain"] for n in rig.broker.topics(topic)), topic)
        state = rig.state()
        self.assertIsInstance(state.pop("device_time_unix"), int)
        self.assertEqual(state, EXPECTED_STATE)
        system = rig.broker.last_json(PREFIX + "/system")
        self.assertEqual(system, {"firmware": "3.8", "hardware": "V54", "hwcode": 2, "eth_connected": True,
                                  "eth_ip": "192.0.2.7", "eth_mac": "02:00:00:00:00:01", "wifi_connected": False,
                                  "mqtt_connected": False, "bluetooth_connected": True, "ip": "192.0.2.7",
                                  "uptime_s": 123456, "device_time_unix": system["device_time_unix"]})
        config = rig.config()
        raw = config.pop("raw")
        self.assertEqual(raw, CONFIG)
        self.assertEqual(config, {
            "temp_day": 26, "temp_night": 22, "temp_deadband": 3, "humidity_day": 65, "humidity_night": 40,
            "humidity_deadband": 8, "light1_manual_level": 10, "co2_day": 800, "co2_night": 800, "co2_deadband": 100,
            "exhaust_wind_level": 25, "fan_manual_level": 1, "humidifier_manual_level": 1,
            "day_start_s": 28800, "day_end_s": 72000, "day_start": "08:00", "day_end": "20:00",
            "exhaust_strategy": "Humidity priority", "exhaust_mode": "Environment",
            "outlet_o1_mode": "Manual", "outlet_o2_mode": "Manual", "outlet_o3_mode": "Timer",
            "outlet_o4_mode": "Manual", "outlet_o4_manual": True, "outlet_o4_mode_select": "Manual",
            "light1_manual": True})
        # The will of the connection is set to offline and retained.
        connection = rig.broker.connections[0]
        self.assertEqual(connection["will"], {"topic": STATUS, "payload": "offline"})
        self.assertTrue(connection["will_retain"])
        self.assertEqual(connection["client_id"], "icontrol-EXAMPLE")

    def test_foreign_and_invalid_messages_are_discarded(self):
        rig = self.rig()
        rig.partner.control(foreign=True)
        n = len(rig.broker.topics(PREFIX + "/state"))
        wait_for(lambda: len(rig.broker.topics(PREFIX + "/state")) >= n + 6, 10, "further states")
        for message_item in rig.broker.topics(PREFIX + "/state"):
            state = json.loads(message_item["payload"])
            self.assertEqual((state["temperature"], state["humidity"], state["light1_level"]), (23.3, 66, 0))

    def test_non_fragmented_messages(self):
        rig = self.rig(autostart=False)
        rig.partner.control(fragmented=False)
        rig.start_rig()
        self.assertEqual(rig.state()["humidity"], 66)

    def test_system_is_not_published_on_every_message(self):
        rig = self.rig()
        n = len(rig.broker.topics(PREFIX + "/state"))
        wait_for(lambda: len(rig.broker.topics(PREFIX + "/state")) >= n + 8, 10, "states")
        self.assertEqual(len(rig.broker.topics(PREFIX + "/system")), 1)

    def test_password_and_key_never_appear_in_log(self):
        rig = self.rig(password="Secret-Password-42")
        rig.wait_online()
        connection = rig.broker.connections[0]
        self.assertEqual((connection["username"], connection["password"]), ("icontrol", "Secret-Password-42"))
        rig.stop_rig()
        for secret in ("Secret-Password-42", KEY, IV):
            self.assertNotIn(secret, rig.logs)
            self.assertFalse(any(secret in n["payload"] for n in rig.broker.topics()))


class NumberTest(BridgeTestCase):
    def test_setting_number_single_field_request_with_readback(self):
        rig = self.rig()
        rig.command("number", "humidity_day", "66")
        (result,) = rig.wait_results(1)
        self.assertEqual({k: result[k] for k in ("command", "value", "ok", "before", "after", "code", "write_sent")},
                         {"command": "number/humidity_day", "value": 66, "ok": True, "before": 65, "after": 66,
                          "code": 200, "write_sent": True})
        requests = rig.partner.events("request")[rig.basis:]
        self.assertEqual([a["request"]["method"] for a in requests],
                         ["getConfigFile", "setConfigField", "getConfigFile"])
        self.assertEqual(requests[1]["raw"],
                         '{"method":"setConfigField","params":{"pid":"EXAMPLE","keyPath":["target","humi",'
                         '"targetDay"],"targetDay":66}}')
        self.assertEqual(rig.partner.config_keys()["target"]["humi"]["targetDay"], 66)
        self.assertEqual(rig.partner.connections(), 1)
        wait_for(lambda: rig.config()["humidity_day"] == 66, 5, "new configuration published")
        self.assertEqual(rig.config()["raw"]["target"]["humi"]["targetDay"], 66)

    def test_number_with_decimal_zero_and_all_keys(self):
        rig = self.rig()
        for number, (name, value) in enumerate((("temp_day", "27.0"), ("temp_night", "21"), ("temp_deadband", "4"),
                                                ("humidity_night", "45"), ("humidity_deadband", "9"),
                                                ("light1_manual_level", "30")), 1):
            rig.command("number", name, value)
            self.assertTrue(rig.wait_results(number)[-1]["ok"], rig.results())
        targets = rig.partner.config_keys()
        self.assertEqual((targets["target"]["temp"], targets["target"]["humi"]["targetNight"],
                          targets["target"]["humi"]["deadband"], targets["device"]["light"]["mLevel"]),
                         ({"targetDay": 27, "targetNight": 21, "deadband": 4}, 45, 9, 30))
        self.assertTrue(all(type(a["params"][a["params"]["keyPath"][-1]]) is int for a in rig.write_requests()))
        self.assertEqual(len(rig.write_requests()), 6)

    def test_number_already_equal_sends_nothing(self):
        rig = self.rig()
        rig.command("number", "humidity_day", "65")
        (result,) = rig.wait_results(1)
        self.assertEqual((result["ok"], result["write_sent"], result["before"], result["after"]),
                         (True, False, 65, 65))
        self.assertEqual(rig.write_requests(), [])

    def test_invalid_numbers_are_rejected_without_request(self):
        rig = self.rig()
        cases = [("temp_day", "30.5", "integers"), ("temp_day", "abc", "integers"),
                  ("temp_day", "1e1", "integers"), ("temp_day", "", "integers"), ("temp_day", "nan", "integers"),
                  ("temp_day", "9", "outside"), ("temp_day", "41", "outside"), ("temp_deadband", "0", "outside"),
                  ("temp_deadband", "11", "outside"), ("humidity_day", "96", "outside"),
                  ("humidity_night", "19", "outside"), ("humidity_deadband", "21", "outside"),
                  ("light1_manual_level", "101", "outside"), ("light1_manual_level", "-5", "outside")]
        for name, value, reason in cases:
            rig.command("number", name, value)
        results = rig.wait_results(len(cases))
        for (name, value, reason), result in zip(cases, results):
            with self.subTest(name=name, value=value):
                self.assertFalse(result["ok"])
                self.assertEqual(result["command"], "number/" + name)
                self.assertIn(reason, result["reason"])
        rig.barrier()
        self.assertEqual(rig.write_requests(), [])

    def test_unknown_topics_and_payloads_are_ignored_and_logged(self):
        rig = self.rig()
        broker = rig.broker
        broker.send(PREFIX + "/set/number/unknown", "5")
        broker.send(PREFIX + "/set/switch/outlet_o9", "ON")
        broker.send(PREFIX + "/set/foo", "1")
        broker.send(PREFIX + "/set/number/temp_day/extra", "1")
        broker.send(PREFIX + "/set/number/temp_day", b"\xff\xfe")
        broker.send(PREFIX + "/set/number/temp_day", b"1" * 40)
        self.assertTrue(rig.barrier()["ok"])
        self.assertEqual(len(rig.results()), 1)
        self.assertEqual(rig.write_requests(), [])
        self.assertEqual(rig.logs.count("ignored"), 6)

    def test_retained_command_is_ignored(self):
        rig = self.rig(autostart=False)
        rig.broker.retained[PREFIX + "/set/number/temp_day"] = "30"
        rig.start_rig()
        rig.barrier()
        self.assertEqual(rig.write_requests(), [])
        self.assertEqual(rig.partner.config_keys()["target"]["temp"]["targetDay"], 26)
        self.assertIn("Retained command", rig.logs)

    def test_code_not_200_is_an_error_without_retry(self):
        rig = self.rig()
        rig.partner.control(code=400)
        rig.command("number", "humidity_day", "66")
        (result,) = rig.wait_results(1)
        self.assertEqual((result["ok"], result["code"], result["before"], result["after"]), (False, 400, 65, 65))
        self.assertIn("rejects", result["reason"])
        rig.barrier()
        self.assertEqual(len(rig.write_requests()), 1)
        self.assertEqual(rig.partner.config_keys()["target"]["humi"]["targetDay"], 65)

    def test_without_ack_there_is_no_retry(self):
        rig = self.rig()
        rig.partner.control(no_reply=True)
        with mock.patch.object(ble_command, "REPLY_SECONDS", 1.0):
            rig.command("number", "humidity_day", "66")
            (result,) = rig.wait_results(1)
            rig.barrier()
        self.assertFalse(result["ok"])
        self.assertIn("No acknowledgement", result["reason"])
        self.assertEqual(len(rig.write_requests()), 1)
        self.assertEqual(rig.partner.connections(), 1)

    def test_readback_deviates(self):
        rig = self.rig()
        original = rig.bridge.fetch_config_file
        counter = {"n": 0}

        def tampered():
            config = original()
            counter["n"] += 1
            if counter["n"] == 2:  # the read-back after writing still shows the old value
                config["target"]["humi"]["targetDay"] = 65
            return config

        rig.bridge.fetch_config_file = tampered
        rig.command("number", "humidity_day", "66")
        (result,) = rig.wait_results(1)
        self.assertFalse(result["ok"])
        self.assertIn("differs", result["reason"])
        self.assertEqual((result["code"], result["before"], result["after"]), (200, 65, 65))
        self.assertEqual(len(rig.write_requests()), 1)

    def test_minimum_interval_between_write_requests(self):
        rig = self.rig()
        rig.command("number", "temp_day", "27")
        rig.command("number", "temp_night", "21")
        rig.wait_results(2)
        timings = [e["time"] for e in rig.partner.events("request") if e["request"]["method"] == "setConfigField"]
        self.assertEqual(len(timings), 2)
        self.assertGreaterEqual(timings[1] - timings[0], 0.28)


    def test_messages_during_a_request_are_not_lost(self):
        rig = self.rig()
        # Only the messages the partner interleaves between acknowledgement and reply still arrive.
        rig.partner.control(devsta_s=1000, syssta_s=1000)
        rig.partner.wait_tick(1000)
        n = len(rig.broker.topics(PREFIX + "/state"))
        rig.command("number", "humidity_day", "66")
        rig.wait_results(1)
        # One state per request (getConfigFile, setConfigField, getConfigFile) came from the wait path.
        wait_for(lambda: len(rig.broker.topics(PREFIX + "/state")) >= n + 3, 5, "states from the wait path")

    def test_mqtt_keepalive_runs_while_waiting_for_a_reply(self):
        rig = self.rig(advanced={"mqtt_keepalive_s": 1, "watchdog_s": 10})
        # No more messages of its own: only the keepalive keeps the connection alive while waiting.
        rig.partner.control(no_reply=True, devsta_s=1000, syssta_s=1000, noise=False)
        rig.partner.wait_tick(1000)
        pings = rig.broker.pings
        with mock.patch.object(ble_command, "REPLY_SECONDS", 2.5):
            rig.command("number", "humidity_day", "66")
            (result,) = rig.wait_results(1)
        self.assertFalse(result["ok"])
        self.assertGreaterEqual(rig.broker.pings - pings, 3)
        self.assertEqual(rig.broker.connection_count(), 1)

    def test_config_is_re_read_periodically(self):
        rig = self.rig()
        n = len(rig.partner.requests("getConfigFile"))
        rig.bridge.next_config = time.monotonic()
        wait_for(lambda: len(rig.partner.requests("getConfigFile")) == n + 1, 10, "second configuration request")
        wait_for(lambda: len(rig.broker.topics(PREFIX + "/config")) >= 2, 5, "configuration published again")
        self.assertGreater(rig.bridge.next_config - time.monotonic(), 290)


def raw_request(path, value):
    """The expected plain text of a single-field request, as the partner logs it after decrypting."""
    return json.dumps({"method": "setConfigField", "params": {"pid": DEVICE_ID, "keyPath": path, path[-1]: value}},
                      separators=(",", ":"))


def config_with(mutation):
    config = copy.deepcopy(CONFIG)
    mutation(config)
    return config


class NewNumbersTest(BridgeTestCase):
    def test_co2_wind_level_and_manual_levels_set_one_field_each(self):
        rig = self.rig()
        cases = [("co2_day", "900", ["target", "co2", "targetDay"], 800), ("co2_night", "700", ["target", "co2", "targetNight"], 800),
                  ("co2_deadband", "50", ["target", "co2", "deadband"], 100),
                  ("exhaust_wind_level", "60", ["device", "blower", "maxSpeed"], 25),
                  ("fan_manual_level", "5", ["device", "fan", "mLevel"], 1),
                  ("humidifier_manual_level", "3", ["device", "humidifier", "mLevel"], 1)]
        for index, (name, payload, path, before) in enumerate(cases, 1):
            with self.subTest(name=name):
                rig.command("number", name, payload)
                result = rig.wait_results(index)[-1]
                self.assertEqual({k: result[k] for k in ("command", "value", "ok", "before", "after", "code",
                                                           "write_sent")},
                                 {"command": "number/" + name, "value": int(payload), "ok": True, "before": before,
                                  "after": int(payload), "code": 200, "write_sent": True})
                request = rig.partner.events("request")
                self.assertEqual([a["raw"] for a in request if a["request"]["method"] == "setConfigField"][-1],
                                 raw_request(path, int(payload)))
                wait_for(lambda: rig.config()[name] == int(payload), 5, name + " in the config topic")
        target = rig.partner.config_keys()
        self.assertEqual(target["target"]["co2"], {"targetDay": 900, "targetNight": 700, "deadband": 50})
        self.assertEqual(target["device"]["blower"], dict(CONFIG["device"]["blower"], maxSpeed=60))
        self.assertEqual((target["device"]["fan"], target["device"]["humidifier"]),
                         (dict(CONFIG["device"]["fan"], mLevel=5), dict(CONFIG["device"]["humidifier"], mLevel=3)))
        self.assertEqual(len(rig.write_requests()), 6)

    def test_limits_of_the_new_numbers(self):
        rig = self.rig()
        cases = [("co2_day", "299"), ("co2_day", "2001"), ("co2_night", "0"), ("co2_deadband", "9"),
                  ("co2_deadband", "501"), ("exhaust_wind_level", "24"), ("exhaust_wind_level", "101"),
                  ("fan_manual_level", "0"), ("fan_manual_level", "11"), ("humidifier_manual_level", "0"),
                  ("humidifier_manual_level", "5"), ("co2_day", "800.5")]
        for name, value in cases:
            rig.command("number", name, value)
        for (name, value), result in zip(cases, rig.wait_results(len(cases))):
            with self.subTest(name=name, value=value):
                self.assertFalse(result["ok"])
                self.assertIn("outside" if value != "800.5" else "integers", result["reason"])
        rig.barrier()
        self.assertEqual(rig.write_requests(), [])
        # The limits themselves are valid.
        for name, value in (("co2_day", "300"), ("co2_night", "2000"), ("exhaust_wind_level", "100"),
                           ("fan_manual_level", "10"), ("humidifier_manual_level", "4")):
            count = len(rig.results())
            rig.command("number", name, value)
            self.assertTrue(rig.wait_results(count + 1)[-1]["ok"], name)

    def test_same_value_sends_nothing(self):
        rig = self.rig()
        for name, value in (("co2_day", "800"), ("exhaust_wind_level", "25"), ("fan_manual_level", "1"),
                           ("humidifier_manual_level", "1")):
            rig.command("number", name, value)
        for result in rig.wait_results(4):
            self.assertEqual((result["ok"], result["write_sent"]), (True, False))
        self.assertEqual(rig.write_requests(), [])

    def test_missing_fields_without_discovery_delete_old_entries_and_reject(self):
        def without(config):
            del config["device"]["humidifier"]
            del config["device"]["fan"]
            del config["device"]["blower"]
            del config["target"]["co2"]
            config["device"]["light"] = {}
            config["target"]["dayTime"] = {"startTime": 28800}

        absent = [("number", "humidifier_manual_level"), ("number", "fan_manual_level"), ("number", "co2_day"),
                    ("number", "co2_night"), ("number", "co2_deadband"), ("number", "light1_manual_level"),
                    ("number", "exhaust_wind_level"), ("select", "exhaust_strategy"), ("sensor", "exhaust_mode"),
                    ("text", "day_end")]
        rig = self.rig(peer_config=config_with(without), autostart=False)
        # An earlier version created entries that the broker still retains.
        topic = "homeassistant/{}/icontrol_EXAMPLE/{}/config"
        for component, obj in absent:
            rig.broker.retained[topic.format(component, obj)] = "{}"
        rig.start_rig()
        rig.wait_entities(ENTITY_COUNT - len(absent))
        for component, obj in absent:
            self.assertNotIn(topic.format(component, obj), rig.broker.retained)
            self.assertIn("", [n["payload"] for n in rig.broker.topics(topic.format(component, obj))])
        for component, obj in (("number", "temp_day"), ("text", "day_start"), ("sensor", "outlet_o1_mode")):
            self.assertIsNotNone(rig.discovery(component, obj), obj)
        config_keys = rig.config()
        for key_path in ("humidifier_manual_level", "fan_manual_level", "co2_day", "light1_manual_level",
                           "exhaust_wind_level", "exhaust_strategy", "exhaust_mode", "day_end"):
            self.assertNotIn(key_path, config_keys)
        commands = [("number", "humidifier_manual_level", "2"), ("number", "fan_manual_level", "3"),
                   ("number", "co2_day", "900"), ("number", "light1_manual_level", "50"), ("number", "exhaust_wind_level", "40"),
                   ("select", "exhaust_strategy", "Humidity priority"), ("text", "day_start", "07:00")]
        for kind, name, value in commands:
            rig.command(kind, name, value)
        for (kind, name, _), result in zip(commands, rig.wait_results(len(commands))):
            with self.subTest(command=name):
                self.assertFalse(result["ok"])
                self.assertEqual(result["command"], f"{kind}/{name}")
                self.assertRegex(result["reason"], "missing")
        rig.barrier()
        self.assertEqual(rig.write_requests(), [])
        self.assertEqual(rig.partner.config_keys(), config_with(without))

    def test_new_field_in_config_creates_the_entity(self):
        rig = self.rig(peer_config=config_with(lambda config: config["device"].pop("humidifier")))
        rig.wait_entities(ENTITY_COUNT - 1)
        self.assertIsNone(rig.discovery("number", "humidifier_manual_level"))
        state = rig.partner.state()
        state["config"]["device"]["humidifier"] = {"modeType": 4, "mLevel": 2}
        rig.partner.write("state.json", state)
        n = rig.partner.connections()
        rig.partner.control(drop=n)
        wait_for(lambda: rig.discovery("number", "humidifier_manual_level"), 15, "discovery after new configuration")
        rig.wait_online()
        wait_for(lambda: rig.config().get("humidifier_manual_level") == 2, 10, "value in the config topic")
        rig.command("number", "humidifier_manual_level", "4")
        self.assertTrue(rig.wait_results(1)[-1]["ok"])
        self.assertEqual(rig.partner.config_keys()["device"]["humidifier"], {"modeType": 4, "mLevel": 4})


class TextTest(BridgeTestCase):
    def test_day_times_set_with_seconds_value_in_single_field_request(self):
        rig = self.rig()
        rig.command("text", "day_start", "07:30")
        result = rig.wait_results(1)[-1]
        self.assertEqual({k: result[k] for k in ("command", "value", "ok", "before", "after", "code", "write_sent")},
                         {"command": "text/day_start", "value": "07:30", "ok": True, "before": "08:00",
                          "after": "07:30", "code": 200, "write_sent": True})
        rig.command("text", "day_end", "21:15")
        self.assertTrue(rig.wait_results(2)[-1]["ok"])
        rig.command("text", "day_start", "00:00")
        self.assertTrue(rig.wait_results(3)[-1]["ok"])
        rig.command("text", "day_end", "23:59")
        result = rig.wait_results(4)[-1]
        self.assertEqual((result["ok"], result["before"], result["after"]), (True, "21:15", "23:59"))
        self.assertEqual([a["raw"] for a in rig.partner.events("request") if a["request"]["method"] == "setConfigField"],
                         [raw_request(["target", "dayTime", "startTime"], 27000),
                          raw_request(["target", "dayTime", "endTime"], 76500),
                          raw_request(["target", "dayTime", "startTime"], 0),
                          raw_request(["target", "dayTime", "endTime"], 86340)])
        self.assertEqual(rig.partner.config_keys()["target"]["dayTime"], {"startTime": 0, "endTime": 86340})
        wait_for(lambda: rig.config()["day_end"] == "23:59", 5, "config topic")
        config_keys = rig.config()
        self.assertEqual((config_keys["day_start"], config_keys["day_start_s"], config_keys["day_end_s"]), ("00:00", 0, 86340))

    def test_invalid_times_are_rejected_without_request(self):
        rig = self.rig()
        cases = ["24:00", "8:00", "08:00:30", "0800", "08:60", "ab:cd", "", "08.00", "-8:00", "08:0", "２０:００"]
        for value in cases:
            rig.command("text", "day_start", value)
        for value, result in zip(cases, rig.wait_results(len(cases))):
            with self.subTest(value=value):
                self.assertFalse(result["ok"])
                self.assertEqual((result["command"], result["value"]), ("text/day_start", value))
                self.assertIn("HH:MM", result["reason"])
        rig.barrier()
        self.assertEqual(rig.write_requests(), [])

    def test_start_equal_end_is_rejected(self):
        rig = self.rig()
        rig.command("text", "day_start", "20:00")
        rig.command("text", "day_end", "08:00")
        for result in rig.wait_results(2):
            self.assertFalse(result["ok"])
            self.assertIn("must not be equal", result["reason"])
        self.assertEqual(rig.write_requests(), [])
        self.assertEqual(rig.partner.config_keys()["target"]["dayTime"], CONFIG["target"]["dayTime"])

    def test_same_time_sends_nothing(self):
        rig = self.rig()
        rig.command("text", "day_start", "08:00")
        rig.command("text", "day_end", " 20:00 ")
        for result in rig.wait_results(2):
            self.assertEqual((result["ok"], result["write_sent"]), (True, False))
        self.assertEqual(rig.write_requests(), [])

    def test_code_not_200_for_a_time(self):
        rig = self.rig()
        rig.partner.control(code=400)
        rig.command("text", "day_end", "21:00")
        (result,) = rig.wait_results(1)
        self.assertEqual((result["ok"], result["code"], result["before"], result["after"]),
                         (False, 400, "20:00", "20:00"))
        rig.barrier()
        self.assertEqual(len(rig.write_requests()), 1)


class SelectTest(BridgeTestCase):
    def test_switching_between_environment_strategies_is_a_single_field_request(self):
        rig = self.rig()
        rig.command("select", "exhaust_strategy", "Temperature and humidity")
        result = rig.wait_results(1)[-1]
        self.assertEqual({k: result[k] for k in ("command", "value", "ok", "before", "after", "code", "write_sent")},
                         {"command": "select/exhaust_strategy", "value": "Temperature and humidity", "ok": True,
                          "before": "Humidity priority", "after": "Temperature and humidity", "code": 200,
                          "write_sent": True})
        (request,) = rig.write_requests()
        self.assertEqual(request, {"method": "setConfigField", "params": {
            "pid": DEVICE_ID, "keyPath": ["device", "blower", "modeType"], "modeType": 13}})
        self.assertEqual(rig.partner.config_keys()["device"]["blower"], dict(CONFIG["device"]["blower"], modeType=13))
        wait_for(lambda: rig.config()["exhaust_strategy"] == "Temperature and humidity", 5, "config topic")
        self.assertEqual(rig.config()["exhaust_mode"], "Environment")
        rig.command("select", "exhaust_strategy", "Temperature priority")
        result = rig.wait_results(2)[-1]
        self.assertEqual((result["ok"], result["before"], result["after"]),
                         (True, "Temperature and humidity", "Temperature priority"))
        self.assertEqual(rig.write_requests()[1]["params"]["modeType"], 7)
        rig.command("select", "exhaust_strategy", "Humidity priority")
        self.assertTrue(rig.wait_results(3)[-1]["ok"])
        self.assertEqual(rig.partner.config_keys()["device"]["blower"], CONFIG["device"]["blower"])

    def test_same_strategy_sends_nothing(self):
        rig = self.rig()
        rig.command("select", "exhaust_strategy", "Humidity priority")
        (result,) = rig.wait_results(1)
        self.assertEqual((result["ok"], result["write_sent"], result["before"], result["after"]),
                         (True, False, "Humidity priority", "Humidity priority"))
        self.assertEqual(rig.write_requests(), [])

    def test_from_manual_timer_cycle_and_unknown_mode_is_rejected(self):
        for mode_type, mode in ((None, "Manual"), (1, "Timer"), (2, "Cycle"), (3, "Unknown (3)")):
            with self.subTest(mode_type=mode_type):
                def set(config, mode_type=mode_type):
                    if mode_type is None:
                        del config["device"]["blower"]["modeType"]
                    else:
                        config["device"]["blower"]["modeType"] = mode_type

                rig = self.rig(peer_config=config_with(set))
                rig.wait_entities()
                rig.command("select", "exhaust_strategy", "Humidity priority")
                (result,) = rig.wait_results(1)
                self.assertFalse(result["ok"])
                self.assertIn(f"Current operating mode is {mode}", result["reason"])
                self.assertIn("changing the mode", result["reason"])
                rig.barrier()
                self.assertEqual(rig.write_requests(), [])
                self.assertEqual(rig.partner.config_keys(), config_with(set))
                config_keys = rig.config()
                self.assertIn("exhaust_strategy", config_keys)
                self.assertIsNone(config_keys["exhaust_strategy"])
                self.assertEqual(config_keys["exhaust_mode"], mode)
                # The selection stays in Home Assistant and shows unknown there.
                self.assertIsNotNone(rig.discovery("select", "exhaust_strategy"))
                self.assertIn('"exhaust_strategy":null', rig.broker.last(PREFIX + "/config"))

    def test_unknown_options_are_rejected(self):
        rig = self.rig()
        cases = ["Humidity-Priority", "humidity-priority", "Manual", "Timer", "7", "Environment", "Temperature priority "
                  "Humidity", "Priority"]
        for value in cases:
            rig.command("select", "exhaust_strategy", value)
        for value, result in zip(cases, rig.wait_results(len(cases))):
            with self.subTest(value=value):
                self.assertFalse(result["ok"])
                self.assertIn("Unknown option", result["reason"])
        rig.barrier()
        self.assertEqual(rig.write_requests(), [])

    def test_new_command_kinds_unknown_is_ignored_and_logged(self):
        rig = self.rig()
        broker = rig.broker
        broker.send(PREFIX + "/set/select/unknown", "Humidity priority")
        broker.send(PREFIX + "/set/text/unknown", "08:00")
        broker.send(PREFIX + "/set/text/day_start/extra", "08:00")
        broker.send(PREFIX + "/set/mode/exhaust", "8")
        broker.send(PREFIX + "/set/select/exhaust_strategy", b"Humidity priority\xe4")
        broker.send(PREFIX + "/set/text/day_start", b"\xff\xfe")
        self.assertTrue(rig.barrier()["ok"])
        self.assertEqual(len(rig.results()), 1)
        self.assertEqual(rig.write_requests(), [])
        self.assertEqual(rig.logs.count("ignored"), 6)
        self.assertIn("Unknown key select/unknown ignored", rig.logs)

    def test_select_without_ble_is_discarded(self):
        rig = self.rig(autostart=False)
        rig.partner.control(connect_fail_until=1000)
        rig.start_rig(wait=False)
        wait_for(lambda: rig.broker.last(STATUS) is not None, 10, "MQTT connected")
        rig.command("select", "exhaust_strategy", "Humidity priority")
        rig.command("text", "day_start", "07:00")
        for result in rig.wait_results(2):
            self.assertFalse(result["ok"])
            self.assertIn("BLE not connected", result["reason"])


class SwitchTest(BridgeTestCase):
    def test_outlet_o4_off_and_on_whole_object(self):
        rig = self.rig()
        before = json.loads(json.dumps(CONFIG["device"]["ps4"]["O4"]))
        rig.command("switch", "outlet_o4", "OFF")
        (result,) = rig.wait_results(1)
        self.assertEqual((result["ok"], result["value"], result["before"], result["after"], result["code"],
                          result["command"]), (True, "OFF", "ON", "OFF", 200, "switch/outlet_o4"))
        without = {k: v for k, v in before.items() if k != "mOnOff"}
        (request,) = rig.write_requests()
        self.assertEqual(request, {"method": "setConfigField",
                                   "params": {"pid": DEVICE_ID, "keyPath": ["device", "ps4", "O4"], "O4": without}})
        self.assertNotIn("mOnOff", request["params"]["O4"])
        self.assertEqual(rig.partner.config_keys()["device"]["ps4"]["O4"], without)
        # The switch in Home Assistant follows the live state, not the confirmation.
        wait_for(lambda: rig.state()["outlet_o4"] == "OFF", 10, "Livezustand AUS")
        rig.command("switch", "outlet_o4", "ON")
        result = rig.wait_results(2)[-1]
        self.assertEqual((result["ok"], result["before"], result["after"]), (True, "OFF", "ON"))
        self.assertEqual(rig.write_requests()[1]["params"]["O4"], dict(without, mOnOff=1))
        for field in ("tempAdd", "humiAdd", "cycleTime", "timePeriod"):
            self.assertEqual(rig.partner.config_keys()["device"]["ps4"]["O4"][field], before[field])
        wait_for(lambda: rig.state()["outlet_o4"] == "ON", 10, "Livezustand EIN")
        self.assertEqual(rig.partner.config_keys()["device"]["ps4"]["O1"], CONFIG["device"]["ps4"]["O1"])

    def test_light_on_and_off(self):
        rig = self.rig()
        rig.command("switch", "light1", "ON")
        self.assertTrue(rig.wait_results(1)[-1]["ok"])
        self.assertEqual(rig.write_requests()[0]["params"],
                         {"pid": DEVICE_ID, "keyPath": ["device", "light"], "light": {"mLevel": 10, "mOnOff": 1}})
        wait_for(lambda: (rig.state()["light1_on"], rig.state()["light1_level"]) == ("ON", 10), 10, "light on")
        rig.command("switch", "light1", "OFF")
        result = rig.wait_results(2)[-1]
        self.assertEqual((result["ok"], result["before"], result["after"]), (True, "ON", "OFF"))
        self.assertEqual(rig.write_requests()[1]["params"]["light"], {"mLevel": 10})
        wait_for(lambda: (rig.state()["light1_on"], rig.state()["light1_level"]) == ("OFF", 0), 10, "light off")

    def test_already_in_wanted_state_sends_nothing(self):
        rig = self.rig()
        rig.command("switch", "outlet_o4", "ON")
        rig.command("switch", "light1", "OFF")
        results = rig.wait_results(2)
        self.assertEqual([(e["ok"], e["write_sent"]) for e in results], [(True, False), (True, False)])
        self.assertEqual(rig.write_requests(), [])

    def test_payload_case_insensitivity(self):
        rig = self.rig()
        rig.command("switch", "outlet_o4", "off")
        self.assertTrue(rig.wait_results(1)[-1]["ok"])
        rig.command("switch", "outlet_o4", "AN")
        result = rig.wait_results(2)[-1]
        self.assertFalse(result["ok"])
        self.assertEqual(len(rig.write_requests()), 1)

    def test_outlet_with_modeType_is_rejected(self):
        rig = self.rig(switchable_outlets="O3,O4")
        rig.command("switch", "outlet_o3", "OFF")
        (result,) = rig.wait_results(1)
        self.assertFalse(result["ok"])
        self.assertIn("manual mode", result["reason"])
        self.assertEqual(rig.write_requests(), [])
        self.assertIn("WARNING outlet_o3 is not in manual mode", rig.logs)
        self.assertEqual(rig.partner.config_keys()["device"]["ps4"]["O3"], CONFIG["device"]["ps4"]["O3"])
        wait_for(lambda: rig.config().get("outlet_o3_manual") is False, 5, "mode in the config topic")

    def test_not_enabled_outlet_and_light_are_rejected(self):
        rig = self.rig(light="no")
        rig.command("switch", "outlet_o2", "OFF")
        rig.command("switch", "light1", "ON")
        rig.command("number", "light1_manual_level", "50")
        results = rig.wait_results(3)
        for result in results:
            self.assertFalse(result["ok"])
            self.assertIn("is not enabled for switching commands", result["reason"])
        self.assertEqual(rig.write_requests(), [])
        self.assertEqual(rig.partner.config_keys()["device"], CONFIG["device"])

    def test_code_not_200_when_switching(self):
        rig = self.rig()
        rig.partner.control(code=500)
        rig.command("switch", "outlet_o4", "OFF")
        (result,) = rig.wait_results(1)
        self.assertEqual((result["ok"], result["code"], result["after"]), (False, 500, "ON"))
        rig.barrier()
        self.assertEqual(len(rig.write_requests()), 1)


class ConnectionTest(BridgeTestCase):
    def test_ble_drop_offline_then_online_with_new_config(self):
        rig = self.rig()
        state = rig.partner.state()
        state["config"]["target"]["humi"]["targetDay"] = 71
        rig.partner.write("state.json", state)
        n = rig.partner.connections()
        rig.partner.control(drop=n)
        rig.wait_status("offline")
        self.assertIn("offline", [m["payload"] for m in rig.broker.topics(STATUS)])
        rig.wait_online()
        self.assertEqual(rig.partner.connections(), n + 1)
        wait_for(lambda: rig.config()["humidity_day"] == 71, 10, "new configuration after reconnect")
        self.assertEqual([m["payload"] for m in rig.broker.topics(STATUS)], ["offline", "online", "offline", "online"])

    def test_gatttool_dies_silently(self):
        rig = self.rig()
        n = rig.partner.connections()
        rig.partner.control(die_on=n)
        rig.wait_status("offline")
        rig.wait_online()
        self.assertEqual(rig.partner.connections(), n + 1)

    def test_watchdog_reconnects_after_missing_getdevsta(self):
        rig = self.rig(advanced={"watchdog_s": 1.5})
        n = rig.partner.connections()
        rig.partner.control(mute=n)
        start = time.monotonic()
        rig.wait_status("offline")
        self.assertGreaterEqual(time.monotonic() - start, 0.8)
        rig.wait_online()
        self.assertEqual(rig.partner.connections(), n + 1)
        self.assertIn("No valid getDevSta", rig.logs)

    def test_backoff_grows_to_maximum_and_resets(self):
        rig = self.rig(autostart=False)
        rig.partner.control(connect_fail_until=4)
        rig.start_rig(wait=False)
        rig.wait_online()
        timings = [e["time"] for e in rig.partner.events("connection_failed")]
        self.assertEqual(len(timings), 4)
        intervals = [b - a for a, b in zip(timings, timings[1:])]
        for interval, minimum in zip(intervals, (0.2, 0.4, 0.8)):
            self.assertGreaterEqual(interval, minimum - 0.02)
        self.assertEqual(rig.bridge.backoff, 0.2)

    def test_command_without_ble_is_discarded_and_reported(self):
        rig = self.rig(autostart=False)
        rig.partner.control(connect_fail_until=1000)
        rig.start_rig(wait=False)
        wait_for(lambda: len(rig.partner.events("connection_failed")) >= 1, 10, "BLE-Fehlschlag")
        wait_for(lambda: rig.broker.last(STATUS) is not None, 10, "MQTT connected")
        rig.command("switch", "outlet_o4", "OFF")
        rig.command("number", "temp_day", "27")
        results = rig.wait_results(2)
        for result in results:
            self.assertFalse(result["ok"])
            self.assertIn("BLE not connected", result["reason"])
        self.assertEqual(rig.broker.retained[STATUS], "offline")
        rig.partner.control(connect_fail_until=0)
        rig.wait_online()
        # Discarded commands are not made up for.
        rig.barrier()
        self.assertEqual(rig.write_requests(), [])

    def test_ble_drop_mid_command_does_not_retry(self):
        rig = self.rig()
        n = rig.partner.connections()
        rig.partner.control(drop_on_request=n)
        rig.command("number", "humidity_day", "66")
        (result,) = rig.wait_results(1)
        self.assertFalse(result["ok"])
        self.assertIn("not repeated", result["reason"])
        rig.wait_online()
        rig.barrier()
        self.assertEqual(len(rig.write_requests()), 1)
        self.assertEqual(rig.partner.config_keys()["target"]["humi"]["targetDay"], 65)

    def test_mqtt_drop_reconnect_with_discovery_status_and_last_state(self):
        rig = self.rig()
        wait_for(lambda: rig.broker.last(PREFIX + "/system"), 10, "System")
        # The discovery of the connection indicators follows the system topic, only after that is the first connection complete.
        wait_for(lambda: rig.discovery("binary_sensor", "cloud_connected"), 10, "discovery of the connection indicators")
        rig.broker.reject = 2
        rig.broker.cut()
        wait_for(lambda: rig.broker.connection_count() >= 2, 10, "second MQTT connection")
        self.assertEqual(rig.broker.attempts, 4)
        wait_for(lambda: any(n["connection"] == 2 and n["topic"] == STATUS for n in rig.broker.topics()), 10,
              "status after reconnect")
        # The will of the first connection was offline, then online comes from the second.
        self.assertEqual([(n["payload"], n["will"]) for n in rig.broker.topics(STATUS)],
                         [("offline", False), ("online", False), ("offline", True), ("online", False)])
        for suffix in ("system", "config"):
            wait_for(lambda: any(n["connection"] == 2 for n in rig.broker.topics(f"{PREFIX}/{suffix}")), 10, suffix)
        wait_for(lambda: any(n["connection"] == 2 for n in rig.broker.topics(PREFIX + "/state")), 10, "state")
        second_item = {n["topic"] for n in rig.broker.topics() if n["connection"] == 2 and n["topic"].startswith("homeassistant/")}
        first_item = {n["topic"] for n in rig.broker.topics() if n["connection"] == 1 and n["topic"].startswith("homeassistant/")}
        self.assertEqual(first_item, second_item)
        self.assertEqual(rig.broker.connections[1]["subscriptions"], [PREFIX + "/set/#"])
        self.assertEqual(rig.broker.retained[STATUS], "online")
        # Commands go through again afterwards.
        rig.command("number", "humidity_day", "66")
        self.assertTrue(rig.wait_results(1)[-1]["ok"])

    def test_ble_keeps_working_while_broker_is_missing(self):
        rig = self.rig()
        rig.broker.reject = 1000
        rig.broker.cut()
        wait_for(lambda: rig.broker.attempts >= 3, 10, "retries")
        wait_for(lambda: rig.partner.events("request") and rig.bridge.mqtt is None, 5, "BLE without MQTT")
        rig.broker.reject = 0
        wait_for(lambda: rig.broker.connection_count() >= 2, 10, "broker back")
        wait_for(lambda: any(n["connection"] == 2 for n in rig.broker.topics(PREFIX + "/state")), 10, "state")
        rig.wait_online()
        self.assertEqual(rig.partner.connections(), 1)


class ProcessTest(unittest.TestCase):
    """The bridge as its own process, as systemd starts it."""

    def build_rig(self, **ini_args):
        rig = Rig(self, autostart=False, **ini_args)
        env = {"PATH": f"{rig.partner.bin}{os.pathsep}/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1",
               "LC_ALL": "C.UTF-8"}
        return rig, env

    def start(self, rig, env, *options, isolated=True):
        switch_payload = ["-I", "-S", "-B"] if isolated else ["-B"]
        process = subprocess.Popen([sys.executable, *switch_payload, str(APP / "ble_bridge.py"), "--config", str(rig.path),
                                    *options], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: process.poll() is None and (process.kill(), process.wait()))
        return process

    def test_once_publishes_everything_and_exits_cleanly(self):
        rig, env = self.build_rig()
        process = self.start(rig, env, "--execute", "--once")
        output, error = process.communicate(timeout=40)
        self.assertEqual(process.returncode, 0, error)
        wait_for(lambda: rig.broker.connections[0]["closed"], 5, "MQTT connection to")
        retained = rig.broker.retained
        for suffix in ("state", "system", "config"):
            self.assertIn(f"{PREFIX}/{suffix}", retained)
        self.assertEqual(json.loads(retained[PREFIX + "/state"])["temperature"], 23.3)
        self.assertEqual(json.loads(retained[PREFIX + "/config"])["raw"], CONFIG)
        self.assertEqual(json.loads(retained["homeassistant/sensor/icontrol_EXAMPLE/firmware/config"])["device"][
                             "sw_version"], "3.8")
        self.assertEqual(sum(t.startswith("homeassistant/") for t in retained), ENTITY_COUNT)
        self.assertEqual([m["payload"] for m in rig.broker.topics(STATUS)], ["offline", "online", "offline"])
        self.assertTrue(rig.broker.connections[0]["clean_exit"])
        self.assertFalse(any(n["will"] for n in rig.broker.topics()))
        self.assertEqual(rig.partner.requests("setConfigField"), [])
        self.assertNotIn(KEY, error + output)
        self.assertEqual(rig.partner.error(), [])

    def test_once_without_broker_or_without_ble_exits_with_2(self):
        rig, env = self.build_rig()
        rig.broker.close()
        process = self.start(rig, env, "--execute", "--once")
        output, error = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 2, error)
        self.assertIn("unreachable", error)
        rig2, env2 = self.build_rig()
        rig2.partner.control(connect_fail_until=100)
        process = self.start(rig2, env2, "--execute", "--once")
        output, error = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 2, error)
        wait_for(lambda: rig2.broker.connections[0]["closed"], 5, "MQTT connection to")
        self.assertEqual([m["payload"] for m in rig2.broker.topics(STATUS)][-1], "offline")

    def stop_with(self, index):
        rig, env = self.build_rig()
        process = self.start(rig, env, "--execute")
        rig.wait_online()
        process.send_signal(index)
        output, error = process.communicate(timeout=20)
        self.assertEqual(process.returncode, 0, error)
        wait_for(lambda: rig.broker.connections[0]["closed"], 5, "MQTT connection to")
        self.assertEqual(rig.broker.retained[STATUS], "offline")
        self.assertTrue(rig.broker.connections[0]["clean_exit"])
        self.assertEqual(rig.broker.topics(STATUS)[-1]["will"], False)
        self.assertEqual(rig.partner.error(), [])

    def test_sigterm_publishes_offline_and_exits(self):
        self.stop_with(signal.SIGTERM)

    def test_sigint_publishes_offline_and_exits(self):
        self.stop_with(signal.SIGINT)

    def test_preview_opens_neither_connections_nor_secret_files(self):
        rig, env = self.build_rig(password_file="/does/not/exist/mqtt.password", key_path="/does/not/exist/ble.key",
                                 host="mqtt.invalid")
        # The path to the key file is in the configuration, the files do not exist.
        for options in ((), ("--dry-run",), ("--once",), ("--dry-run", "--once")):
            with self.subTest(options=options):
                process = self.start(rig, env, *options)
                output, error = process.communicate(timeout=20)
                self.assertEqual(process.returncode, 0, error)
                preview = json.loads(output)
                self.assertIs(preview["dry_run"], True)
                self.assertEqual(preview["once"], "--once" in options)
                self.assertEqual(preview["config"]["mqtt"]["password"], "from file")
                self.assertEqual(preview["config"]["mqtt"]["base_topic"], PREFIX)
                self.assertEqual(preview["config"]["devices"]["switchable_outlets"], ["O4"])
                objs = {(e["component"], e["object_id"]) for e in preview["entities"]}
                self.assertIn(("switch", "outlet_o4"), objs)
                self.assertNotIn(("binary_sensor", "outlet_o4"), objs)
                self.assertEqual(len(objs), len(preview["entities"]))
                self.assertIn("co2", preview["entities_deferred"])
                # Level, alarms and connection indicators only appear after they first show up in the state or system topic.
                self.assertEqual(len(objs), ENTITY_COUNT - DEFERRED)
                for new in (("text", "day_start"), ("text", "day_end"), ("select", "exhaust_strategy"),
                            ("number", "co2_day"), ("number", "humidifier_manual_level"), ("sensor", "exhaust_mode"),
                            ("sensor", "outlet_o3_mode")):
                    self.assertIn(new, objs)
                self.assertEqual(preview["numbers"]["temp_day"], {"min": 10, "max": 40})
                self.assertEqual(preview["numbers"]["co2_deadband"], {"min": 10, "max": 500})
                self.assertEqual(preview["numbers"]["exhaust_wind_level"], {"min": 25, "max": 100})
                self.assertEqual(preview["texts"]["day_start"], {"pattern": "([01][0-9]|2[0-3]):[0-5][0-9]"})
                self.assertEqual(preview["selects"], {"exhaust_strategy": STRATEGIES,
                                                       "outlet_o4_mode_select": ["Manual", "Timer"]})
                self.assertIn("humidifier_manual_level", preview["after_config"])
                self.assertEqual(preview["topics"]["commands"], PREFIX + "/set/#")
        self.assertEqual(rig.broker.attempts, 0)
        self.assertEqual(rig.partner.connections(), 0)

    def test_preview_shows_no_password(self):
        rig, env = self.build_rig(password="Secret-Password-42")
        process = self.start(rig, env)
        output, error = process.communicate(timeout=20)
        self.assertEqual(process.returncode, 0, error)
        self.assertNotIn("Secret-Password-42", output + error)
        self.assertEqual(json.loads(output)["config"]["mqtt"]["password"], "set")

    def test_config_errors_exit_with_2(self):
        rig, env = self.build_rig()
        rig.path.write_text("[controller]\naddress = kaputt\n")
        for options in ((), ("--execute",)):
            process = self.start(rig, env, *options)
            output, error = process.communicate(timeout=20)
            self.assertEqual((process.returncode, output), (2, ""))
            self.assertIn("address", error)
        rig, env = self.build_rig(key_path="/does/not/exist/ble.key")
        process = self.start(rig, env, "--execute")
        output, error = process.communicate(timeout=20)
        self.assertEqual((process.returncode, output), (2, ""))
        self.assertEqual(rig.broker.attempts, 0)
        rig, env = self.build_rig()
        (rig.dir / "pw").write_text("secret\n")
        (rig.dir / "pw").chmod(0o644)
        rig.ini_args["password_file"] = str(rig.dir / "pw")
        rig.write_ini()
        process = self.start(rig, env, "--execute")
        output, error = process.communicate(timeout=20)
        self.assertEqual((process.returncode, output), (2, ""))
        self.assertIn("group or others", error)
        self.assertNotIn("secret", error)
        self.assertEqual(rig.broker.attempts, 0)
        process = subprocess.run([sys.executable, "-B", str(APP / "ble_bridge.py")], capture_output=True, text=True,
                                 env=env, timeout=20)
        self.assertEqual(process.returncode, 2)

    def test_password_file_is_read(self):
        rig, env = self.build_rig()
        pw = rig.dir / "mqtt.password"
        pw.write_text("File-Password\n")
        pw.chmod(0o600)
        rig.ini_args["password_file"] = str(pw)
        rig.write_ini()
        process = self.start(rig, env, "--execute", "--once", isolated=False)
        output, error = process.communicate(timeout=40)
        self.assertEqual(process.returncode, 0, error)
        self.assertEqual(rig.broker.connections[0]["password"], "File-Password")
        self.assertNotIn("File-Password", output + error)


if __name__ == "__main__":
    unittest.main()
