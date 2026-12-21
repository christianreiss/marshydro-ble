import json
from pathlib import Path
import unittest

from ble_status import config_sample


FIXTURE = Path(__file__).parent / "data" / "climate_config.json"


class ConfigFileTest(unittest.TestCase):
    def setUp(self):
        self.frame = json.loads(FIXTURE.read_text())

    def read(self, **kwargs):
        args = {"serial": "EXAMPLE", "received": 1001.2, "previous": None, "max_age": 15}
        return config_sample(json.dumps(self.frame).encode(), **(args | kwargs))

    def test_assignment_and_deadline(self):
        for args in ({"serial": "OTHER"}, {"received": 1040}, {"previous": 1001}):
            self.assertIsNone(self.read(**args))
        self.frame["method"] = "getDevSta"
        self.assertIsNone(self.read())

    def test_climate_program_and_missing_fields(self):
        config = self.read()["config"]
        self.assertEqual(config, self.frame["data"]["configFile"])
        self.assertIsNone(config["target"]["co2"]["targetNight"])
        self.assertNotIn("modeType", config["device"]["light"])
        self.assertNotIn("humidifier", config["device"])

    def test_cycle_and_time_window_stay_separate(self):
        device = self.frame["data"]["configFile"]["device"]
        device["light"]["timePeriod"][0]["openDur"] = 90
        outlet = device["ps4"]["O4"]
        outlet["modeType"] = 2
        result = self.read()["config"]["device"]
        self.assertEqual(result["ps4"]["O4"]["cycleTime"],
                         {"weekmask": 127, "openDur": 17, "closeDur": 43, "times": 1})
        self.assertNotIn("openDur", result["light"]["timePeriod"][0])

    def test_foreign_fields_and_invalid_values(self):
        source = self.frame["data"]["configFile"]
        source["system"] = {"personal": "do not output"}
        source["device"]["ps4"]["O5"] = {"mOnOff": 1}
        source["device"]["light"]["modeType"] = True
        source["device"]["light"]["label"] = "do not output"
        source["device"]["light"]["timePeriod"][0]["pin"] = 1234
        source["target"]["humi"] = {"targetDay": float("nan"), "deadband": 0}
        config = self.read()["config"]
        self.assertEqual(config["target"]["humi"], {"deadband": 0})
        self.assertNotIn("O5", config["device"]["ps4"])
        for key in ("label", "modeType"):
            self.assertNotIn(key, config["device"]["light"])
        self.assertNotIn("pin", config["device"]["light"]["timePeriod"][0])
        self.assertNotIn("system", config)
        self.frame["data"]["configFile"] = {"system": {}}
        self.assertIsNone(self.read())
