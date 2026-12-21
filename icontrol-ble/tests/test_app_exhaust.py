from tempfile import NamedTemporaryFile
import unittest
from unittest.mock import patch

import app_exhaust
import app_gateway as app


BOX = "[40,459][1040,637]"
START, END, SPEED = 28800, 72000, 30


def config(**overrides):
    fields = {"modeType": 1, "maxSpeed": SPEED,
              "timePeriod": [{"enabled": 1, "startTime": START, "endTime": END, "weekmask": 127, "brightness": 25}]}
    return {**fields, **overrides}


class ExhaustTest(unittest.TestCase):
    def setUp(self):
        lock = NamedTemporaryFile()
        self.addCleanup(lock.close)
        module = patch.object(app, "__file__", lock.name)
        module.start()
        self.addCleanup(module.stop)

    def test_percent_level_next_to_wind_speed_and_not_standby(self):
        panel = [("Wind Speed", "[81,956][330,1022]"), ("30%", "[547,936][999,1042]"),
                 ("Standby speed", "[81,1286][547,1352]"), ("10%", "[547,1266][999,1372]")]
        self.assertEqual(app_exhaust.wind_speed(panel), (30, "[547,936][999,1042]"))
        self.assertTrue(app_exhaust.displays_time("8:00 AM", START))
        self.assertTrue(app_exhaust.displays_time("20:00", END))

    def test_writing_only_with_matching_draft_and_ble(self):
        initial = [("Inline Fan", BOX), ("Timer Mode", BOX)]
        panel = initial + [("Start Time\n08:00 AM", BOX), ("End Time\n08:00 PM", BOX),
                           ("Wind Speed", "[81,956][330,1022]"), ("30%", "[547,936][999,1042]"),
                           ("Turn on", "[58,2130][1022,2248]")]
        for right_end, connected in [(True, True), (False, True), (True, False)]:
            draft = panel if right_end else [(label.replace("08:00 PM", "07:00 PM"), b) for label, b in panel]
            availability = [True, connected]
            with self.subTest(right_end=right_end, connected=connected), \
                 patch.object(app_exhaust, "blower_card", return_value=BOX), patch.object(app_exhaust, "choose_time"), \
                 patch.object(app, "view", side_effect=[initial, draft, draft, draft, draft, draft]), \
                 patch.object(app, "ble_open", side_effect=availability), patch.object(app, "tap") as tap, \
                 patch.object(app, "adb"):
                if right_end and connected:
                    app_exhaust.program_timer("test", "My Device", "addr", START, END, SPEED)
                else:
                    with self.assertRaises((ValueError, ConnectionError)):
                        app_exhaust.program_timer("test", "My Device", "addr", START, END, SPEED)
                self.assertEqual(sum(call.args[1] == "[58,2130][1022,2248]" for call in tap.call_args_list),
                                 int(right_end and connected))

    def test_confirmation_needs_new_device_time_and_the_right_percent_level(self):
        before = {"received_utc": "before", "device_time_unix": 1}
        after = {"received_utc": "after", "device_time_unix": 2}
        inactive = (before, {"modeType": 13, "maxSpeed": 25})
        active = (after, config())
        args = ("emulator-1", "My Device", "addr", "pi", "test-id", START, END, SPEED)
        with patch.object(app_exhaust, "read_blower", side_effect=[inactive, active, active]), \
             patch.object(app_exhaust, "program_timer") as program:
            self.assertTrue(app_exhaust.set_timer(*args)["write_sent"])
            self.assertFalse(app_exhaust.set_timer(*args)["write_sent"])
            program.assert_called_once_with(*args[:3], START, END, SPEED)
        for readback in ((before, config()), (after, config(maxSpeed=25)), (after, config(timePeriod=[]))):
            with patch.object(app_exhaust, "read_blower", side_effect=[inactive, readback]), \
                 patch.object(app_exhaust, "program_timer") as program, self.assertRaisesRegex(ValueError, "confirm"):
                app_exhaust.set_timer(*args)
            program.assert_called_once()

    def test_environment_strategy_and_level_checked_before_saving(self):
        initial = [("Inline Fan", BOX), ("Environmental Mode", BOX)]
        draft = initial + [("Mode\nTemperature & Humidity", BOX)]
        picker = [("Temperature & Humidity", BOX), ("Temperature Priority", BOX), ("Humidity Priority", BOX)]
        final = initial + [("Mode\nHumidity Priority", BOX), ("Wind Speed", "[81,657][330,723]"),
                           ("30%", "[547,637][999,743]"), ("Turn on", "[58,2130][1022,2248]")]
        for wanted_strategy in (True, False):
            panel = final if wanted_strategy else [(label.replace("Humidity Priority", "Temperature Priority"), b)
                                                   for label, b in final]
            with self.subTest(wanted_strategy=wanted_strategy), \
                 patch.object(app_exhaust, "blower_card", return_value=BOX), patch.object(app, "ble_open", return_value=True), \
                 patch.object(app_exhaust, "choose_speed"), patch.object(app, "adb"), patch.object(app, "tap") as tap, \
                 patch.object(app, "view", side_effect=[initial, draft, picker, panel, panel]):
                args = ("test", "My Device", "addr", "humidity", SPEED)
                if wanted_strategy:
                    app_exhaust.program_environment(*args)
                else:
                    with self.assertRaisesRegex(ValueError, "environment strategy"):
                        app_exhaust.program_environment(*args)
                self.assertEqual(sum(call.args[1] == "[58,2130][1022,2248]" for call in tap.call_args_list),
                                 int(wanted_strategy))

    def test_environment_confirms_only_the_matching_mode(self):
        before = {"received_utc": "before", "device_time_unix": 1}
        after = {"received_utc": "after", "device_time_unix": 2}
        previous = (before, config(modeType=13, maxSpeed=25))
        active = (after, config(modeType=8))
        args = ("emulator-1", "My Device", "addr", "pi", "test-id", "humidity", SPEED)
        with patch.object(app_exhaust, "read_blower", side_effect=[previous, active, active]), \
             patch.object(app_exhaust, "program_environment") as program:
            self.assertEqual(app_exhaust.set_environment(*args)["modeType"], 8)
            self.assertFalse(app_exhaust.set_environment(*args)["write_sent"])
            program.assert_called_once_with(*args[:3], "humidity", SPEED)
        with patch.object(app_exhaust, "read_blower", side_effect=[previous, (after, config(modeType=13))]), \
             patch.object(app_exhaust, "program_environment"), self.assertRaisesRegex(ValueError, "confirm"):
            app_exhaust.set_environment(*args)
