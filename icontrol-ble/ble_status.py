"""Read live values from your own MH-CB43 with BlueZ directly on the Bluetooth adapter."""
import argparse
from datetime import datetime, timezone
import ipaddress
import json
import math
import os
import re
import select
import struct
import subprocess
import sys
import time


BASE = "-0000-1000-8000-00805f9b34fb"
MAC = re.compile(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}")
UNITS = {"temp": "°C", "humi": "%", "vpd": "kPa", "ppfd": "µmol/m²/s",
         "tempSoil": "°C", "humiSoil": "%", "ECSoil": "mS/cm", "co2": "ppm"}
ACTUATOR_FIELDS = {"on": 1, "level": 100, "modeType": 255}
OUTLET_FIELDS = {"on": 1, "modeType": 255}
HUMIDIFIER_FIELDS = {"on": 1, "level": 4, "modeType": 255}
DEHUMIDIFIER_FIELDS = {"on": 1, "level": 1, "modeType": 255}
BUS_GROUPS = ("ps4", "ps10", "light", "light2", "blower", "fan", "humidifier", "dehumidifier")
FRAGMENT_HEADER = struct.Struct(">HHHHHIIH")
MAX_SYSTEM_BYTES = 4096
MAX_CONFIG_BYTES = 60 * 1024
REPORT_METHODS = ("getDevSta", "getSysSta", "getConfigFile")
DEVICE_SETTINGS = ("modeType", "mOnOff", "mLevel", "level", "minSpeed", "maxSpeed", "shakeLevel",
                   "natural", "closeCO2", "darkTemp", "offTemp", "ppfdMinBrightness",
                   "ppfdMaxBrightness", "tempAdd", "tempSub", "humiAdd", "humiSub")
TIME_SETTINGS = ("enabled", "startTime", "endTime", "weekmask", "brightness", "fadeTime",
                 "times", "runTime", "pauseTime", "level", "speed")


def sensor_values(fields):
    if not isinstance(fields, dict):
        return {}
    values = {}
    for key, unit in UNITS.items():
        n = fields.get(key)
        if type(n) not in (int, float) or not -1e12 <= n <= 1e12 or not math.isfinite(n):
            continue
        if key in ("humi", "humiSoil") and not 0 <= n <= 100:
            continue
        if key in ("ppfd", "vpd", "ECSoil", "co2") and n < 0:
            continue
        values[key] = {"value": n, "unit": unit}
    return values


def status_fields(block, limits):
    if not isinstance(block, dict):
        return {}
    fields = {}
    for key, maximum in limits.items():
        value = block.get(key)
        if type(value) is int and 0 <= value <= maximum:
            fields[key] = value
    return fields


def report_sample(payload, methods, serial, received, previous, max_age, *, bus_groups=False, device_limit=514):
    limits = {"getDevSta": device_limit, "getSysSta": MAX_SYSTEM_BYTES, "getConfigFile": MAX_CONFIG_BYTES}
    if not payload.startswith(b"{") or len(payload) > max(limits[name] for name in methods):
        return None
    try:
        frame = json.loads(payload)
    except (ValueError, RecursionError):
        return None
    if not isinstance(frame, dict) or frame.get("pid") != serial:
        return None
    method = frame.get("method")
    if method not in methods or len(payload) > limits[method]:
        return None
    epoch, data = frame.get("UTC"), frame.get("data")
    if frame.get("code") != 200 or type(epoch) is not int or not isinstance(data, dict):
        return None
    last = previous.get(method)
    if not -1 <= received - epoch <= max_age or last is not None and epoch <= last:
        return None
    if method == "getDevSta":
        fields = device_fields(data, bus_groups=bus_groups)
    elif method == "getSysSta":
        fields = system_fields(data)
    else:
        fields = config_fields(data)
    if not fields:
        return None
    row = {"received_utc": datetime.fromtimestamp(received, timezone.utc).isoformat(timespec="milliseconds"),
           "device_time_unix": epoch, **fields}
    if len(methods) > 1:
        row["method"] = method
    return row


