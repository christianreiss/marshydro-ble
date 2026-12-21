"""Encrypted requests: frame building, key sources, path validation and the whole flow against a simulated gatttool peer."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import aes128
import ble_command
from ble_status import FRAGMENT_HEADER, crc16_modbus


APP = Path(__file__).resolve().parents[1]
# Made-up values that have nothing to do with the real device.
KEY = "TestKeyNumber001"
IV = "TestVector000001"
DEVICE_ID = "EXAMPLE"
CONFIG = {
    "target": {"humi": {"targetDay": 65, "targetNight": 50, "deadband": 10},
               "temp": {"targetDay": 26, "targetNight": 22, "deadband": 3},
               "dayTime": {"startTime": 28800, "endTime": 72000}},
    "device": {"dehumidifier": {"modeType": 4, "mOnOff": 1, "mLevel": 1, "level": 1},
               "ps4": {"O4": {"modeType": 1, "timePeriod": [{"enabled": 1, "startTime": 28800}]}}},
    "extra": "x" * 700,
}
# The peer decrypts every frame with the test key and checks frames, CRCs and JSON.
GATTTOOL_STUB = r'''
import json, os, sys, time
from aes128 import decrypt_cbc, encrypt_cbc
from ble_status import FRAGMENT_HEADER, crc16_modbus
SUFFIX = "-0000-1000-8000-00805f9b34fb"
KEY, IV = b"TestKeyNumber001", b"TestVector000001"
scenario = os.environ["ICONTROL_TEST_SCENARIO"]
state_path = os.environ["ICONTROL_STATE_FILE"]
state = json.load(open(state_path))
state["connections"] += 1
def save():
    json.dump(state, open(state_path, "w"))
def out(text):
    print(text, flush=True)
def fail(text):
    out("Error: " + text)
    save()
    sys.exit(1)
steps = [
    ("connect", ["Connection successful"]),
    ("primary", ["attr handle: 0x0050, end grp handle: 0x0060 uuid: 000000ff" + SUFFIX]),
    ("characteristics 0x0050 0x0060", [
        "handle: 0x0051, char properties: 0x10, char value handle: 0x0052, uuid: 0000ff01" + SUFFIX,
        "handle: 0x0054, char properties: 0x08, char value handle: 0x0055, uuid: 0000ff02" + SUFFIX]),
    ("char-desc 0x0053 0x0053", ["handle: 0x0053, uuid: 00002902" + SUFFIX]),
    ("mtu 517", ["MTU was exchanged successfully: 500"]),
    ("char-write-req 0x0053 0100", ["Characteristic value was written successfully"]),
]
for command, replies in steps:
    actual = sys.stdin.readline().strip()
    if actual != command:
        fail("Unexpected client command " + actual)
    for reply in replies:
        out(reply)
save()
now = int(time.time())
version = 2 if scenario == "v2" else 1
def notify_bytes(payload):
    out("Notification handle = 0x0052 value: " + payload.hex(" "))
def notify(obj, fragmented=False):
    body = json.dumps(obj).encode()
    if version == 2:
        body = encrypt_cbc(KEY, IV, body)
    elif len(body) <= 400 and not fragmented:
        notify_bytes(body)
        return
    send_fragments(body, version)
def send_fragments(body, variant):
    for start in range(0, len(body), 200):
        part = body[start:start + 200]
        frame = FRAGMENT_HEADER.pack(0xaaaa, 3, 14 + len(part), variant, crc16_modbus(body), len(body),
                                     start, len(part)) + part
        notify_bytes(frame + crc16_modbus(frame).to_bytes(2, "big"))
def envelope(method, **fields):
    return dict({"method": method, "pid": "EXAMPLE", "code": 200, "msg": "ok", "UTC": now}, **fields)
def apply(params):
    node = state["config"]
    path = params["keyPath"]
    for key in path[:-1]:
        node = node[key]
    if path[-1] not in node:
        fail("Unknown path in request")
    node[path[-1]] = params[path[-1]]
def respond(request, ack):
    method, params = request["method"], request["params"]
    state["log"].append(request)
    noise = [lambda: notify(envelope("getDevSta", data={"sensor": {"humi": 59}})),
             lambda: notify(envelope(method, pid="FOREIGN", data={"configFile": {}}))]
    if version == 2:
        noise.append(lambda: send_fragments(bytes(range(16)), 2))
    reply = None
    if method == "getConfigFile":
        reply = lambda: notify(envelope(method, data={"configFile": state["config"]}), fragmented=True)
    elif method == "setConfigField":
        if scenario == "noreply":
            pass
        elif scenario == "code":
            reply = lambda: notify(envelope(method, code=400, msg="err"))
        else:
            if scenario != "differs":
                apply(params)
            reply = lambda: notify(envelope(method))
    else:
        fail("Unknown method " + method)
    save()
    if scenario != "early":
        out(ack)
    for step in noise:
        step()
    if reply:
        reply()
    if scenario == "early":
        out(ack)
buffer = bytearray()
announced = None
prefix = "char-write-req 0x0055 "
for raw in sys.stdin:
    line = raw.strip()
    if not line.startswith(prefix):
        fail("Unexpected client command " + line[:40])
    frame = bytes.fromhex(line[len(prefix):])
    if not 22 < len(frame) <= 422:
        fail("Frame length %d" % len(frame))
    magic, kind, size, variant, crc, total, offset, count = FRAGMENT_HEADER.unpack_from(frame)
    if (magic, kind, variant) != (0xaaaa, 3, 2):
        fail("Frame header")
    if size != len(frame) - 8 or count != len(frame) - 22 or count > 400:
        fail("Length fields")
    if crc16_modbus(frame[:-2]) != int.from_bytes(frame[-2:], "big"):
        fail("Frame CRC")
    if offset != len(buffer) or (announced and announced != (crc, total)):
        fail("Frame order")
    announced = (crc, total)
    buffer += frame[20:-2]
    ack = "Characteristic value was written successfully"
    if len(buffer) < total:
        out(ack)
        continue
    if len(buffer) != total or crc16_modbus(bytes(buffer)) != crc or total % 16:
        fail("Request content")
    text = decrypt_cbc(KEY, IV, bytes(buffer))
    buffer, announced = bytearray(), None
    request = json.loads(text)
    if json.dumps(request, separators=(",", ":")).encode() != text:
        fail("Request is not compact")
    if request["params"]["pid"] != "EXAMPLE":
        fail("Wrong device ID in request")
    respond(request, ack)
'''


def reassemble(frames):
    body = b""
    for frame in frames:
        body += frame[FRAGMENT_HEADER.size:-2]
    return body


class FrameTest(unittest.TestCase):
    def test_reference_lengths_57_64_86(self):
        plain = ble_command.request_bytes("getConfigFile", {"pid": "EXAMPLE0001"})
        self.assertEqual(plain, b'{"method":"getConfigFile","params":{"pid":"EXAMPLE0001"}}')
        self.assertEqual(len(plain), 57)
        frames = ble_command.build_frames(plain, KEY.encode(), IV.encode())
        self.assertEqual([len(f) for f in frames], [86])
        self.assertTrue(frames[0].hex().startswith("aaaa0003004e0002"))
        magic, kind, size, variant, crc, total, offset, count = FRAGMENT_HEADER.unpack_from(frames[0])
        self.assertEqual((magic, kind, size, variant, total, offset, count), (0xaaaa, 3, 78, 2, 64, 0, 64))
        cipher = frames[0][20:-2]
        self.assertEqual(crc, crc16_modbus(cipher))
        self.assertEqual(frames[0][-2:], crc16_modbus(frames[0][:-2]).to_bytes(2, "big"))
        self.assertEqual(aes128.decrypt_cbc(KEY.encode(), IV.encode(), cipher), plain)

    def test_compact_request_as_on_the_device(self):
        self.assertEqual(ble_command.request_bytes("setConfigField", {
            "pid": "DEVICE", "keyPath": ["target", "humi", "targetDay"], "targetDay": 66}),
            b'{"method":"setConfigField","params":{"pid":"DEVICE","keyPath":["target","humi","targetDay"],'
            b'"targetDay":66}}')

    def test_fragmentation_from_400_byte_ciphertext(self):
        for size, expected in ((399, [400]), (400, [400, 16]), (900, [400, 400, 112])):
            with self.subTest(size=size):
                plain = bytes(65 + i % 26 for i in range(size))
                frames = ble_command.build_frames(plain, KEY.encode(), IV.encode())
                self.assertEqual([len(f) - 22 for f in frames], expected)
                cipher = reassemble(frames)
                self.assertEqual(len(cipher), sum(expected))
                offset = 0
                for frame, count in zip(frames, expected):
                    head = FRAGMENT_HEADER.unpack_from(frame)
                    self.assertEqual(head[2:], (14 + count, 2, crc16_modbus(cipher), len(cipher), offset, count))
                    self.assertEqual(frame[-2:], crc16_modbus(frame[:-2]).to_bytes(2, "big"))
                    offset += count
                self.assertEqual(aes128.decrypt_cbc(KEY.encode(), IV.encode(), cipher), plain)

    def test_reception_of_both_variants_and_error_cases(self):
        frames = ble_command.build_frames(b"x" * 900, KEY.encode(), IV.encode())
        fragments = ble_command.Fragments()
        self.assertIsNone(fragments.feed(frames[0], 0))
        self.assertIsNone(fragments.feed(frames[1], 0))
        variant, body = fragments.feed(frames[2], 0)
        self.assertEqual((variant, body), (2, reassemble(frames)))
        # The same sequence as variant 1 (unencrypted plain text) comes back unchanged.
        text = b'{"a":"' + b"y" * 700 + b'"}'
        frames = []
        for start in range(0, len(text), 400):
            part = text[start:start + 400]
            frame = FRAGMENT_HEADER.pack(0xaaaa, 3, 14 + len(part), 1, crc16_modbus(text), len(text),
                                         start, len(part)) + part
            frames.append(frame + crc16_modbus(frame).to_bytes(2, "big"))
        fragments = ble_command.Fragments()
        self.assertIsNone(fragments.feed(frames[0], 0))
        self.assertEqual(fragments.feed(frames[1], 0), (1, text))
        # Wrong frame CRC, wrong order, expired sequence and unknown variant yield nothing.
        broken = bytearray(frames[0])
        broken[30] ^= 1
        self.assertIsNone(ble_command.Fragments().feed(bytes(broken), 0))
        self.assertIsNone(ble_command.Fragments().feed(frames[1], 0))
        late = ble_command.Fragments(seconds=3)
        late.feed(frames[0], 0)
        self.assertIsNone(late.feed(frames[1], 10))
        other = bytearray(frames[0])
        other[7] = 3
        other[-2:] = crc16_modbus(bytes(other[:-2])).to_bytes(2, "big")
        self.assertIsNone(ble_command.Fragments().feed(bytes(other), 0))


class KeyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env = mock.patch.dict(os.environ)
        self.env.start()
        self.addCleanup(self.env.stop)
        for name in ble_command.KEY_ENV:
            os.environ.pop(name, None)

    def write(self, text, mode=0o600, name="key"):
        path = Path(self.temp.name) / name
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
        path.chmod(mode)
        return str(path)

    def assert_error(self, pattern, *args):
        with self.assertRaisesRegex(ValueError, pattern) as caught:
            ble_command.load_key(*args)
        self.assertNotIn(KEY, str(caught.exception))
        self.assertNotIn(IV, str(caught.exception))

    def test_both_lines_with_and_without_trailing_newline(self):
        self.assertEqual(len(KEY), 16)
        self.assertEqual(len(IV), 16)
        for text in (f"{KEY}\n{IV}\n", f"{KEY}\n{IV}"):
            self.assertEqual(ble_command.load_key(self.write(text)), (KEY.encode(), IV.encode()))

    def test_file_permissions(self):
        for mode in (0o640, 0o604, 0o644, 0o660):
            self.assert_error("group or others", self.write(f"{KEY}\n{IV}\n", mode))
        self.assertEqual(ble_command.load_key(self.write(f"{KEY}\n{IV}\n", 0o400)), (KEY.encode(), IV.encode()))

    def test_invalid_content(self):
        self.assert_error("exactly two lines", self.write(f"{KEY}\n"))
        self.assert_error("exactly two lines", self.write(f"{KEY}\n{IV}\nxyz\n"))
        self.assert_error("exactly two lines", self.write(f"{KEY}\n{IV}\n\n"))
        self.assert_error("Initialization vector.*16", self.write(f"{KEY}\n{IV[:-1]}\n"))
        self.assert_error("Key.*16", self.write(f"{KEY}x\n{IV}\n"))
        self.assert_error("Key.*16", self.write(f"{KEY[:-1]}\x01\n{IV}\n"))
        self.assert_error("exactly two lines|16 printable", self.write(f"{KEY}\r\n{IV}\r\n"))
        self.assert_error("ASCII", self.write(f"{KEY[:-1]}ä\n{IV}\n".encode()))
        self.assert_error("too large", self.write(b"x" * 300))
        self.assert_error("exactly two lines", self.write(b"x" * 200))
        self.assert_error("not a regular file", self.temp.name)

    def test_missing_file(self):
        with self.assertRaises(OSError):
            ble_command.load_key(str(Path(self.temp.name) / "missing"))

    def test_environment_variables_as_fallback_and_file_precedence(self):
        with self.assertRaisesRegex(ValueError, "ICONTROL_BLE_KEY"):
            ble_command.load_key(None)
        os.environ["ICONTROL_BLE_KEY"] = KEY
        with self.assertRaisesRegex(ValueError, "ICONTROL_BLE_IV"):
            ble_command.load_key(None)
        os.environ["ICONTROL_BLE_IV"] = IV
        self.assertEqual(ble_command.load_key(None), (KEY.encode(), IV.encode()))
        os.environ["ICONTROL_BLE_IV"] = IV[:-1]
        self.assert_error("Initialization vector", None)
        other = "Another-Key-Here"
        self.assertEqual(ble_command.load_key(self.write(f"{other}\n{IV}\n"))[0], other.encode())


class PathTest(unittest.TestCase):
    def test_path_syntax_and_blocks(self):
        self.assertEqual(ble_command.parse_path("target.humi.targetDay"), ["target", "humi", "targetDay"])
        self.assertEqual(ble_command.parse_path("device.ps4.O4.cycleTime.closeDur")[-1], "closeDur")
        for bad in ("", ".a", "a.", "a..b", "a b", "a/b", "a.b-c", "ä.b", "target.humi.targetDay\n", "a.pid", "keyPath",
                    "device.dehumidifier.level", "device.dehumidifier.level.x"):
            with self.subTest(path=bad):
                with self.assertRaises(ValueError):
                    ble_command.parse_path(bad)
        self.assertEqual(ble_command.parse_path("device.dehumidifier.mLevel")[-1], "mLevel")

    def test_value(self):
        self.assertEqual(ble_command.parse_value("66"), 66)
        self.assertIs(type(ble_command.parse_value("66")), int)
        self.assertEqual(ble_command.parse_value("-0.5"), -0.5)
        for bad in ("", "abc", "true", "null", '"66"', "[66]", "{}", "NaN", "Infinity", "1e999", "1e13"):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    ble_command.parse_value(bad)

    def test_reading_the_old_value(self):
        self.assertEqual(ble_command.lookup(CONFIG, ["target", "humi", "targetDay"]), 65)
        with self.assertRaisesRegex(ValueError, "does not exist"):
            ble_command.lookup(CONFIG, ["target", "humi", "missing"])
        with self.assertRaisesRegex(ValueError, "does not exist"):
            ble_command.lookup(CONFIG, ["target", "humi", "targetDay", "deeper"])
        with self.assertRaisesRegex(ValueError, "lists"):
            ble_command.lookup(CONFIG, ["device", "ps4", "O4", "timePeriod", "0", "startTime"])
        for path in (["extra"], ["target"], ["device", "ps4", "O4", "timePeriod"]):
            with self.assertRaisesRegex(ValueError, "no number"):
                ble_command.lookup(CONFIG, path)
        for value in (True, None, "5", [1]):
            with self.assertRaisesRegex(ValueError, "no number"):
                ble_command.lookup({"a": value}, ["a"])

    def test_integer_fields_stay_integer(self):
        self.assertEqual(ble_command.fit_value(65, 66.0), 66)
        self.assertIs(type(ble_command.fit_value(65, 66.0)), int)
        self.assertEqual(ble_command.fit_value(6.5, 7), 7)
        self.assertEqual(ble_command.fit_value(6.5, 7.5), 7.5)
        with self.assertRaisesRegex(ValueError, "an integer"):
            ble_command.fit_value(65, 65.5)


class CommandFlowTest(unittest.TestCase):
    def run_client(self, scenario, *options, config=None, key_file=True, duration="30", timeout=40):
        with tempfile.TemporaryDirectory() as temp:
            fake = Path(temp) / "gatttool"
            fake.write_text("#!/usr/bin/env python3\n" + GATTTOOL_STUB)
            fake.chmod(0o700)
            state = Path(temp) / "state.json"
            state.write_text(json.dumps({"config": config or CONFIG, "log": [], "connections": 0}))
            keys = Path(temp) / "key"
            keys.write_text(f"{KEY}\n{IV}\n")
            keys.chmod(0o600)
            env = {k: v for k, v in os.environ.items() if k not in ble_command.KEY_ENV}
            env.update(PATH=temp + os.pathsep + os.environ["PATH"], PYTHONPATH=str(APP),
                       PYTHONDONTWRITEBYTECODE="1", ICONTROL_TEST_SCENARIO=scenario, ICONTROL_STATE_FILE=str(state))
            if not key_file:
                env.update(ICONTROL_BLE_KEY=KEY, ICONTROL_BLE_IV=IV)
            command = [sys.executable, "-B", str(APP / "ble_command.py"), "--address", "00:00:00:00:00:01",
                       "--device-id", DEVICE_ID, "--duration", duration, *(["--key-file", str(keys)] if key_file else []),
                       *options, "--execute"]
            result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=timeout)
            return result, json.loads(state.read_text())

    def rows(self, result):
        return [json.loads(line) for line in result.stdout.splitlines()]

    def test_config_fragmented_in_standard_format(self):
        result, state = self.run_client("normal", "--config")
        self.assertEqual(result.returncode, 0, result.stderr)
        (row,) = self.rows(result)
        self.assertEqual(row["config"], {
            "target": {"temp": {"targetDay": 26, "targetNight": 22, "deadband": 3},
                       "humi": {"targetDay": 65, "targetNight": 50, "deadband": 10},
                       "dayTime": {"startTime": 28800, "endTime": 72000}},
            "device": {"dehumidifier": {"modeType": 4, "mOnOff": 1, "mLevel": 1, "level": 1},
                       "ps4": {"O4": {"modeType": 1, "timePeriod": [{"enabled": 1, "startTime": 28800}]}}}})
        self.assertEqual(row["mtu"], 500)
        self.assertEqual(sorted(row), ["config", "device_time_unix", "mtu", "received_utc"])
        self.assertNotIn("extra", result.stdout)
        self.assertEqual([r["method"] for r in state["log"]], ["getConfigFile"])
        self.assertEqual(state["log"][0], {"method": "getConfigFile", "params": {"pid": DEVICE_ID}})
        self.assertEqual(state["connections"], 1)

    def test_config_raw_and_key_from_environment(self):
        result, _ = self.run_client("normal", "--config", "--raw", key_file=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        (row,) = self.rows(result)
        self.assertEqual(row["config_raw"], CONFIG)
        self.assertNotIn(KEY, result.stdout + result.stderr)

    def test_encrypted_replies_of_variant_2(self):
        result, state = self.run_client("v2", "--config")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.rows(result)[0]["config"]["target"]["humi"]["targetDay"], 65)
        result, state = self.run_client("v2", "--set", "target.humi.targetDay", "66")
        self.assertEqual(result.returncode, 0, result.stderr)
        (row,) = self.rows(result)
        self.assertEqual((row["before"], row["after"], row["confirmed"], row["code"]), (65, 66, True, 200))
        self.assertEqual(state["config"]["target"]["humi"]["targetDay"], 66)

    def test_setting_with_readback_on_new_connection(self):
        result, state = self.run_client("normal", "--set", "target.humi.targetDay", "66")
        self.assertEqual(result.returncode, 0, result.stderr)
        (row,) = self.rows(result)
        self.assertEqual({k: row[k] for k in ("path", "desired", "before", "after", "write_sent", "code", "confirmed")},
                         {"path": "target.humi.targetDay", "desired": 66, "before": 65, "after": 66,
                          "write_sent": True, "code": 200, "confirmed": True})
        self.assertIsInstance(row["device_time_before_unix"], int)
        self.assertIsInstance(row["device_time_after_unix"], int)
        self.assertEqual([r["method"] for r in state["log"]], ["getConfigFile", "setConfigField", "getConfigFile"])
        self.assertEqual(state["log"][1], {"method": "setConfigField", "params": {
            "pid": DEVICE_ID, "keyPath": ["target", "humi", "targetDay"], "targetDay": 66}})
        self.assertEqual(state["connections"], 2)
        self.assertEqual(state["config"]["target"]["humi"]["targetDay"], 66)
        self.assertEqual(state["config"]["device"], CONFIG["device"])

    def test_reply_before_write_ack_is_not_lost(self):
        result, state = self.run_client("early", "--set", "target.temp.deadband", "4.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        (row,) = self.rows(result)
        self.assertEqual((row["before"], row["after"], row["desired"], row["confirmed"]), (3, 4, 4, True))
        self.assertEqual(state["log"][1]["params"]["deadband"], 4)
        self.assertIs(type(state["log"][1]["params"]["deadband"]), int)

    def test_value_already_equal_writes_nothing(self):
        result, state = self.run_client("normal", "--set", "target.humi.targetDay", "65")
        self.assertEqual(result.returncode, 0, result.stderr)
        (row,) = self.rows(result)
        self.assertEqual((row["before"], row["after"], row["write_sent"], row["code"], row["confirmed"]),
                         (65, 65, False, None, True))
        self.assertEqual([r["method"] for r in state["log"]], ["getConfigFile"])
        self.assertEqual(state["connections"], 1)

    def test_code_not_200_is_error_without_retry(self):
        result, state = self.run_client("code", "--set", "target.humi.targetDay", "66")
        self.assertEqual(result.returncode, 2)
        self.assertIn("code=400", result.stderr)
        (row,) = self.rows(result)
        self.assertEqual((row["write_sent"], row["code"], row["confirmed"], row["after"]), (True, 400, False, None))
        self.assertEqual([r["method"] for r in state["log"]], ["getConfigFile", "setConfigField"])
        self.assertEqual(state["connections"], 1)

    def test_readback_differs(self):
        result, state = self.run_client("differs", "--set", "target.humi.targetDay", "66")
        self.assertEqual(result.returncode, 2)
        self.assertIn("differs", result.stderr)
        (row,) = self.rows(result)
        self.assertEqual((row["before"], row["after"], row["code"], row["write_sent"], row["confirmed"]),
                         (65, 65, 200, True, False))
        self.assertEqual([r["method"] for r in state["log"]].count("setConfigField"), 1)
        self.assertEqual(state["connections"], 2)

    def test_no_reply_timeout_and_no_second_write(self):
        result, state = self.run_client("noreply", "--set", "target.humi.targetDay", "66", duration="8", timeout=20)
        self.assertEqual(result.returncode, 2)
        self.assertIn("do not retry blindly", result.stderr)
        (row,) = self.rows(result)
        self.assertEqual((row["write_sent"], row["code"], row["confirmed"]), (True, None, False))
        self.assertEqual([r["method"] for r in state["log"]], ["getConfigFile", "setConfigField"])

    def test_unsuitable_paths_and_values_are_never_written(self):
        cases = (("target.humi.missing", "66", "does not exist"),
                 ("device.ps4.O4.timePeriod.0.startTime", "1", "lists"),
                 ("extra", "1", "no number"),
                 ("target.humi", "1", "no number"),
                 ("target.temp.targetDay", "26.5", "an integer"))
        for path, value, message in cases:
            with self.subTest(path=path):
                result, state = self.run_client("normal", "--set", path, value)
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertEqual([r["method"] for r in state["log"]], ["getConfigFile"])

    def test_cli_rejects_blocked_path_and_foreign_values_before_any_connection(self):
        for args, message in ((("--set", "device.dehumidifier.level", "2"), "never written"),
                              (("--set", "target.humi.targetDay", "true"), "JSON number|finite number"),
                              (("--set", "target.humi.targetDay", '"66"'), "finite number"),
                              (("--set", "a..b", "1"), "path"),
                              (("--config", "--set", "a.b", "1"), "not allowed"),
                              (("--raw", "--set", "a.b", "1"), "--raw")):
            with self.subTest(args=args):
                for flag in ("--dry-run", "--execute"):
                    result = subprocess.run([sys.executable, "-B", str(APP / "ble_command.py"), "--address",
                                             "00:00:00:00:00:01", "--device-id", DEVICE_ID, *args, flag],
                                            capture_output=True, text=True, timeout=10,
                                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
                    self.assertEqual(result.returncode, 2, result.stdout)
                    self.assertRegex(result.stderr, message)
                    self.assertEqual(result.stdout, "")

    def test_preview_needs_no_key_and_sends_nothing(self):
        env = {k: v for k, v in os.environ.items() if k not in ble_command.KEY_ENV}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        base = [sys.executable, "-B", str(APP / "ble_command.py"), "--address", "00:00:00:00:00:01", "--device-id", DEVICE_ID]
        for extra in ([], ["--dry-run"]):
            result = subprocess.run(base + ["--set", "target.humi.targetDay", "66", *extra], env=env,
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            preview = json.loads(result.stdout)
            self.assertIs(preview["dry_run"], True)
            self.assertEqual(preview["methods"], ["getConfigFile", "setConfigField", "getConfigFile"])
            self.assertEqual((preview["path"], preview["value"]), ("target.humi.targetDay", 66))
            result = subprocess.run(base + ["--config", *extra], env=env, capture_output=True, text=True,
                                    timeout=10)
            self.assertEqual(json.loads(result.stdout)["method"], "getConfigFile")

    def test_execute_without_key_or_with_open_file(self):
        env = {k: v for k, v in os.environ.items() if k not in ble_command.KEY_ENV}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        base = [sys.executable, "-B", str(APP / "ble_command.py"), "--address", "00:00:00:00:00:01", "--device-id", DEVICE_ID,
                "--config", "--execute"]
        result = subprocess.run(base, env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertIn("ICONTROL_BLE_KEY", result.stderr)
        with tempfile.TemporaryDirectory() as temp:
            keys = Path(temp) / "key"
            keys.write_text(f"{KEY}\n{IV}\n")
            keys.chmod(0o644)
            result = subprocess.run(base + ["--key-file", str(keys)], env=env, capture_output=True,
                                    text=True, timeout=10)
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertIn("group or others", result.stderr)
        self.assertNotIn(KEY, result.stderr)
