"""The CLI entry point talks to a synthetic BlueZ process on stdin/stdout."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


APP = Path(__file__).resolve().parents[1]
# Differing handles force the real service and descriptor lookup in the client.
GATTTOOL_STUB = r'''
import json, os, sys, time
suffix = "-0000-1000-8000-00805f9b34fb"
scenario = os.environ["ICONTROL_TEST_SCENARIO"]
steps = [
    ("connect", "Connection successful"),
    ("primary", "attr handle: 0x0050, end grp handle: 0x0060 uuid: 000000ff" + suffix),
    ("characteristics 0x0050 0x0060",
     "handle: 0x0051, char properties: 0x10, char value handle: 0x0052, uuid: 0000ff01" + suffix),
    ("char-desc 0x0053 0x0053", "handle: 0x0053, uuid: 00002902" + suffix),
    ("mtu 517", "MTU was exchanged successfully: " + ("23" if scenario == "small" else "500")),
    ("char-write-req 0x0053 0100", "Characteristic value was written successfully"),
]
for command, reply in steps:
    actual = sys.stdin.readline().strip()
    if actual != command:
        sys.exit("Error: Unexpected client command " + actual)
    if scenario == "descriptor" and command.startswith("char-desc"):
        print("Error: Invalid handle", flush=True)
        sys.exit(0)
    print(reply, flush=True)
if scenario == "drop":
    print("Disconnected", flush=True)
    sys.exit(0)
now = int(time.time())
if scenario == "events":
    from ble_status import FRAGMENT_HEADER, crc16_modbus
    def report(method, data, pid="EXAMPLE"):
        return json.dumps({"method":method, "pid":pid, "code":200, "UTC":now, "data":data}).encode()
    def fragments(body):
        checksum = crc16_modbus(body)
        for start in range(0, len(body), 200):
            part = body[start:start + 200]
            header = FRAGMENT_HEADER.pack(0xaaaa, 3, 14 + len(part), 1, checksum, len(body), start, len(part))
            chunk = header + part
            yield chunk + crc16_modbus(chunk).to_bytes(2, "big")
    def notify(payload):
        print("Notification handle = 0x0052 value: " + payload.hex(" "), flush=True)
    values = {"sensor":{"humi":59}, "dehumidifier":{"modeType":4, "level":0}}
    device = report("getDevSta", values)
    system = list(fragments(report("getSysSta", {"sys":{"ver":"3.8", "bluetooth":{"isConnect":1}},
                                                "padding":"." * 220})))
    config = list(fragments(report("getConfigFile", {"configFile":{"target":{"humi":{"targetDay":65}}},
                                                     "padding":"." * 4300})))
    for frame in fragments(report("getDevSta", {"sensor":{"humi":41}, "padding":"." * 4200})):
        notify(frame)
    notify(config[0])
    notify(system[0])
    notify(report("getDevSta", {"sensor":{"humi":42}}, "FOREIGN"))
    notify(device)
    notify(device)
    for frame in system[1:] + config[1:]:
        notify(frame)
    sys.stdin.read()
    sys.exit(0)
if scenario in ("system", "accessories", "config"):
    from ble_status import FRAGMENT_HEADER, crc16_modbus
    for stamp in (now - 1, now):
        message = {"method":"getSysSta","code":200,"pid":"EXAMPLE","UTC":stamp,
                   "data":{"sys":{"ver":"3.8","eth":{"isConnect":1,"ip":"192.0.2.7"}}}}
        if scenario == "accessories":
            message["method"] = "getDevSta"
            message["data"] = {"humidifier":{}, "dehumidifier":{"level":0},
                               "ps4":{"O1":{"on":1}}, "filler":"x" * 520}
        if scenario == "config":
            message["method"] = "getConfigFile"
            message["data"] = {"configFile": {"target": {"humi": {"targetDay": 60, "deadband": 10}},
                               "device": {"ps4": {"O4": {"modeType": 3}}},
                               "extra": "x" * 4300}}
        body = json.dumps(message).encode()
        for offset in range(0, len(body), 80):
            part = body[offset:offset + 80]
            frame = FRAGMENT_HEADER.pack(0xaaaa, 3, 14 + len(part), 1, crc16_modbus(body),
                                         len(body), offset, len(part)) + part
            frame += crc16_modbus(frame).to_bytes(2, "big")
            print("Notification handle = 0x0052 value: " + frame.hex(" "), flush=True)
    sys.stdin.read()
    sys.exit(0)
def emit(pid, epoch, handle):
    frame = {"method":"getDevSta", "code":200, "pid":pid, "UTC":epoch, "data":{"sensor":{"temp":21.5}}}
    print("Notification handle = " + handle + " value: " + json.dumps(frame).encode().hex(" "), flush=True)
print("Notification handle = 0x0052 value: a0 00 ff", flush=True)
emit("FOREIGN", now, "0x0052")
emit("EXAMPLE", now - 100, "0x0052")
emit("EXAMPLE", now, "0x0054")
emit("EXAMPLE", now - 1, "0x0052")
emit("EXAMPLE", now - 1, "0x0052")
emit("EXAMPLE", now, "0x0052")
sys.stdin.read()
'''


class RadioFlowTest(unittest.TestCase):
    def run_client(self, scenario, *options):
        with tempfile.TemporaryDirectory() as temp:
            fake = Path(temp) / "gatttool"
            fake.write_text("#!/usr/bin/env python3\n" + GATTTOOL_STUB)
            fake.chmod(0o700)
            env = dict(os.environ, PATH=temp + os.pathsep + os.environ["PATH"], PYTHONPATH=str(APP),
                       PYTHONDONTWRITEBYTECODE="1", ICONTROL_TEST_SCENARIO=scenario)
            return subprocess.run([sys.executable, "-B", str(APP / "ble_status.py"),
                                   "--address", "00:00:00:00:00:01", "--device-id", "EXAMPLE",
                                   "--count", "2", "--duration", "10", *options, "--execute"],
                                  env=env, capture_output=True, text=True, timeout=14)

    def test_differing_handles_and_fresh_values(self):
        result = self.run_client("normal")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["mtu"] == 500 and r["sensors"]["temp"]["value"] == 21.5 for r in rows))
        self.assertGreater(rows[1]["device_time_unix"], rows[0]["device_time_unix"])

    def test_fragmented_system_status_via_ble_cli(self):
        result = self.run_client("system", "--system-status")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([r["system"]["ver"] for r in rows], ["3.8"] * 2)
        self.assertEqual([r["network"]["eth"]["ip"] for r in rows], ["192.0.2.7"] * 2)
        self.assertGreater(rows[1]["device_time_unix"], rows[0]["device_time_unix"])

    def test_accessories_in_fragmented_device_status(self):
        result = self.run_client("accessories", "--bus-groups")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row["bus_groups"], ["ps4", "humidifier", "dehumidifier"])
            self.assertEqual(row["outlets"]["O1"], {"on": 1})
            self.assertEqual(row["dehumidifier"], {"level": 0})
            self.assertNotIn("filler", str(row))

    def test_large_config_reply_in_read_path(self):
        result = self.run_client("config", "--config")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [json.loads(line)["config"] for line in result.stdout.splitlines()]
        self.assertEqual(len(rows), 2)
        for config in rows:
            self.assertEqual(config, {"target": {"humi": {"targetDay": 60, "deadband": 10}},
                                      "device": {"ps4": {"O4": {"modeType": 3}}}})

    def test_events_one_connection_one_device_second(self):
        result = self.run_client("events", "--events", "--count", "3")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([r["method"] for r in rows], ["getDevSta", "getSysSta", "getConfigFile"])
        self.assertEqual(len({r["device_time_unix"] for r in rows}), 1)
        self.assertEqual(rows[0]["sensors"]["humi"]["value"], 59)
        self.assertEqual(rows[0]["bus_groups"], ["dehumidifier"])
        self.assertEqual(rows[1]["system"]["ver"], "3.8")
        self.assertEqual(rows[2]["config"]["target"]["humi"]["targetDay"], 65)

    def test_default_mtu_wrong_descriptor_and_disconnect(self):
        for scenario, message in (("small", "default MTU"), ("descriptor", "char-desc"),
                                  ("drop", "connection lost")):
            with self.subTest(scenario=scenario):
                result = self.run_client(scenario)
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)
                self.assertEqual(result.stdout, "")
