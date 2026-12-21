import json
from pathlib import Path
import unittest

from ble_status import SystemFragments, crc16_modbus, system_sample


FIXTURE = Path(__file__).parent / "data" / "system_status.hex"


def changed(frame, offset, value):
    raw = bytearray(frame[:-2])
    raw[offset:offset + len(value)] = value
    return raw + crc16_modbus(raw).to_bytes(2, "big")


class SystemStatusTest(unittest.TestCase):
    def setUp(self):
        self.first, self.second = [bytes.fromhex(line) for line in FIXTURE.read_text().splitlines()]
        self.receiver = SystemFragments()

    def test_both_fragments_checksum_and_device_assignment(self):
        self.assertEqual(crc16_modbus(b"123456789"), 0x4b37)
        self.assertIsNone(self.receiver.feed(self.first, 0))
        body = self.receiver.feed(self.second, 0.1)
        self.assertEqual(len(body), 288)
        row = system_sample(body, "EXAMPLE", 1001.5, None, 15)
        self.assertEqual(row["network"]["eth"], {"isConnect": 1, "ip": "192.0.2.7", "mac": "02:00:00:00:00:07"})
        self.assertEqual(row["network"]["wifi"], {"isConnect": 0})
        self.assertEqual(row["system"]["hwver"], "V54")
        for serial, stamp, prev in (("FOREIGN", 1001.5, None), ("EXAMPLE", 1050, None), ("EXAMPLE", 1001.5, 1001)):
            self.assertIsNone(system_sample(body, serial, stamp, prev, 15))
        self.assertIsNone(self.receiver.feed(self.second, 0.2))

    def test_payload_crc_despite_valid_fragment_crc(self):
        offset = self.second.index(b"192.0.2.7") + len(b"192.0.2.")
        other = changed(self.second, offset, b"8")
        self.assertIsNone(self.receiver.feed(self.first, 0))
        self.assertIsNone(self.receiver.feed(other, 0.1))
        self.assertIsNone(self.receiver.feed(self.first, 1))
        self.assertIsNotNone(self.receiver.feed(self.second, 1.1))

    def test_time_gap_foreign_group_length_and_crc(self):
        damaged = bytearray(self.second)
        damaged[30] ^= 1
        cases = ((damaged, 0.01), (self.second, 4), (changed(self.second, 8, b"\x43\x21"), 0.01),
                 (changed(self.second, 14, (154).to_bytes(4, "big")), 0.01),
                 (changed(self.second, 4, b"\0\0"), 0.01), (changed(self.second, 18, b"\0\1"), 0.01))
        for fragment, stamp in cases:
            with self.subTest(header=fragment[:20].hex(), stamp=stamp):
                self.assertIsNone(self.receiver.feed(self.first, 0))
                self.assertIsNone(self.receiver.feed(fragment, stamp))
        self.assertIsNone(SystemFragments().feed(self.second, 0))
        self.assertIsNone(self.receiver.feed(changed(self.first, 10, (65536).to_bytes(4, "big")), 0))

    def test_damaged_json_and_data_minimal_output(self):
        self.assertIsNone(system_sample(b'{"method":', "EXAMPLE", 1001.5, None, 15))
        self.receiver.feed(self.first, 0)
        message = json.loads(self.receiver.feed(self.second, 0.1))
        system_info = message["data"]["sys"]
        system_info["eth"].update({"mac": "invalid", "ip": "invalid", "ssid": "private"})
        system_info["wifi"]["ip"] = "192.0.2.31"
        system_info["bluetooth"]["isConnect"] = True
        row = system_sample(json.dumps(message).encode(), "EXAMPLE", 1001.5, None, 15)
        self.assertEqual(row["network"]["eth"], {"isConnect": 1})
        self.assertEqual(row["network"]["wifi"], {"isConnect": 0})
        self.assertNotIn("bluetooth", row["network"])
        self.assertNotIn("private", json.dumps(row))