def device_fields(data, *, bus_groups=False):
    values = sensor_values(data.get("sensor"))
    lights = {}
    for key in ("light", "light2"):
        if isinstance(data.get(key), dict):
            lights[key] = status_fields(data[key], ACTUATOR_FIELDS)
    equipment = {}
    for key, label, limits in (("blower", "exhaust", ACTUATOR_FIELDS), ("fan", "fan", ACTUATOR_FIELDS),
                               ("humidifier", "humidifier", HUMIDIFIER_FIELDS),
                               ("dehumidifier", "dehumidifier", DEHUMIDIFIER_FIELDS)):
        fields = status_fields(data.get(key), limits)
        if fields:
            equipment[label] = fields
    strip = data.get("ps4")
    if isinstance(strip, dict):
        outlets = {}
        for port in ("O1", "O2", "O3", "O4"):
            fields = status_fields(strip.get(port), OUTLET_FIELDS)
            if fields:
                outlets[port] = fields
        if outlets:
            equipment["outlets"] = outlets
    day = status_fields(data.get("sensor"), {"isDayEnvTarget": 1, "isDaySensor": 1})
    if day:
        equipment["day_status"] = day
    groups = [name for name in BUS_GROUPS if isinstance(data.get(name), dict)] if bus_groups else []
    if not (values or any(lights.values()) or equipment or groups):
        return None
    if bus_groups:
        equipment["bus_groups"] = groups
    return {"sensors": values, "lights": lights, **equipment}


def sample(payload, serial, received, previous, max_age, *, bus_groups=False, byte_limit=514):
    return report_sample(payload, ("getDevSta",), serial, received, {"getDevSta": previous}, max_age,
                         bus_groups=bus_groups, device_limit=byte_limit)


def crc16_modbus(data):
    crc = 0xffff
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xa001 if crc & 1 else 0)
    return crc


class SystemFragments:
    """Separate fragment sequences, bounded in time and size, by CRC and total length."""

    def __init__(self, byte_limit=MAX_SYSTEM_BYTES, seconds=3, max_pending=1):
        self.byte_limit = byte_limit
        self.seconds = seconds
        self.max_pending = max_pending
        self.pending = {}

    def feed(self, frame, now):
        if not 22 < len(frame) <= 514:
            return None
        magic, kind, size, variant, payload_crc, total, offset, count = FRAGMENT_HEADER.unpack_from(frame)
        if (magic, kind, variant) != (0xaaaa, 3, 1):
            return None
        if size != len(frame) - 8 or count != len(frame) - FRAGMENT_HEADER.size - 2:
            return None
        if total > self.byte_limit or offset + count > total:
            return None
        if crc16_modbus(frame[:-2]) != int.from_bytes(frame[-2:], "big"):
            return None
        key = (payload_crc, total)
        if offset == 0:
            self.pending.pop(key, None)
            if len(self.pending) >= self.max_pending:
                del self.pending[next(iter(self.pending))]
            self.pending[key] = (now, bytearray())
        if key not in self.pending:
            return None
        started, body = self.pending[key]
        if now - started > self.seconds:
            del self.pending[key]
            return None
        if offset != len(body):
            return None
        body.extend(frame[FRAGMENT_HEADER.size:-2])
        if len(body) < total:
            return None
        del self.pending[key]
        if crc16_modbus(body) != payload_crc:
            return None
        return bytes(body)


def config_numbers(block, keys, *, nullable=()):
    """Output known numbers only. Missing or foreign fields are omitted."""
    values = {}
    if isinstance(block, dict):
        for key in keys:
            value = block.get(key)
            if type(value) in (int, float) and -1e12 <= value <= 1e12 and math.isfinite(value):
                values[key] = value
            elif key in nullable and key in block and value is None:
                values[key] = None
    return values


def actuator_settings(block):
    values = config_numbers(block, DEVICE_SETTINGS)
    for key in ("timePeriod", "ppfdPeriod"):
        periods = block.get(key)
        if isinstance(periods, list) and all(isinstance(period, dict) for period in periods):
            values[key] = [config_numbers(period, TIME_SETTINGS) for period in periods]
    for key, fields in (("cycleTime", (*TIME_SETTINGS, "openDur", "closeDur")),
                        ("heatingSoil", ("target", "trigger"))):
        if isinstance(block.get(key), dict):
            values[key] = config_numbers(block[key], fields)
    return values


