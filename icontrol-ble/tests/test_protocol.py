from pathlib import Path
import unittest

import ble


DATA = Path(__file__).parent / "data"


class RadioTest(unittest.TestCase):
    def test_several_reports_without_mixing(self):
        with (DATA / "advertising.txt").open() as source:
            packets = list(ble.advertising_reports(source))
        self.assertEqual(len(packets), 3)
        self.assertEqual(packets[0]["name"], "MH-CB43")
        self.assertEqual(packets[0]["rssi_dbm"], -64)
        self.assertNotIn("name", packets[1])
        self.assertEqual(packets[2]["address"], "00:00:00:00:00:02")
        self.assertEqual(packets[2]["address_type"], "random")
