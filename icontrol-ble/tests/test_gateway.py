import json
from pathlib import Path
from tempfile import NamedTemporaryFile
import unittest
from unittest.mock import MagicMock, call, patch

import app_gateway as app
import app_light

DATA = Path(__file__).parent / "data"
NAME = "MH-CB43-EXAMPLE"
ADDRESS = "00:00:00:00:AA:01"
OPEN = ("  id: 0  address: xx:xx:xx:xx:aa:01  transport: BT_TRANSPORT_LE  "
        "ch_state: GATT_CH_OPEN, ACL holders gatt_if: com.marspro.meizhi (86), ")


class AppTest(unittest.TestCase):
    def setUp(self):
        self.entries = app.parse_view((DATA / "app.xml").read_bytes())
        # The tests simulate a separate installation, even while a real gateway is running.
        test_module = NamedTemporaryFile()
        self.addCleanup(test_module.close)
        module_path = patch.object(app, "__file__", test_module.name)
        module_path.start()
        self.addCleanup(module_path.stop)

    def test_dashboard_and_units(self):
        readings, ports = app.dashboard(self.entries, NAME)
        self.assertEqual(readings["humidity"], {"value": 58.2, "unit": "%"})
        self.assertEqual(readings["temperature"]["value"], 24.5)
        self.assertNotIn("vpd", readings)
        self.assertEqual(ports["Licht 1"], ["Manueller Modus", "OFF"])
        self.assertFalse(any("Fremd" in label for label, _ in self.entries))

    def test_dashboard_and_light_in_english_emulator(self):
        entries = [(label.replace("Temperatur\n", "Temperature\n").replace("Feuchtigkeit", "Humidity")
                    .replace("Licht 1", "Light 1").replace("Manueller Modus", "Manual Mode"), bounds)
                   for label, bounds in self.entries]
        values, ports = app.dashboard(entries, NAME)
        self.assertEqual(values["humidity"]["value"], 58.2)
        self.assertIn("Light 1", ports)
        self.assertFalse(app_light.card(entries, NAME, "Licht 1")[0])

    def test_back_to_dashboard_after_climate_operation(self):
        pane = [(NAME, "name"), ("Dashboard", "nav"), ("Climate Settings", "climate")]
        with patch.object(app, "view", side_effect=[pane, self.entries]), patch.object(app, "tap") as tap:
            result = app.open_dashboard("test", NAME)
            self.assertEqual(result, self.entries)
            tap.assert_called_once_with("test", "nav")

    def test_competing_switch_call_and_release(self):
        with app.ui_session():
            with self.assertRaisesRegex(ConnectionError, "Another gateway call"):
                app_light.switch("test", NAME, ADDRESS, "Licht 1", True)
        with app.ui_session():
            pass

    def test_detect_vanished_adb_target(self):
        failed = app.subprocess.CompletedProcess([], 255, stdout=b"", stderr=b"error: device 'emulator-1234' not found")
        with patch.object(app.subprocess, "run", return_value=failed), self.assertRaisesRegex(ConnectionError, "adb devices"):
            app.adb("emulator-1234", "get-state")

    def test_radio_loss_before_write_pulse(self):
        panel = [("Licht 1", ""), ("Schalter", "[0,0][100,100]")]
        with patch.object(app_light, "view", side_effect=[self.entries, panel]), \
             patch.object(app_light, "open_dashboard", return_value=self.entries), \
             patch.object(app_light, "ble_open", side_effect=[True, False]), \
             patch.object(app_light, "tap") as tap:
            with self.assertRaisesRegex(ConnectionError, "before operating"):
                app_light.switch("test", NAME, ADDRESS, "Licht 1", True)
        tap.assert_called_once_with("test", app_light.card(self.entries, NAME, "Licht 1")[1])

    def test_already_off_needs_no_pulse(self):
        with patch.object(app_light, "view", return_value=self.entries), \
             patch.object(app_light, "open_dashboard", return_value=self.entries), \
             patch.object(app_light, "ble_open", return_value=True), patch.object(app_light, "tap") as tap:
            report = app_light.switch("test", NAME, ADDRESS, "Licht 1", False)
        self.assertFalse(report["write_sent"])
        tap.assert_not_called()

    def test_exactly_one_pulse_with_and_without_confirmation(self):
        panel = [("Licht 1", ""), ("Schalter", "[0,0][10,10]")]
        for confirmed in (True, False):
            end = [(label.replace("OFF", "10%"), b) for label, b in self.entries] if confirmed else self.entries
            with self.subTest(confirmed=confirmed), patch.object(app_light, "time"), \
                 patch.object(app_light, "view", side_effect=[self.entries, panel, panel, end, end, end]), \
                 patch.object(app_light, "open_dashboard", return_value=self.entries), \
                 patch.object(app_light, "ble_open", return_value=True), patch.object(app_light, "adb"), \
                 patch.object(app_light, "tap") as tap:
                if confirmed:
                    self.assertTrue(app_light.switch("test", NAME, ADDRESS, "Licht 1", True)["write_sent"])
                else:
                    with self.assertRaisesRegex(ValueError, "not confirmed"):
                        app_light.switch("test", NAME, ADDRESS, "Licht 1", True)
                self.assertEqual(sum(call.kwargs.get("right", False) for call in tap.call_args_list), 1)

    def test_no_foreign_devices_and_no_invalid_measurement(self):
        with self.assertRaises(ValueError):
            app.dashboard(self.entries, "Other Device")
        for original, replacement in (("58,2", "101"), ("58,2", "NaN"), ("°C", "°F"),
                                      ("VPD", "Temperatur")):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                app.dashboard([(s.replace(original, replacement), b) for s, b in self.entries], NAME)
        with self.assertRaises(ValueError):
            app.parse_view(b"UI hierarchy could not be dumped")

    def test_gatt_current_unique_for_app_and_target(self):
        self.assertTrue(app.connected(OPEN, ADDRESS))
        self.assertTrue(app.connected(OPEN.replace("xx:xx:xx:xx", "00:00:00:00"), ADDRESS))
        for wrong in ("stack::gatt 2026-11-22 " + OPEN, OPEN + "\n" + OPEN,
                      OPEN.replace("aa:01", "aa:02"), OPEN.replace("GATT_CH_OPEN", "GATT_CH_CLOSED"),
                      OPEN.replace("com.marspro.meizhi", "andere.app")):
            self.assertFalse(app.connected(wrong, ADDRESS))

    def test_pi_config_needs_monitor_and_own_emulator(self):
        card = [(NAME + "\nTemperature\nAVG\n22 °C", "[1,1][99,99]")]
        device = "emulator-5584"
        ssh = MagicMock()
        reader = ssh.return_value.__enter__.return_value
        row = {"device_time_unix": 1001, "config": {"target": {"humi": {"targetDay": 60}}}}
        reader.stdout.readline.return_value = b'{"ready":true}\n'
        reader.communicate.return_value = (json.dumps(row).encode(), None)
        reader.returncode = 0
        with patch.object(app, "view", return_value=card), patch.object(app.subprocess, "Popen", ssh), \
             patch.object(app.select, "select", return_value=([reader.stdout], [], [])), \
             patch.object(app, "adb") as adb:
            with self.assertRaisesRegex(ValueError, "emulator"):
                app.fetch_config("my-tablet", NAME, ADDRESS, "pi", "EXAMPLE")
            adb.assert_not_called()
            adb.side_effect = [b"1", ("state: ON\n" + OPEN + "\n" + OPEN).encode()]
            with self.assertRaisesRegex(ConnectionError, "Another GATT"):
                app.fetch_config(device, NAME, ADDRESS, "pi", "EXAMPLE")
            ssh.assert_not_called()
            adb.side_effect = [b"1", b"state: ON\n"]
            self.assertEqual(app.fetch_config(device, NAME, ADDRESS, "pi", "EXAMPLE"), row)
            self.assertIn("--ready-signal", ssh.call_args.args[0])
            adb.side_effect = [b"1", ("state: ON\n" + OPEN).encode()]
            reader.stdout.readline.return_value = b""
            with self.assertRaisesRegex(ConnectionError, "readiness"):
                app.fetch_config(device, NAME, ADDRESS, "pi", "EXAMPLE")
            self.assertNotIn(call(device, "shell", "svc", "bluetooth", "disable"), adb.call_args_list)

    def test_radio_release_restores_bluetooth_even_on_error(self):
        device = "emulator-5584"
        ssh = MagicMock()
        reader = ssh.return_value.__enter__.return_value
        reader.stdout.readline.return_value = b'{"ready":true}\n'
        with patch.object(app, "view", return_value=[(NAME + "\nTemperatur\nAVG\n", "card")]), \
             patch.object(app, "adb", side_effect=[b"1", ("state: ON\n" + OPEN).encode(), b"", b""]) as adb, \
             patch.object(app.subprocess, "Popen", ssh), patch.object(app.select, "select", return_value=([1], [], [])), \
             patch.object(app, "wait_radio", side_effect=ConnectionError("Radio status")):
            with self.assertRaisesRegex(ConnectionError, "Radio status"):
                app.fetch_config(device, NAME, ADDRESS, "pi", "EXAMPLE")
            self.assertEqual(adb.call_args_list[-2:], [call(device, "shell", "svc", "bluetooth", "disable"),
                                                       call(device, "shell", "svc", "bluetooth", "enable")])

    def test_light_only_in_unambiguous_manual_state(self):
        self.assertFalse(app_light.card(self.entries, NAME, "Licht 1")[0])
        for s in ("ON", "20%"):
            changed = [(l.replace("OFF", s), b) for l, b in self.entries]
            self.assertTrue(app_light.card(changed, NAME, "Licht 1")[0])
        for s in ("Timer", "Zeitgesteuerter Modus"):
            changed = [(l.replace("Manueller Modus", s), b) for l, b in self.entries]
            with self.assertRaises(ValueError):
                app_light.card(changed, NAME, "Licht 1")
