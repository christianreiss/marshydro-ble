from tempfile import NamedTemporaryFile
import unittest
from unittest.mock import patch

import app_gateway as app
import app_outlet


BOUNDS = "[4,10][104,90]"


def overview(on=False, english=True):
    title, mode, yes = ("Socket", "Manual Mode", "ON") if english else ("Steckdose", "Manueller Modus", "Ein")
    return [("iHub-4AC", BOUNDS)] + [
        (f"{n} - {title}\n{mode}\n{yes if n < 4 or on else 'OFF'}", BOUNDS)
        for n in range(1, 5)]


class OutletTest(unittest.TestCase):
    def setUp(self):
        private_lock = NamedTemporaryFile()
        self.addCleanup(private_lock.close)
        module = patch.object(app, "__file__", private_lock.name)
        module.start()
        self.addCleanup(module.stop)

    def test_all_four_cards_in_both_languages(self):
        for english in (True, False):
            cards = app_outlet.four_outlets(overview(english=english))
            self.assertEqual([app_outlet.manual_state(cards[n]) for n in range(1, 5)],
                             [True, True, True, False])
        for entries in (overview()[:-1], overview() + overview()[-1:], overview()[1:]):
            with self.assertRaises(ValueError):
                app_outlet.four_outlets(entries)

    def test_english_device_card_stays_assigned_to_the_target(self):
        start = [("My Device\nTemperature\nAVG\n25 °C", BOUNDS)]
        dashboard = [("My Device", BOUNDS), ("Dashboard", BOUNDS)]
        with patch.object(app, "view", side_effect=[start, dashboard]), patch.object(app, "tap") as tap:
            self.assertEqual(app.open_dashboard("test", "My Device"), dashboard)
            tap.assert_called_once_with("test", BOUNDS)
        with patch.object(app, "view", return_value=start + [("Connection lost", BOUNDS)]), \
             patch.object(app, "tap") as tap, self.assertRaises(ConnectionError):
            app.open_dashboard("test", "My Device")
        tap.assert_not_called()

    def test_no_pulses_at_target_position_foreign_mode_or_missing_radio(self):
        for mode, radio, error in (("Manual Mode", True, None), ("Cycle Mode", True, ValueError),
                                   ("Manual Mode", False, ConnectionError)):
            card = {4: ("4 - Socket", mode, "OFF", BOUNDS)}
            with self.subTest(mode=mode, radio=radio), patch.object(app_outlet, "hub", return_value=card), \
                 patch.object(app, "ble_open", return_value=radio), patch.object(app, "tap") as tap:
                if error:
                    with self.assertRaises(error):
                        app_outlet.switch("test", "My Device", "addr", 4, False)
                else:
                    self.assertFalse(app_outlet.switch("test", "My Device", "addr", 4, False)["write_sent"])
                tap.assert_not_called()

    def test_one_pulse_even_if_ack_is_missing(self):
        card = app_outlet.four_outlets(overview())
        panel = [("4 - Socket", BOUNDS), ("Switch", BOUNDS)]
        for confirmed in (False, True):
            views = [panel, panel] + [overview(on=confirmed)] * 3
            with self.subTest(confirmed=confirmed), patch.object(app_outlet, "hub", return_value=card), \
                 patch.object(app, "ble_open", return_value=True), patch.object(app, "view", side_effect=views), \
                 patch.object(app, "adb"), patch.object(app, "tap") as tap, patch.object(app_outlet, "time"):
                if confirmed:
                    self.assertTrue(app_outlet.switch("test", "My Device", "addr", 4, True)["app_on"])
                else:
                    with self.assertRaisesRegex(ValueError, "not confirmed"):
                        app_outlet.switch("test", "My Device", "addr", 4, True)
                tap.assert_called_once_with("test", BOUNDS, right=True)

    def test_humidity_role_from_fresh_config_and_retry(self):
        def report(seconds, fields):
            return {"received_utc": "example time", "device_time_unix": seconds,
                    "config": {"device": {"ps4": {"O4": fields}}}}

        inactive = report(1, {"humiAdd": 2})
        active = report(2, {"modeType": 4, "humiAdd": 2})
        with patch.object(app, "fetch_config_locked", side_effect=[inactive, active, active]) as read, \
             patch.object(app_outlet, "program_humidity") as program:
            args = ("emulator-1", "My Device", "addr", 4, "dehumidify", "pi", "test-id")
            first = app_outlet.humidity_role(*args)
            self.assertTrue(first["write_sent"])
            self.assertEqual((first["device_time_unix"], first["modeType"], first["humiAdd"]), (2, 4, 2))
            self.assertFalse(app_outlet.humidity_role(*args)["write_sent"])
            program.assert_called_once_with(*args[:4], ("Entfeuchten", "Dehumidify"))
            self.assertEqual(read.call_count, 3)
        with patch.object(app, "fetch_config_locked", side_effect=[active, active]), \
             patch.object(app_outlet, "program_humidity") as program, self.assertRaisesRegex(ValueError, "confirm"):
            app_outlet.humidity_role(*args[:4], "humidify", *args[5:])
        program.assert_called_once()
        with patch.object(app, "fetch_config_locked", side_effect=[inactive, ConnectionError("ADB target missing"), active]), \
             patch.object(app_outlet, "program_humidity") as program:
            with self.assertRaisesRegex(ValueError, "Humidity role not confirmed"):
                app_outlet.humidity_role(*args)
            self.assertFalse(app_outlet.humidity_role(*args)["write_sent"])
            program.assert_called_once()
        active["config"]["device"]["ps4"] = {}
        with patch.object(app, "fetch_config_locked", return_value=active), \
             patch.object(app_outlet, "program_humidity") as program, self.assertRaisesRegex(ValueError, "O4"):
            app_outlet.humidity_role(*args)
        program.assert_not_called()

    def test_role_selection_writes_only_at_the_wanted_port_with_all_day_runtime(self):
        title = "4 - Socket"
        initial = [(title, BOUNDS), ("Environmental Mode", BOUNDS)]
        fields = [(title, BOUNDS), ("Equipment type", BOUNDS), ("Whole day", BOUNDS), ("Turn on", "[1,1][3,3]")]
        panel = fields + [("Raise temp", BOUNDS)]
        picker = [("Humidify", BOUNDS), ("Dehumidify", BOUNDS)]
        selected = fields + [("Humidify", BOUNDS)]
        for valid in (True, False):
            views = [initial, panel, picker, selected, selected, overview()] if valid else [
                initial, [(label, b) for label, b in panel if label != "Whole day"]]
            with self.subTest(valid=valid), patch.object(app_outlet, "hub", return_value=app_outlet.four_outlets(overview())), \
                 patch.object(app_outlet, "require_ble"), patch.object(app_outlet, "left_of_card"), \
                 patch.object(app, "view", side_effect=views), patch.object(app, "adb"), patch.object(app, "tap") as tap:
                args = ("test", "My Device", "addr", 4, ("Befeuchten", "Humidify"))
                if valid:
                    app_outlet.program_humidity(*args)
                else:
                    with self.assertRaisesRegex(ValueError, "Ganzer Tag"):
                        app_outlet.program_humidity(*args)
                self.assertEqual(sum(call.args[-1] == "[1,1][3,3]" for call in tap.call_args_list), int(valid))

    def test_timer_activates_only_visible_stored_plan(self):
        title = "4 - Socket"
        initial = [(title, BOUNDS), ("Timer Mode", BOUNDS)]
        panel = [(title, BOUNDS), ("08:00 AM-08:00 PM", BOUNDS), ("Repeat\nEvery Day", BOUNDS),
                 ("Turn on", "[1,1][3,3]")]
        period = {"enabled": 1, "startTime": 28800, "endTime": 72000, "weekmask": 127}
        for mask in (127, 62):
            with self.subTest(mask=mask), patch.object(app_outlet, "hub", return_value=app_outlet.four_outlets(overview())), \
                 patch.object(app_outlet, "require_ble"), patch.object(app_outlet, "left_of_card"), \
                 patch.object(app, "view", side_effect=[initial, panel, panel, overview()]), \
                 patch.object(app, "adb"), patch.object(app, "tap") as tap:
                args = ("test", "My Device", "addr", 4, "timer", {"timePeriod": [dict(period, weekmask=mask)]})
                if mask == 127:
                    app_outlet.program_mode(*args)
                else:
                    with self.assertRaisesRegex(ValueError, "timer phases"):
                        app_outlet.program_mode(*args)
                self.assertEqual(sum(call.args[-1] == "[1,1][3,3]" for call in tap.call_args_list), int(mask == 127))

    def test_mode_requires_fresh_readback_and_keeps_programs(self):
        plan = {"cycleTime": {"startTime": 79980, "openDur": 18, "closeDur": 12}}
        before = ({"received_utc": "before", "device_time_unix": 1}, plan)
        ready = ({"received_utc": "after", "device_time_unix": 2}, dict(plan, modeType=2))
        args = ("emulator-1", "My Device", "addr", 4, "cycle", "pi", "test-id")
        with patch.object(app_outlet, "read_outlet", side_effect=[before, ready, ready]), \
             patch.object(app_outlet, "program_mode") as program:
            self.assertEqual(app_outlet.set_mode(*args)["device_time_unix"], 2)
            self.assertFalse(app_outlet.set_mode(*args)["write_sent"])
            program.assert_called_once_with(*args[:5], plan)
        for report, config in ((before[0], ready[1]), (ready[0], dict(ready[1], cycleTime={})),
                               (ready[0], plan)):
            with patch.object(app_outlet, "read_outlet", side_effect=[before, (report, config)]), \
                 patch.object(app_outlet, "program_mode") as program, self.assertRaises(ValueError):
                app_outlet.set_mode(*args)
            program.assert_called_once()
