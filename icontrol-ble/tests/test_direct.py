import json
from pathlib import Path
import unittest

from ble_status import sample


class DirectTest(unittest.TestCase):
    def setUp(self):
        self.frame = json.loads((Path(__file__).parent / "data" / "radio_status.json").read_text())

    def decode(self, frame=None, previous=None, received=1001.5):
        return sample(json.dumps(self.frame if frame is None else frame).encode(),
                      "EXAMPLE", received, previous, 15)

    def test_position_display_and_privacy(self):
        value = self.decode()
        self.assertEqual(value["lights"]["light"], {"level": 0})
        self.assertEqual(value["sensors"]["vpd"], {"value": 1.27, "unit": "kPa"})
        for key in ("pid", "uid", "pcode", "alarmLast", "ps4"):
            self.assertNotIn(key, json.dumps(value))

    def test_no_cache_no_duplicate_values(self):
        self.assertIsNone(self.decode(previous=1001))
        self.assertIsNone(self.decode(previous=1002))
        self.assertIsNone(self.decode(received=1050))
        self.assertIsNone(self.decode(received=999))
        self.assertIsNotNone(self.decode(previous=1000))

    def test_outlets_and_exhaust_without_sensor(self):
        data = {"ps4": {"psmode": 0, "O1": {"on": 1, "modeType": 3}, "O2": {"on": 0},
                        "O3": {"on": 0}, "O4": {"on": 0}},
                "blower": {"modeType": 13, "level": 0}, "fan": {"level": 0}}
        value = self.decode(self.frame | {"data": data})
        self.assertEqual(value["outlets"], {k: data["ps4"][k] for k in ("O1", "O2", "O3", "O4")})
        self.assertEqual(value["exhaust"], {"modeType": 13, "level": 0})
        self.assertEqual(value["fan"], {"level": 0})
        self.assertEqual(value["sensors"], {})
        self.assertNotIn("dehumidifier", value)

    def test_missing_and_invalid_actuator_values(self):
        data = {"ps4": {"O1": {"on": True}, "O2": {"on": 2}, "O3": "off", "O5": {"on": 1}},
                "blower": {"level": -1, "modeType": 256}, "dehumidifier": {"level": 8}}
        self.assertIsNone(self.decode(self.frame | {"data": data}))
        data["dehumidifier"] = {"on": 1, "level": 0, "name": "private"}
        result = self.decode(self.frame | {"data": data})
        self.assertEqual(result["dehumidifier"], {"on": 1, "level": 0})
        self.assertNotIn("outlets", result)
        self.assertNotIn("exhaust", result)
        data["dehumidifier"] = {"level": 1}
        self.assertEqual(self.decode(self.frame | {"data": data})["dehumidifier"], {"level": 1})

    def test_bus_groups_describe_only_present_data_objects(self):
        def bus(data, **overrides):
            raw = json.dumps(self.frame | {"data": data} | overrides).encode()
            return sample(raw, "EXAMPLE", 1001.5, None, 15, bus_groups=True)
        self.assertEqual(bus({"sensor": {"humi": 42}, "humidifier": None})["bus_groups"], [])
        self.assertEqual(bus({"humidifier": {}, "dehumidifier": False})["bus_groups"], ["humidifier"])
        self.assertIsNone(bus({"unknown": {}}))
        self.assertIsNone(bus({}))
        self.assertIsNone(bus({"humidifier": {}}, pid="NEIGHBOR"))
        self.assertIsNone(bus({"humidifier": {}}, UTC=900))
        self.assertNotIn("bus_groups", self.decode())

    def test_humidifier_and_day_status(self):
        data = {"sensor": {"isDayEnvTarget": 1, "isDaySensor": 0, "co2": 650},
                "humidifier": {"level": 4, "modeType": 4}}
        row = self.decode(self.frame | {"data": data})
        self.assertEqual(row["humidifier"], {"level": 4, "modeType": 4})
        self.assertEqual(row["sensors"]["co2"], {"value": 650, "unit": "ppm"})
        self.assertEqual(row["day_status"], {"isDayEnvTarget": 1, "isDaySensor": 0})
        data["humidifier"] = {"level": 5, "on": False}
        data["sensor"]["co2"] = -1
        row = self.decode(self.frame | {"data": data})
        self.assertNotIn("humidifier", row)
        self.assertNotIn("co2", row["sensors"])

    def test_single_incomplete_and_binary_messages(self):
        for raw in (b'{"method":"getDevSta', b"\xaa\xaa\x00\x03", b"{" + b"0" * 516, b'{"a":"\xff"}'):
            self.assertIsNone(sample(raw, "EXAMPLE", 1001, None, 15))
        for fields in ({"pid": "NEIGHBOR"}, {"code": 500}, {"method": "getSysSta"}, {"data": []}):
            self.assertIsNone(self.decode(self.frame | fields))