def config_fields(data):
    config = data.get("configFile")
    if not isinstance(config, dict):
        return None
    result = {}
    targets = config.get("target")
    if isinstance(targets, dict):
        selected = {}
        for name in ("temp", "humi", "co2"):
            fields = config_numbers(targets.get(name), ("targetDay", "targetNight", "deadband"),
                                    nullable=("targetDay", "targetNight"))
            if fields:
                selected[name] = fields
        day = config_numbers(targets.get("dayTime"), ("startTime", "endTime"))
        if day:
            selected["dayTime"] = day
        if selected:
            result["target"] = selected
    devices = config.get("device")
    if isinstance(devices, dict):
        selected = {name: actuator_settings(devices[name])
                    for name in ("light", "light2", "blower", "fan", "humidifier", "dehumidifier")
                    if isinstance(devices.get(name), dict)}
        for name, count in (("ps4", 4), ("ps10", 10)):
            strip = devices.get(name)
            if isinstance(strip, dict):
                ports = ("O" + str(number) for number in range(1, count + 1))
                selected[name] = {port: actuator_settings(strip[port]) for port in ports
                                  if isinstance(strip.get(port), dict)}
        if selected:
            result["device"] = selected
    if not result:
        return None
    return {"config": result}


def config_sample(payload, serial, received, previous, max_age):
    return report_sample(payload, ("getConfigFile",), serial, received, {"getConfigFile": previous}, max_age)


def network_fields(system):
    links = {}
    for name in ("eth", "wifi", "mqtt", "bluetooth"):
        block = system.get(name)
        if not isinstance(block, dict) or type(block.get("isConnect")) is not int or block["isConnect"] not in (0, 1):
            continue
        link = {"isConnect": block["isConnect"]}
        if name in ("eth", "wifi") and link["isConnect"] == 1:
            mac = block.get("mac")
            if isinstance(mac, str) and MAC.fullmatch(mac):
                link["mac"] = mac.lower()
            address = block.get("ip")
            if isinstance(address, str):
                try:
                    link["ip"] = str(ipaddress.ip_address(address))
                except ValueError:
                    pass
        links[name] = link
    return links


def system_fields(data):
    system = data.get("sys")
    if not isinstance(system, dict) or not isinstance(system.get("ver"), str) or not system["ver"].strip():
        return None
    info = {k: system[k] for k in ("ver", "hwver", "buildTime")
            if isinstance(system.get(k), str) and 0 < len(system[k]) <= 80}
    if type(system.get("hwcode")) is int:
        info["hwcode"] = system["hwcode"]
    links = network_fields(system)
    if not links or "ver" not in info:
        return None
    return {"system": info, "network": links}


def system_sample(payload, serial, received, previous, max_age):
    return report_sample(payload, ("getSysSta",), serial, received, {"getSysSta": previous}, max_age)


class Session:
    def __init__(self, process, deadline):
        self.process = process
        self.deadline = deadline
        self.pending = b""

    def line(self, deadline):
        while b"\n" not in self.pending:
            remaining = min(deadline, self.deadline) - time.monotonic()
            if remaining <= 0 or not select.select([self.process.stdout], [], [], remaining)[0]:
                raise TimeoutError("Timed out without a matching GATT response")
            data = os.read(self.process.stdout.fileno(), 8192)
            if not data:
                raise ConnectionError("Bluetooth connection closed")
            self.pending += data
            if len(self.pending) > 32768:
                raise ValueError("Unexpected BlueZ output")
        line, _, self.pending = self.pending.partition(b"\n")
        line = re.sub(rb"\x1b\[[0-9;]*[A-Za-z]", b"", line)
        return line.decode(errors="replace").strip()

    def expect(self, command, pattern):
        self.process.stdin.write((command + "\n").encode())
        self.process.stdin.flush()
        deadline = time.monotonic() + 8
        while True:
            line = self.line(deadline)
            match = re.search(pattern, line, flags=re.I)
            if match:
                return match
            if re.search(r"Error:|connect error:|Disconnected|Invalid handle", line, re.I):
                raise ConnectionError(f"BlueZ reported an error during {command.split()[0]}")


