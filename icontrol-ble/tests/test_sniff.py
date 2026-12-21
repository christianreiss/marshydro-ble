import json
import os
from pathlib import Path
import struct
import time
import unittest
from unittest.mock import patch

from ble_sniff import ConfigReceiver, SNOOP_HEADER, SNOOP_RECORD, read_config
from ble_status import crc16_modbus, FRAGMENT_HEADER


ADDRESS = "00:00:00:00:00:01"
SERIAL = "EXAMPLE"
HANDLE = 0x40
ATTRIBUTE = 0x35


def connection(address=ADDRESS, subevent=0x01):
    peer = bytes.fromhex(address.replace(":", ""))[::-1]
    fields = struct.pack("<BBHBB", subevent, 0, HANDLE, 0, 0) + peer
    fields += bytes(19 if subevent == 0x0a else 7)
    return bytes((0x3e, len(fields))) + fields


def acl(data, boundary=2, handle=HANDLE):
    return struct.pack("<HH", handle | boundary << 12, len(data)) + data


def att(payload, attribute=ATTRIBUTE):
    value = struct.pack("<BH", 0x1b, attribute) + payload
    return struct.pack("<HH", len(value), 4) + value


def fragment(body, offset, size):
    fields = FRAGMENT_HEADER.pack(0xaaaa, 3, 14 + size, 1, crc16_modbus(body), len(body), offset, size)
    raw = fields + body[offset:offset + size]
    return raw + crc16_modbus(raw).to_bytes(2, "big")


class SniffTest(unittest.TestCase):
    def setUp(self):
        self.now = int(time.time())
        self.receiver = ConfigReceiver(ADDRESS, ATTRIBUTE, SERIAL)
        fixture = Path(__file__).parent / "data" / "climate_config.json"
        self.frame = json.loads(fixture.read_text())
        self.frame["UTC"] = self.now
        self.body = json.dumps(self.frame, separators=(",", ":")).encode()

    def test_assign_connection_first_and_discard_on_disconnect(self):
        payload = json.dumps({"method": "getConfigFile", "pid": SERIAL, "UTC": self.now,
                              "code": 200, "data": {"configFile": {"target": {"humi": {"targetDay": 60}}}}}).encode()
        packet = acl(att(payload))
        receive = lambda: self.receiver.receive(packet, self.now, 1)
        self.assertIsNone(receive())
        self.receiver.event(connection("00:00:00:00:00:02"))
        self.assertIsNone(receive())
        self.receiver.event(connection(subevent=0x0a))
        self.assertIsNone(self.receiver.receive(acl(att(payload, attribute=0x37)), self.now, 1))
        self.assertIsNone(self.receiver.receive(acl(att(payload), handle=0x49), self.now, 1))
        self.assertEqual(receive()["config"]["target"]["humi"]["targetDay"], 60)
        self.receiver.event(connection("00:00:00:00:00:02"))
        self.assertIsNone(receive())
        self.receiver.event(connection())
        self.receiver.event(bytes((0x05, 4, 0, HANDLE, 0, 0x13)))
        self.assertIsNone(receive())

    def test_monitor_filter_acl_and_application_fragments(self):
        stream = bytearray(SNOOP_HEADER.pack(b"btsnoop\0", 1, 2001))
        def record(opcode, payload):
            stream.extend(SNOOP_RECORD.pack(len(payload), len(payload), opcode, 0, 0))
            stream.extend(payload)
        record(3, connection())
        for offset in range(0, len(self.body), 230):
            n = min(230, len(self.body) - offset)
            data = att(fragment(self.body, offset, n))
            record((1 << 16) | 3, connection("00:00:00:00:00:02"))
            record(4, acl(att(b"no reception")))
            record(5, acl(data[:47]))
            record(5, acl(data[47:], boundary=1))
        reader, writer = os.pipe()
        with os.fdopen(reader, "rb", buffering=0) as fd:
            with os.fdopen(writer, "wb") as out:
                out.write(stream)
            with patch("builtins.print") as ready:
                result = read_config(fd.fileno(), 0, self.receiver, time.monotonic() + 2, signal_ready=True)
                ready.assert_called_once_with('{"ready":true}', flush=True)
        self.assertEqual(result["config"], self.frame["data"]["configFile"])
