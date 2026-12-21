from tempfile import NamedTemporaryFile
import unittest
from unittest.mock import patch

import app_climate


NAME = "MH-CB43-EXAMPLE"
BOX = "[0,0][80,100]"


def screen(day=65, night=50, band=10, unit="%", german=False):
    entries = [(NAME, BOX)]
    for i, (field, value) in enumerate(zip(app_climate.FIELDS, (day, night, band))):
        y = 120 * i
        entries.extend([(app_climate.FIELDS[field][0 if german else 1], f"[0,{y}][80,{y + 100}]"),
                        (f"{value}{unit}", f"[100,{y}][220,{y + 100}]")])
    return entries


def wheel(value):
    return [(str(value), BOX), ("Confirm", BOX), ("Cancel", BOX)]


class ClimateTest(unittest.TestCase):
    def setUp(self):
        private_lock = NamedTemporaryFile()
        self.addCleanup(private_lock.close)
        module = patch.object(app_climate.app, "__file__", private_lock.name)
        module.start()
        self.addCleanup(module.stop)

    def test_assign_values_even_when_day_and_night_are_equal(self):
        for german in (False, True):
            result = app_climate.controls(list(reversed(screen(65, 65, german=german))), NAME, "humidity")
            self.assertEqual(result["day"], (65, "[100,0][220,100]"))
            self.assertEqual(result["night"], (65, "[100,120][220,220]"))
        for entries in (screen()[:-1], screen() + [("66%", "[110,0][220,90]")],
                        screen(unit="°C"), screen()[1:]):
            with self.assertRaises(ValueError):
                app_climate.controls(entries, NAME, "humidity")

    def test_wrong_start_and_limit_store_nothing(self):
        with patch.object(app_climate.app, "view", return_value=wheel(65)), \
             patch.object(app_climate.app, "tap") as tap, patch.object(app_climate.app, "adb") as adb:
            with self.assertRaisesRegex(ValueError, "previously"):
                app_climate.choose("test", "address", 50, 51)
            tap.assert_not_called()
            adb.assert_not_called()
            with self.assertRaisesRegex(ValueError, "discarded"):
                app_climate.choose("test", "address", 65, 66)
            self.assertEqual(adb.call_count, 1)
            self.assertEqual(tap.call_count, 1)

    def test_target_and_bluetooth_before_confirm(self):
        for online in (True, False):
            with self.subTest(online=online), patch.object(app_climate.app, "view", side_effect=[wheel(65), wheel(66)]), \
                 patch.object(app_climate.app, "adb"), patch.object(app_climate.app, "tap") as tap, \
                 patch.object(app_climate.app, "ble_open", return_value=online):
                if online:
                    app_climate.choose("test", "address", 65, 66)
                    tap.assert_called_once_with("test", BOX)
                else:
                    with self.assertRaises(ConnectionError):
                        app_climate.choose("test", "address", 65, 66)
                    tap.assert_not_called()

    def test_reading_and_identical_target_without_write(self):
        panel = app_climate.controls(screen(), NAME, "humidity")
        with patch.object(app_climate, "open_panel", return_value=panel), \
             patch.object(app_climate.app, "ble_open", return_value=True), patch.object(app_climate.app, "tap") as tap:
            for params in ((), ("day", 65)):
                result = app_climate.climate("test", NAME, "address", "humidity", *params)
                self.assertFalse(result["write_sent"])
                self.assertEqual(result["app_values"], {"day": 65, "night": 50, "deadband": 10})
            tap.assert_not_called()

    def test_foreign_draft_and_missing_feedback(self):
        panel = app_climate.controls(screen(), NAME, "humidity")
        with patch.object(app_climate, "open_panel", return_value=panel), patch.object(app_climate, "choose"), \
             patch.object(app_climate.app, "ble_open", return_value=True), patch.object(app_climate.app, "tap"), \
             patch.object(app_climate, "save") as save, patch.object(app_climate.time, "sleep"):
            with patch.object(app_climate.app, "view", return_value=screen(66, 52)), \
                 self.assertRaisesRegex(ValueError, "draft"):
                app_climate.climate("test", NAME, "address", "humidity", "day", 66)
            save.assert_not_called()
            with patch.object(app_climate.app, "view", side_effect=[screen(66), [(NAME, BOX), ("Dashboard", BOX)]]), \
                 self.assertRaisesRegex(ValueError, "confirm"):
                app_climate.climate("test", NAME, "address", "humidity", "day", 66)
            save.assert_called_once()