def monitor(args):
    limit = time.monotonic() + args.duration
    command = ["stdbuf", "-oL", "gatttool", "-i", args.adapter, "-b", args.address, "-t", "public", "-I"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          env=dict(os.environ, LC_ALL="C")) as process:
        try:
            session = Session(process, limit)
            session.expect("connect", r"Connection successful")
            svc = session.expect("primary", r"attr handle: (0x[0-9a-f]+), end grp handle: (0x[0-9a-f]+) "
                                 r"uuid: 000000ff" + BASE)
            char = session.expect(f"characteristics {svc[1]} {svc[2]}",
                                  r"handle: 0x[0-9a-f]+, char properties: (0x[0-9a-f]+), "
                                  r"char value handle: (0x[0-9a-f]+), uuid: 0000ff01" + BASE)
            if not int(char[1], 16) & 0x10:
                raise ValueError("FF01 does not support notifications")
            handle = int(char[2], 16)
            descriptor = f"0x{handle + 1:04x}"
            if handle + 1 > int(svc[2], 16):
                raise ValueError("No room for the CCCD in the detected service")
            session.expect(f"char-desc {descriptor} {descriptor}",
                           r"handle: " + descriptor + r", uuid: 00002902" + BASE)
            mtu = int(session.expect("mtu 517", r"MTU was exchanged successfully: (\d+)")[1])
            if mtu <= 23:
                raise ValueError("The default MTU yields incomplete JSON on the tested model")
            # Subscribe only through the client descriptor confirmed at runtime as 0x2902.
            session.expect(f"char-write-req {descriptor} 0100", "Characteristic value was written successfully")
            notification = re.compile(r"Notification handle = 0x([0-9a-f]+) value:\s*([0-9a-f ]+)$", re.I)
            methods = ("getDevSta",)
            if args.events:
                methods = REPORT_METHODS
            elif args.config:
                methods = ("getConfigFile",)
            elif args.system_status:
                methods = ("getSysSta",)
            previous = {}
            fragments = (SystemFragments(MAX_CONFIG_BYTES, 15, max_pending=len(methods))
                         if "getConfigFile" in methods else SystemFragments())
            for _ in range(args.count):
                while True:
                    line = session.line(limit)
                    if "Disconnected" in line:
                        raise ConnectionError("Bluetooth connection lost")
                    hit = notification.search(line)
                    if hit and int(hit[1], 16) == handle:
                        payload = bytes.fromhex(hit[2])
                        if len(payload) > mtu - 3:
                            continue
                        byte_limit = mtu - 3
                        if payload.startswith(b"\xaa\xaa"):
                            payload = fragments.feed(payload, time.monotonic())
                            if payload is None:
                                continue
                            byte_limit = MAX_SYSTEM_BYTES
                        row = report_sample(payload, methods, args.device_id, time.time(), previous, args.max_age,
                                            bus_groups=args.bus_groups or args.events, device_limit=byte_limit)
                        if row:
                            previous[row.get("method", methods[0])] = row["device_time_unix"]
                            print(json.dumps(dict(row, mtu=mtu), ensure_ascii=False), flush=True)
                            break
        finally:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--address", required=True, help="Public BLE address of your own controller")
    p.add_argument("--device-id", required=True, help="Exact device ID of your own controller")
    p.add_argument("--adapter", default="hci0")
    report_group = p.add_mutually_exclusive_group()
    report_group.add_argument("--bus-groups", action="store_true", help="Additionally output the accessory groups present in the device status")
    report_group.add_argument("--config", action="store_true",
                         help="Evaluate one received getConfigFile response (passive, without a request)")
    report_group.add_argument("--events", action="store_true",
                         help="Read device, system and incoming configuration reports on one connection")
    report_group.add_argument("--system-status", action="store_true", help="Read hardware, firmware and reported connection states over BLE")
    p.add_argument("--count", type=int, default=3, help="1-100 fresh status reports")
    p.add_argument("--duration", type=int, default=40, help="Total time including connection setup, 8-600 s")
    p.add_argument("--max-age", type=int, default=15, help="Permitted age according to the device clock, 1-120 s")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--execute", action="store_true")
    a = p.parse_args()
    if not MAC.fullmatch(a.address) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", a.device_id):
        p.error("Invalid BLE address or device ID")
    if not re.fullmatch(r"hci[0-9]+", a.adapter) or not 1 <= a.count <= 100 or not 8 <= a.duration <= 600:
        p.error("Invalid adapter, count or time limit")
    if not 1 <= a.max_age <= 120:
        p.error("Permitted age is between 1 and 120 s")
    if not a.execute:
        preview = {"dry_run": True, "count": a.count, "duration_s": a.duration, "cccd": "0x2902"}
        if a.system_status:
            preview["method"] = "getSysSta"
        if a.config:
            preview["method"] = "getConfigFile"
        if a.bus_groups:
            preview["bus_groups"] = True
        if a.events:
            preview["methods"] = REPORT_METHODS
        print(json.dumps(preview))
        return 0
    try:
        monitor(a)
    except (OSError, RuntimeError, ValueError) as e:
        print(str(e), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
