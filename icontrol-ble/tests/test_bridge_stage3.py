"""Stage 3 of the bridge: outlet timers, switching bus devices, dehumidifier level, alarms, connection indicators, outlet names, hiding.

Everything runs against the simulated broker and the simulated gatttool partner. The assumptions about mOnOff and mLevel of the
bus devices have not been verified on the real device yet; this only shows that the bridge implements them as described."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

import ble_command
import ble_bridge
from ble_bridge import Bridge, Config, ConfigError
from simulation import APP, CONFIG, IV, KEY, DEVICE_ID, wait_for
import test_bridge as tb
from test_bridge import ENTITY_COUNT, BridgeTestCase, PREFIX, STATUS, raw_request


PHASE = {"weekmask": 127, "startTime": 28800, "endTime": 72000}


def phases(active=(0,)):
    """Five phases like on the real device: only the listed ones carry enabled."""
    return [dict(PHASE, enabled=1) if index in active else dict(PHASE) for index in range(5)]


def stage3(mutation=None):
    """The configuration of the real device (firmware 3.8, 2026-12-21) with the grow lamp on O3 and the test outlet O4."""
    config = copy.deepcopy(CONFIG)
    device = config["device"]
    device["blower"] = {"modeType": 8, "mOnOff": 1, "mLevel": 25, "maxSpeed": 25,
                        "timePeriod": [{"enabled": 1, "weekmask": 127, "startTime": 28800, "endTime": 72000,
                                        "brightness": 25}]}
    device["fan"] = {"mOnOff": 1, "mLevel": 1, "maxSpeed": 1}
    device["humidifier"] = {"modeType": 4, "mLevel": 1}
    device["dehumidifier"] = {"modeType": 4, "mOnOff": 1}
    device["ps4"]["O3"] = {"modeType": 1, "mOnOff": 1, "tempAdd": 1, "timePeriod": phases()}  # tempAdd keeps the request above one frame (400 bytes)
    device["ps4"]["O4"] = {"mOnOff": 1, "tempAdd": 1, "humiAdd": 2,
                           "cycleTime": {"openDur": 10, "closeDur": 12, "times": 3, "weekmask": 127},
                           "timePeriod": phases()}
    if mutation:
        mutation(config)
    return config


def entity_keys(cfg, seen=(), config_keys=None):
    return {(e.component, e.obj) for e in ble_bridge.entities(cfg, seen, config_keys=config_keys)}


class Temp(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def file(self, **ini_args):
        path = Path(self.temp.name) / "bridge.conf"
        path.write_text(tb.ini_text(1883, **ini_args))
        path.chmod(0o600)
        return str(path)

    def config_keys(self, **ini_args):
        return Config(self.file(**ini_args))


class PureTest(unittest.TestCase):
    def test_single_active_phase_of_the_timer(self):
        good = {"timePeriod": phases()}
        self.assertEqual(ble_bridge.timer_phase(good), (0, None))
        self.assertEqual(ble_bridge.timer_phase({"timePeriod": phases((3,))}), (3, None))
        cases = [({}, "timer"), ({"timePeriod": {}}, "timer"), ({"timePeriod": [1]}, "timer"),
                  ({"timePeriod": []}, "No phase"), ({"timePeriod": phases(())}, "No phase"),
                  ({"timePeriod": phases((0, 1))}, "2 phases"), ({"timePeriod": phases((0, 2, 4))}, "3 phases"),
                  ({"timePeriod": [dict(PHASE, enabled=0)]}, "No phase"),
                  ({"timePeriod": [dict(PHASE, enabled=True)]}, "No phase"),
                  ({"timePeriod": [dict(PHASE, enabled=1, weekmask=62)]}, "weekmask"),
                  ({"timePeriod": [dict(PHASE, enabled=1, weekmask="127")]}, "weekmask"),
                  ({"timePeriod": [{"enabled": 1, "startTime": 1, "endTime": 2}]}, "weekmask")]
        for obj, reason in cases:
            with self.subTest(obj=obj):
                index, text = ble_bridge.timer_phase(obj)
                self.assertIsNone(index)
                self.assertIn(reason, text)

    def test_config_topic_for_timer_enables_and_level(self):
        cfg = SimpleNamespace(switchable_outlets=("O4",), light_switchable=False, schedule_outlets=("O3", "O4"),
                              switchable_devices=("fan", "humidifier", "dehumidifier"))
        config_keys = ble_bridge.build_config(stage3(), cfg)
        self.assertEqual({k: v for k, v in config_keys.items() if "timer" in k or "enable" in k or "level_select" in k},
                         {"outlet_o3_timer_start": "08:00", "outlet_o3_timer_end": "20:00",
                          "outlet_o4_timer_start": "08:00", "outlet_o4_timer_end": "20:00",
                          "fan_enable": "ON", "humidifier_enable": "OFF", "dehumidifier_enable": "ON",
                          "dehumidifier_level_select": "Low"})
        self.assertNotIn("exhaust_enable", config_keys)
        # Without the enable in the configuration file none of it is in the topic.
        empty = ble_bridge.build_config(stage3(), SimpleNamespace(switchable_outlets=(), light_switchable=False,
                                                                       schedule_outlets=(), switchable_devices=()))
        self.assertFalse([k for k in empty if "timer" in k or "enable" in k or "level_select" in k])

    def test_timer_times_only_in_whole_minutes_and_only_with_unique_phase(self):
        cfg = SimpleNamespace(switchable_outlets=(), light_switchable=False, schedule_outlets=("O3",), switchable_devices=())

        def timer(*phase_list):
            return stage3(lambda c: c["device"]["ps4"]["O3"].update(timePeriod=list(phase_list)))

        config_keys = ble_bridge.build_config(timer(dict(PHASE, enabled=1, startTime=28830)), cfg)
        self.assertEqual((config_keys.get("outlet_o3_timer_start"), config_keys["outlet_o3_timer_end"]), (None, "20:00"))
        self.assertNotIn("outlet_o3_timer_start", config_keys)
        config_keys = ble_bridge.build_config(timer(dict(PHASE, enabled=1), dict(PHASE, enabled=1)), cfg)
        self.assertFalse([k for k in config_keys if "timer" in k])
        config_keys = ble_bridge.build_config(timer(dict(PHASE, enabled=1, weekmask=64)), cfg)
        self.assertFalse([k for k in config_keys if "timer" in k])

    def test_dehumidifier_level_from_config(self):
        cases = [({}, "Low"), ({"mLevel": 1}, "High"), ({"mLevel": 2}, None), ({"mLevel": 0}, None),
                  ({"mLevel": True}, None), ({"mLevel": "1"}, None)]
        for obj, expected in cases:
            with self.subTest(obj=obj):
                self.assertEqual(ble_bridge.level_state(obj), expected)
        self.assertIsNone(ble_bridge.level_state(None))

    def test_alarm_fields(self):
        data = {"blower": {"modeType": 8, "level": 0}, "fan": {"on": 1, "alarm": 2},
                "dehumidifier": {"modeType": 4, "alarm": 5}, "humidifier": {},
                "alarmLast": {"id": 17, "epoch": 1797765567, "devType": 26}}
        self.assertEqual(ble_bridge.alarm_fields(data), {
            "exhaust_alarm": 0, "fan_alarm": 2, "humidifier_alarm": 0, "dehumidifier_alarm": 5,
            "dehumidifier_water_tank_full": "ON", "last_alarm": "2026-12-20T11:19:27+00:00",
            "last_alarm_attributes": {"id": 17, "devType": 26}})
        # Without a block there is no raw code, without alarmLast no last alarm.
        self.assertEqual(ble_bridge.alarm_fields({"sensor": {"temp": 20}}), {})
        self.assertEqual(ble_bridge.alarm_fields({"dehumidifier": {"alarm": 0}}),
                         {"dehumidifier_alarm": 0, "dehumidifier_water_tank_full": "OFF"})
        for bad in ("5", 5.0, True, -1, 256, None, [5]):
            with self.subTest(alarm=bad):
                self.assertEqual(ble_bridge.alarm_fields({"dehumidifier": {"alarm": bad}}), {})
        self.assertEqual(ble_bridge.alarm_fields({"dehumidifier": {"alarm": 4}})["dehumidifier_water_tank_full"], "OFF")

    def test_last_alarm_invalid_time_and_partial_data(self):
        for epoch in (0, -1, 1.5, "1797765567", True, None, 946684799, 4102444801):
            with self.subTest(epoch=epoch):
                self.assertEqual(ble_bridge.alarm_fields({"alarmLast": {"id": 1, "epoch": epoch}}), {})
        self.assertEqual(ble_bridge.alarm_fields({"alarmLast": "x"}), {})
        part_item = ble_bridge.alarm_fields({"alarmLast": {"epoch": 946684800, "id": "3", "devType": -1}})
        self.assertEqual(part_item, {"last_alarm": "2000-01-01T00:00:00+00:00", "last_alarm_attributes": {}})

    def test_iron_rule_dehumidifier_level_is_never_written(self):
        for table in (ble_bridge.NUMBERS, ble_bridge.SELECTS, ble_bridge.TEXTS):
            for entry in table.values():
                self.assertNotEqual(entry[0][:2], ["device", "dehumidifier"])

        class Fake:
            def __init__(self):
                self.sent = []

            def publish(self, topic, payload, retain=False):
                self.sent.append((topic, json.loads(payload)))

        bridge = Bridge.__new__(Bridge)
        bridge.cfg, bridge.mqtt = SimpleNamespace(topic=PREFIX), Fake()
        bridge.apply_change = lambda *args: self.fail("No request may be created")
        old = {"modeType": 4, "mOnOff": 1}
        for new in ({"modeType": 4, "mOnOff": 1, "level": 1}, {"modeType": 4, "mOnOff": 1, "level": 0}):
            with self.assertLogs("icontrol-bridge", "ERROR"):
                bridge.apply_bus_device("switch/dehumidifier_enable", "ON", ["device", "dehumidifier"], old, new,
                                         "ON", None)
        self.assertEqual([m["ok"] for _, m in bridge.mqtt.sent], [False, False])
        with self.assertLogs("icontrol-bridge", "ERROR"):
            bridge.apply_bus_device("x", "ON", ["device", "dehumidifier"], {"level": 2, "mOnOff": 1}, {"mOnOff": 1}, "ON", None)
        with self.assertLogs("icontrol-bridge", "ERROR"):
            bridge.apply_bus_device("x", "ON", ["device", "dehumidifier"], {"level": 2}, {"level": 3}, "ON", None)


class ConfigStage3Test(Temp):
    def test_default_and_lists(self):
        cfg = self.config_keys()
        self.assertEqual((cfg.schedule_outlets, cfg.switchable_devices, cfg.hidden, cfg.outlet_names), ((), (), (), {}))
        cfg = self.config_keys(schedule="o3, O1 O3", switchable_devices="Dehumidifier, fan fan", hidden="Light2,exhaust")
        self.assertEqual((cfg.schedule_outlets, cfg.switchable_devices, cfg.hidden),
                         (("O3", "O1"), ("dehumidifier", "fan"), ("light2", "exhaust")))
        self.assertEqual(self.config_keys(schedule="", switchable_devices="", hidden="").switchable_devices, ())
        preview = cfg.preview()["devices"]
        self.assertEqual((preview["schedule_outlets"], preview["switchable_devices"], preview["hidden"]),
                         (["O3", "O1"], ["dehumidifier", "fan"], ["light2", "exhaust"]))

    def test_unknown_names_are_a_config_error(self):
        cases = [(dict(schedule="O5"), "schedule_outlets.*is not an outlet"), (dict(schedule="O3 ; x"), "is not an outlet"),
                  (dict(switchable_devices="fridge"), "switchable_devices.*is not a switchable device"),
                  (dict(switchable_devices="light1"), "is not a switchable device"),
                  # The exhaust has permanent power and supplies the bus: no switch.
                  (dict(switchable_devices="exhaust"), "is not a switchable device"),
                  (dict(switchable_devices="fan, exhaust"), "is not a switchable device"),
                  (dict(hidden="fridge"), "hidden.*cannot be hidden"),
                  (dict(hidden="light1"), "light1 is in both light_switchable and hidden"),
                  (dict(switchable_devices="fan", hidden="light2, fan"),
                   "fan is in both switchable_devices and hidden"),
                  (dict(switchable_devices="dehumidifier", hidden="dehumidifier"), "dehumidifier is in both")]
        for ini, pattern in cases:
            with self.subTest(ini=ini):
                with self.assertRaisesRegex(ConfigError, pattern):
                    self.config_keys(**ini)

    def test_outlet_names(self):
        cfg = self.config_keys(names="O1:Dehumidifier, o2: Humidifier ,O3:Lamp,O4:Fan inside-2")
        self.assertEqual(cfg.outlet_names, {"O1": "Dehumidifier", "O2": "Humidifier", "O3": "Lamp",
                                           "O4": "Fan inside-2"})
        self.assertEqual(self.config_keys(names="O1:Kitchen 1").outlet_names, {"O1": "Kitchen 1"})
        self.assertEqual(self.config_keys(names="O1:" + "x" * 32).outlet_names, {"O1": "x" * 32})
        self.assertEqual(self.config_keys(names="").outlet_names, {})
        self.assertEqual(cfg.preview()["devices"]["outlet_names"]["O3"], "Lamp")
        for text, pattern in (("O5:Lamp", "form O1:Name"), ("Lamp", "form O1:Name"), ("O1", "form O1:Name"),
                             ("O1:", "1 to 32"), ("O1:" + "x" * 33, "1 to 32"), ("O1:a_b", "1 to 32"),
                             ("O1:a/b", "1 to 32"), ("O1:a\"b", "1 to 32"), ("O1:a{b", "1 to 32"),
                             ("O1:A,O1:B", "twice"), ("O1:A;B", "1 to 32"), ("O1:<b>", "1 to 32")):
            with self.subTest(text=text):
                with self.assertRaisesRegex(ConfigError, pattern):
                    self.config_keys(names=text)

    def test_example_file_with_the_new_options(self):
        example = (tb.ROOT / "tools" / "icontrol-bridge.conf.example").read_text()
        for option in ("schedule_outlets", "switchable_devices", "outlet_names", "hidden"):
            self.assertIn("# " + option + " =", example)
        open_config = example.replace("# schedule_outlets =", "schedule_outlets =").replace("# switchable_devices =", "switchable_devices =")
        open_config = open_config.replace("# outlet_names =", "outlet_names =").replace("# hidden =", "hidden =")
        path = Path(self.temp.name) / "offen.conf"
        path.write_text(open_config)
        cfg = Config(str(path))
        self.assertTrue(cfg.schedule_outlets and cfg.switchable_devices and cfg.outlet_names and cfg.hidden)
        self.assertEqual(Config(tb.ROOT.joinpath("tools", "icontrol-bridge.conf.example").as_posix()).schedule_outlets, ())


class EntitiesTest(Temp):
    def test_outlet_names_change_only_the_display_names(self):
        seen = ble_bridge.OPTIONAL + ble_bridge.OPTIONAL_SYSTEM
        ini = dict(switchable_outlets="O1,O4", schedule="O3", names="O1:Dehumidifier, O2:Humidifier, O3:Lamp, O4:Fan")
        plain = {k: v for k, v in ini.items() if k != "names"}
        with_item = {(e.component, e.obj): e.payload for e in ble_bridge.entities(self.config_keys(**ini), seen)}
        without = {(e.component, e.obj): e.payload for e in ble_bridge.entities(self.config_keys(**plain), seen)}
        self.assertEqual(set(with_item), set(without))
        changed = set()
        for key_path, payload in with_item.items():
            unchanged_payload = dict(payload, name=without[key_path]["name"])
            self.assertEqual(unchanged_payload, without[key_path], key_path)
            if payload["name"] != without[key_path]["name"]:
                changed.add(key_path)
        self.assertEqual({k: with_item[k]["name"] for k in changed}, {
            ("binary_sensor", "outlet_o2"): "Humidifier (O2)", ("binary_sensor", "outlet_o3"): "Lamp (O3)",
            ("switch", "outlet_o1"): "Dehumidifier (O1)", ("switch", "outlet_o4"): "Fan (O4)",
            ("sensor", "outlet_o1_mode"): "Dehumidifier (O1) mode",
            ("sensor", "outlet_o2_mode"): "Humidifier (O2) mode",
            ("sensor", "outlet_o3_mode"): "Lamp (O3) mode",
            ("sensor", "outlet_o4_mode"): "Fan (O4) mode",
            ("select", "outlet_o1_mode_select"): "Dehumidifier (O1) mode select",
            ("select", "outlet_o4_mode_select"): "Fan (O4) mode select",
            ("text", "outlet_o3_timer_start"): "Lamp (O3) timer start",
            ("text", "outlet_o3_timer_end"): "Lamp (O3) timer end"})
        # Without names the previous labels stay.
        self.assertEqual(without[("switch", "outlet_o4")]["name"], "Outlet O4")
        self.assertEqual(without[("text", "outlet_o3_timer_end")]["name"], "Outlet O3 timer end")
        # Partial names: only the named outlet changes.
        part_item = {(e.component, e.obj): e.payload["name"]
                for e in ble_bridge.entities(self.config_keys(names="O3:Lamp"), seen)}
        self.assertEqual((part_item[("binary_sensor", "outlet_o3")], part_item[("binary_sensor", "outlet_o2")]), ("Lamp (O3)", "Outlet O2"))

    def test_hidden_devices_have_no_entities(self):
        seen = ble_bridge.OPTIONAL + ble_bridge.OPTIONAL_SYSTEM
        all_items = entity_keys(self.config_keys(), seen)
        for device_name, entries in ble_bridge.HIDEABLE.items():
            with self.subTest(device_name=device_name):
                # light1 is switchable by default in the test configuration, which excludes hiding it (see below).
                cfg = self.config_keys(hidden=device_name, **({"light": "no"} if device_name == "light1" else {}))
                visible = entity_keys(cfg, seen)
                self.assertEqual(all_items - visible, {e for e in entries if e in all_items})
                self.assertFalse(visible - all_items)
                self.assertTrue(set(entries) <= set(ble_bridge.removed_entities(cfg)))
        self.assertEqual(ble_bridge.HIDEABLE["light2"], (("sensor", "light2_level"),))
        self.assertEqual(ble_bridge.HIDEABLE["light1"],
                         (("sensor", "light1_level"), ("switch", "light1"), ("number", "light1_manual_level")))
        # With everything hidden nothing of the device remains, the outlets and climate values stay.
        cfg = self.config_keys(hidden="exhaust, fan, light2, humidifier, dehumidifier")
        rest = entity_keys(cfg, seen)
        for component, obj in rest:
            for word in ("exhaust", "fan", "light2", "humidifier", "dehumidifier"):
                self.assertNotIn(word, obj)
        self.assertIn(("sensor", "temperature"), rest)
        self.assertIn(("number", "temp_day"), rest)

    def test_hidden_light1_removes_its_three_entities(self):
        seen = ble_bridge.OPTIONAL
        visible = entity_keys(self.config_keys(), seen)
        for entry in (("sensor", "light1_level"), ("switch", "light1"), ("number", "light1_manual_level")):
            self.assertIn(entry, visible)
        cfg = self.config_keys(hidden="light1", light="no")
        self.assertEqual(cfg.hidden, ("light1",))
        rest = entity_keys(cfg, seen)
        for entry in (("sensor", "light1_level"), ("switch", "light1"), ("number", "light1_manual_level")):
            self.assertNotIn(entry, rest)
            self.assertIn(entry, ble_bridge.removed_entities(cfg))
        self.assertIn(("sensor", "light2_level"), rest)
        self.assertEqual(rest, visible - {("sensor", "light1_level"), ("switch", "light1"), ("number", "light1_manual_level")})

    def test_hidden_affects_only_the_named_device(self):
        seen = ble_bridge.OPTIONAL
        cfg = self.config_keys(switchable_devices="fan, humidifier", hidden="dehumidifier")
        rest = entity_keys(cfg, seen)
        self.assertIn(("switch", "fan_enable"), rest)
        self.assertIn(("switch", "humidifier_enable"), rest)
        self.assertNotIn(("switch", "dehumidifier_enable"), rest)
        self.assertNotIn(("select", "dehumidifier_level_select"), rest)

    def test_removed_entries_on_changed_enable(self):
        cfg = self.config_keys(schedule="O3", switchable_devices="dehumidifier")
        gone = ble_bridge.removed_entities(cfg, frozenset())
        # Not enabled: gone. Enabled but without a configuration read yet: only gone once the configuration is known.
        self.assertIn(("text", "outlet_o4_timer_start"), gone)
        self.assertIn(("switch", "fan_enable"), gone)
        self.assertIn(("switch", "humidifier_enable"), gone)
        self.assertNotIn(("text", "outlet_o3_timer_start"), ble_bridge.removed_entities(cfg, None))
        self.assertNotIn(("switch", "dehumidifier_enable"), ble_bridge.removed_entities(cfg, None))
        self.assertIn(("text", "outlet_o3_timer_start"), gone)
        key_path = frozenset({"outlet_o3_timer_start", "dehumidifier_enable", "dehumidifier_level_select"})
        gone = ble_bridge.removed_entities(cfg, key_path)
        self.assertIn(("text", "outlet_o3_timer_end"), gone)
        for stays in (("text", "outlet_o3_timer_start"), ("switch", "dehumidifier_enable"),
                       ("select", "dehumidifier_level_select")):
            self.assertNotIn(stays, gone)
        # There is never a switch for the exhaust, not even as a leftover.
        self.assertNotIn(("switch", "exhaust_enable"), ble_bridge.CONFIG_DYNAMIC)


class TimerTest(BridgeTestCase):
    def test_reading_discovery_and_setting_the_whole_object(self):
        rig = self.rig(peer_config=stage3(), schedule="O3")
        rig.wait_entities(ENTITY_COUNT + 2)
        config_keys = rig.config()
        self.assertEqual((config_keys["outlet_o3_timer_start"], config_keys["outlet_o3_timer_end"]), ("08:00", "20:00"))
        self.assertNotIn("outlet_o4_timer_start", config_keys)
        for obj, name in (("outlet_o3_timer_start", "Outlet O3 timer start"), ("outlet_o3_timer_end", "Outlet O3 timer end")):
            text = rig.discovery("text", obj)
            self.assertEqual((text["name"], text["unique_id"], text["state_topic"], text["command_topic"],
                              text["value_template"], text["min"], text["max"], text["mode"], text["pattern"]),
                             (name, "icontrol_EXAMPLE_" + obj, PREFIX + "/config",
                              f"{PREFIX}/set/text/{obj}", "{{ value_json.%s }}" % obj, 5, 5, "text",
                              "^([01][0-9]|2[0-3]):[0-5][0-9]$"))
        self.assertIsNone(rig.discovery("text", "outlet_o4_timer_start"))
        original = stage3()["device"]["ps4"]["O3"]

        rig.command("text", "outlet_o3_timer_start", "07:30")
        result = rig.wait_results(1)[-1]
        self.assertEqual({k: result[k] for k in ("command", "value", "ok", "before", "after", "code", "write_sent")},
                         {"command": "text/outlet_o3_timer_start", "value": "07:30", "ok": True, "before": "08:00",
                          "after": "07:30", "code": 200, "write_sent": True})
        expected = copy.deepcopy(original)
        expected["timePeriod"][0]["startTime"] = 27000
        requests = rig.partner.events("request")[rig.basis:]
        self.assertEqual([a["request"]["method"] for a in requests], ["getConfigFile", "setConfigField", "getConfigFile"])
        self.assertEqual(requests[1]["raw"], raw_request(["device", "ps4", "O3"], expected))
        self.assertEqual(requests[1]["request"]["params"]["keyPath"], ["device", "ps4", "O3"])
        # The object is so large that the request spans several write frames, and the partner reassembles it.
        frame = ble_command.build_frames(requests[1]["raw"].encode(), KEY.encode(), IV.encode())
        self.assertGreaterEqual(len(frame), 2)
        self.assertEqual(rig.partner.config_keys()["device"]["ps4"]["O3"], expected)
        # Exactly one write request, the inactive phases are unchanged.
        self.assertEqual(len(rig.write_requests()), 1)
        self.assertEqual(rig.partner.config_keys()["device"]["ps4"]["O3"]["timePeriod"][1:], original["timePeriod"][1:])
        self.assertEqual(rig.partner.config_keys()["device"]["ps4"]["O3"]["modeType"], 1)
        wait_for(lambda: rig.config()["outlet_o3_timer_start"] == "07:30", 5, "config topic")

        rig.command("text", "outlet_o3_timer_end", "21:15")
        result = rig.wait_results(2)[-1]
        self.assertEqual((result["ok"], result["before"], result["after"]), (True, "20:00", "21:15"))
        expected["timePeriod"][0]["endTime"] = 76500
        self.assertEqual(rig.write_requests()[1]["params"]["O3"], expected)
        self.assertEqual(rig.partner.config_keys()["device"]["ps4"]["O3"], expected)
        wait_for(lambda: rig.config()["outlet_o3_timer_end"] == "21:15", 5, "config topic")
        # Everything else in the configuration stayed untouched.
        rest = rig.partner.config_keys()
        rest["device"]["ps4"]["O3"] = original
        self.assertEqual(rest, stage3())

    def test_other_active_index_and_outlet_in_manual(self):
        # O4 is manual (no modeType), the timer is stored and still changeable. The fourth phase is active.
        config = stage3(lambda c: c["device"]["ps4"]["O4"].update(timePeriod=phases((3,))))
        rig = self.rig(peer_config=config, schedule="O4", switchable_outlets="")
        rig.wait_entities(ENTITY_COUNT + 2 - 1)
        rig.command("text", "outlet_o4_timer_end", "22:00")
        result = rig.wait_results(1)[-1]
        self.assertTrue(result["ok"], result)
        expected = copy.deepcopy(config["device"]["ps4"]["O4"])
        expected["timePeriod"][3]["endTime"] = 79200
        self.assertEqual(rig.partner.config_keys()["device"]["ps4"]["O4"], expected)
        self.assertNotIn("modeType", rig.partner.config_keys()["device"]["ps4"]["O4"])
        self.assertEqual(rig.config()["outlet_o4_mode"], "Manual")

    def test_independent_of_switchable_outlets(self):
        rig = self.rig(peer_config=stage3(), schedule="O3", switchable_outlets="")
        # Without a switchable outlet there is the binary sensor for O4 instead of the switch and no mode selector, plus the two texts.
        rig.wait_entities(ENTITY_COUNT - 2 + 1 + 2)
        self.assertIsNotNone(rig.discovery("text", "outlet_o3_timer_start"))
        rig.command("text", "outlet_o3_timer_start", "09:00")
        self.assertTrue(rig.wait_results(1)[-1]["ok"])
        rig.command("switch", "outlet_o3", "OFF")
        result = rig.wait_results(2)[-1]
        self.assertFalse(result["ok"])
        self.assertIn("is not enabled for switching commands", result["reason"])
        self.assertEqual(len(rig.write_requests()), 1)

    def test_without_unique_phase_there_are_no_entities_and_no_write_requests(self):
        cases = {
            "no active phase": (lambda c: c["device"]["ps4"]["O3"].update(timePeriod=phases(())), "No phase"),
            "two active phases": (lambda c: c["device"]["ps4"]["O3"].update(timePeriod=phases((0, 1))), "2 phases"),
            "weekmask 62": (lambda c: c["device"]["ps4"]["O3"]["timePeriod"][0].update(weekmask=62), "weekmask"),
            "no timePeriod": (lambda c: c["device"]["ps4"]["O3"].pop("timePeriod"), "timer")}
        for name, (mutation, reason) in cases.items():
            with self.subTest(case=name):
                config = stage3(mutation)
                rig = self.rig(peer_config=config, schedule="O3")
                rig.wait_entities(ENTITY_COUNT)
                config_keys = rig.config()
                self.assertFalse([k for k in config_keys if "timer" in k])
                self.assertIsNone(rig.discovery("text", "outlet_o3_timer_start"))
                self.assertIsNone(rig.discovery("text", "outlet_o3_timer_end"))
                rig.command("text", "outlet_o3_timer_start", "07:00")
                rig.command("text", "outlet_o3_timer_end", "21:00")
                for result in rig.wait_results(2):
                    self.assertFalse(result["ok"])
                    self.assertIn(reason, result["reason"])
                self.assertEqual(rig.write_requests(), [])
                self.assertEqual(rig.partner.config_keys(), config)
                rig.stop_rig()

    def test_not_enabled_outlet_and_unknown_names(self):
        rig = self.rig(peer_config=stage3(), schedule="O3")
        rig.wait_entities(ENTITY_COUNT + 2)
        rig.command("text", "outlet_o4_timer_start", "07:00")
        rig.command("text", "outlet_o1_timer_end", "07:00")
        for result in rig.wait_results(2):
            self.assertFalse(result["ok"])
            self.assertIn("is not enabled for time changes", result["reason"])
        rig.command("text", "outlet_o5_timer_start", "07:00")
        rig.command("text", "outlet_o3_timer_mitte", "07:00")
        rig.command("text", "outlet_o3_timer", "07:00")
        rig.command("text", "outlet_o3_timer_start/x", "07:00")
        self.assertTrue(rig.barrier()["ok"])
        self.assertEqual(len(rig.results()), 3)
        self.assertEqual(rig.logs.count("ignored"), 4)
        self.assertEqual(rig.write_requests(), [])
        self.assertEqual(rig.partner.config_keys(), stage3())
        # Without any enable in the configuration file O3 is rejected too, and there are no entities.
        without = self.rig(peer_config=stage3())
        without.wait_entities(ENTITY_COUNT)
        self.assertIsNone(without.discovery("text", "outlet_o3_timer_start"))
        without.command("text", "outlet_o3_timer_start", "07:00")
        result = without.wait_results(1)[-1]
        self.assertFalse(result["ok"])
        self.assertIn("is not enabled for time changes", result["reason"])
        self.assertEqual(without.write_requests(), [])

    def test_invalid_time_start_equal_end_and_same_value(self):
        rig = self.rig(peer_config=stage3(), schedule="O3")
        rig.wait_entities(ENTITY_COUNT + 2)
        for value in ("24:00", "8:00", "08:00:30", "0800", "08:60", "", "ab:cd", "-8:00"):
            rig.command("text", "outlet_o3_timer_start", value)
        results = rig.wait_results(8)
        for result in results:
            self.assertFalse(result["ok"])
            self.assertIn("HH:MM", result["reason"])
        rig.command("text", "outlet_o3_timer_start", "20:00")
        rig.command("text", "outlet_o3_timer_end", "08:00")
        for result in rig.wait_results(10)[8:]:
            self.assertFalse(result["ok"])
            self.assertIn("must not be equal", result["reason"])
        rig.command("text", "outlet_o3_timer_start", "08:00")
        rig.command("text", "outlet_o3_timer_end", " 20:00 ")
        for result in rig.wait_results(12)[10:]:
            self.assertEqual((result["ok"], result["write_sent"]), (True, False))
        self.assertEqual(rig.write_requests(), [])
        self.assertEqual(rig.partner.config_keys(), stage3())

    def test_window_across_midnight_and_limits(self):
        rig = self.rig(peer_config=stage3(), schedule="O3")
        rig.command("text", "outlet_o3_timer_start", "22:00")
        rig.command("text", "outlet_o3_timer_end", "06:00")
        rig.command("text", "outlet_o3_timer_start", "00:00")
        rig.command("text", "outlet_o3_timer_end", "23:59")
        for result in rig.wait_results(4):
            self.assertTrue(result["ok"], result)
        phase = rig.partner.config_keys()["device"]["ps4"]["O3"]["timePeriod"][0]
        self.assertEqual((phase["startTime"], phase["endTime"]), (0, 86340))
        self.assertEqual([a["params"]["O3"]["timePeriod"][0]["endTime"] for a in rig.write_requests()],
                         [72000, 21600, 21600, 86340])

    def test_code_not_200_is_not_retried(self):
        rig = self.rig(peer_config=stage3(), schedule="O3")
        rig.partner.control(code=400)
        rig.command("text", "outlet_o3_timer_start", "07:30")
        (result,) = rig.wait_results(1)
        self.assertEqual((result["ok"], result["code"], result["before"], result["after"]),
                         (False, 400, "08:00", "08:00"))
        rig.barrier()
        self.assertEqual(len(rig.write_requests()), 1)
        self.assertEqual(rig.partner.config_keys(), stage3())

    def test_readback_compares_the_whole_object(self):
        rig = self.rig(peer_config=stage3(), schedule="O3")
        original = rig.bridge.fetch_config_file
        counter = {"n": 0}

        def tampered():
            config = original()
            counter["n"] += 1
            if counter["n"] == 2:  # The target field matches, but an inactive phase has changed.
                config["device"]["ps4"]["O3"]["timePeriod"][2]["startTime"] = 1
            return config

        rig.bridge.fetch_config_file = tampered
        rig.command("text", "outlet_o3_timer_start", "07:30")
        (result,) = rig.wait_results(1)
        self.assertFalse(result["ok"])
        self.assertIn("differs", result["reason"])
        self.assertEqual(result["after"], "07:30")
        self.assertEqual(len(rig.write_requests()), 1)


class BusDevicesTest(BridgeTestCase):
    ALL = "fan, humidifier, dehumidifier"

    def test_discovery_and_state_from_config(self):
        rig = self.rig(peer_config=stage3(), switchable_devices=self.ALL)
        rig.wait_entities(ENTITY_COUNT + 4)
        config_keys = rig.config()
        self.assertEqual((config_keys["fan_enable"], config_keys["humidifier_enable"], config_keys["dehumidifier_enable"]),
                         ("ON", "OFF", "ON"))
        self.assertNotIn("exhaust_enable", config_keys)
        for name, display_name in (("fan", "Fan"), ("humidifier", "Humidifier"), ("dehumidifier", "Dehumidifier")):
            obj = name + "_enable"
            switch_payload = rig.discovery("switch", obj)
            self.assertEqual((switch_payload["name"], switch_payload["unique_id"], switch_payload["state_topic"], switch_payload["command_topic"],
                              switch_payload["value_template"], switch_payload["payload_on"], switch_payload["payload_off"],
                              switch_payload["state_on"], switch_payload["state_off"]),
                             (display_name + " enable", "icontrol_EXAMPLE_" + obj, PREFIX + "/config",
                              f"{PREFIX}/set/switch/{obj}", "{{ value_json.%s }}" % obj, "ON", "OFF", "ON", "OFF"))
        self.assertIsNone(rig.discovery("switch", "exhaust_enable"))
        select_payload = rig.discovery("select", "dehumidifier_level_select")
        self.assertEqual((select_payload["name"], select_payload["options"], select_payload["state_topic"], select_payload["command_topic"],
                          select_payload["value_template"]),
                         ("Dehumidifier level select", ["Low", "High"], PREFIX + "/config",
                          PREFIX + "/set/select/dehumidifier_level_select",
                          "{{ value_json.dehumidifier_level_select | default('None', true) }}"))
        self.assertEqual(config_keys["dehumidifier_level_select"], "Low")

    def test_entities_only_for_present_devices_and_enables(self):
        config = stage3(lambda c: c["device"].pop("humidifier"))
        rig = self.rig(peer_config=config, switchable_devices=self.ALL)
        # The manual level of the humidifier is dropped with the block, and so is its enable switch.
        rig.wait_entities(ENTITY_COUNT - 1 + 3)
        self.assertIsNone(rig.discovery("switch", "humidifier_enable"))
        self.assertNotIn("humidifier_enable", rig.config())
        self.assertIsNotNone(rig.discovery("switch", "fan_enable"))
        rig.command("switch", "humidifier_enable", "ON")
        result = rig.wait_results(1)[-1]
        self.assertFalse(result["ok"])
        self.assertIn("missing", result["reason"])
        self.assertEqual(rig.write_requests(), [])

    def test_on_and_off_per_device_with_whole_object(self):
        rig = self.rig(peer_config=stage3(), switchable_devices=self.ALL)
        rig.wait_entities(ENTITY_COUNT + 4)
        start = stage3()["device"]
        # (command, value, block, expectation after writing). The humidifier has modeType 4, that does not prevent it.
        sequence = [("fan_enable", "OFF", "fan", {"mLevel": 1, "maxSpeed": 1}),
                 ("fan_enable", "ON", "fan", {"mLevel": 1, "maxSpeed": 1, "mOnOff": 1}),
                 ("humidifier_enable", "ON", "humidifier", {"modeType": 4, "mLevel": 1, "mOnOff": 1}),
                 ("humidifier_enable", "OFF", "humidifier", {"modeType": 4, "mLevel": 1}),
                 ("dehumidifier_enable", "OFF", "dehumidifier", {"modeType": 4}),
                 ("dehumidifier_enable", "ON", "dehumidifier", {"modeType": 4, "mOnOff": 1})]
        for index, (name, value, block, obj) in enumerate(sequence, 1):
            with self.subTest(name=name, value=value):
                rig.command("switch", name, value)
                result = rig.wait_results(index)[-1]
                self.assertEqual((result["command"], result["value"], result["ok"], result["after"],
                                  result["code"], result["write_sent"]),
                                 ("switch/" + name, value, True, value, 200, True))
                (request,) = [a for a in rig.write_requests()][index - 1:index]
                self.assertEqual(request, {"method": "setConfigField", "params": {
                    "pid": DEVICE_ID, "keyPath": ["device", block], block: obj}})
                self.assertEqual(rig.partner.config_keys()["device"][block], obj)
                wait_for(lambda: rig.config()[name] == value, 5, "config topic")
        self.assertEqual(rig.partner.config_keys()["device"]["dehumidifier"], start["dehumidifier"])
        self.assertEqual(rig.partner.config_keys()["device"]["fan"], start["fan"])
        # All other devices, outlets and targets are untouched.
        rest = rig.partner.config_keys()
        rest["device"]["humidifier"] = start["humidifier"]
        self.assertEqual(rest, stage3())
        for request in rig.write_requests():
            self.assertNotIn("level", request["params"][request["params"]["keyPath"][-1]])

    def test_humidifier_with_modeType_and_further_fields(self):
        config = stage3(lambda c: c["device"]["humidifier"].update(modeType=8, extra=7, timePeriod=phases()))
        rig = self.rig(peer_config=config, switchable_devices="humidifier")
        rig.command("switch", "humidifier_enable", "ON")
        self.assertTrue(rig.wait_results(1)[-1]["ok"])
        expected = dict(config["device"]["humidifier"], mOnOff=1)
        self.assertEqual(rig.write_requests()[0]["params"]["humidifier"], expected)
        self.assertEqual(rig.partner.config_keys()["device"]["humidifier"], expected)

    def test_short_name_is_an_alias_and_same_state_sends_nothing(self):
        rig = self.rig(peer_config=stage3(), switchable_devices=self.ALL)
        rig.command("switch", "dehumidifier", "off")
        result = rig.wait_results(1)[-1]
        self.assertEqual((result["ok"], result["command"], result["after"]), (True, "switch/dehumidifier", "OFF"))
        rig.command("switch", "fan_enable", "ON")
        rig.command("switch", "dehumidifier_enable", "OFF")
        for result in rig.wait_results(3)[1:]:
            self.assertEqual((result["ok"], result["write_sent"]), (True, False))
        self.assertEqual(len(rig.write_requests()), 1)
        rig.command("switch", "fan_enable", "AN")
        self.assertIn("Only ON and OFF are allowed", rig.wait_results(4)[-1]["reason"])

    def test_not_enabled_and_no_exhaust_switch(self):
        rig = self.rig(peer_config=stage3(), switchable_devices="fan")
        rig.wait_entities(ENTITY_COUNT + 1)
        rig.command("switch", "dehumidifier_enable", "OFF")
        rig.command("switch", "humidifier", "ON")
        for result in rig.wait_results(2):
            self.assertFalse(result["ok"])
            self.assertIn("is not enabled for switching commands", result["reason"])
        # The exhaust is never switchable: the command is unknown and only logged.
        rig.command("switch", "exhaust_enable", "OFF")
        rig.command("switch", "exhaust", "OFF")
        self.assertTrue(rig.barrier()["ok"])
        self.assertEqual(len(rig.results()), 3)
        self.assertEqual(rig.logs.count("Unknown switch switch/exhaust"), 2)
        self.assertEqual(rig.write_requests(), [])
        self.assertEqual(rig.partner.config_keys(), stage3())
        self.assertIsNone(rig.discovery("switch", "exhaust_enable"))
        self.assertNotIn("exhaust_enable", rig.config())

    def test_without_enable_there_is_nothing(self):
        rig = self.rig(peer_config=stage3())
        rig.wait_entities(ENTITY_COUNT)
        config_keys = rig.config()
        self.assertFalse([k for k in config_keys if k.endswith("_enable") or k.endswith("level_select")])
        rig.command("switch", "fan_enable", "OFF")
        rig.command("select", "dehumidifier_level_select", "High")
        for result in rig.wait_results(2):
            self.assertFalse(result["ok"])
            self.assertIn("is not enabled for switching commands", result["reason"])
        self.assertEqual(rig.write_requests(), [])

    def test_code_not_200_for_a_device(self):
        rig = self.rig(peer_config=stage3(), switchable_devices="fan")
        rig.partner.control(code=500)
        rig.command("switch", "fan_enable", "OFF")
        (result,) = rig.wait_results(1)
        self.assertEqual((result["ok"], result["code"], result["after"]), (False, 500, "ON"))
        rig.barrier()
        self.assertEqual(len(rig.write_requests()), 1)

    def test_dehumidifier_level_high_and_low(self):
        rig = self.rig(peer_config=stage3(), switchable_devices="dehumidifier")
        rig.command("select", "dehumidifier_level_select", "High")
        result = rig.wait_results(1)[-1]
        self.assertEqual({k: result[k] for k in ("command", "value", "ok", "before", "after", "code", "write_sent")},
                         {"command": "select/dehumidifier_level_select", "value": "High", "ok": True, "before": "Low",
                          "after": "High", "code": 200, "write_sent": True})
        self.assertEqual(rig.write_requests()[0]["params"], {
            "pid": DEVICE_ID, "keyPath": ["device", "dehumidifier"], "dehumidifier": {"modeType": 4, "mOnOff": 1, "mLevel": 1}})
        wait_for(lambda: rig.config()["dehumidifier_level_select"] == "High", 5, "config topic")
        rig.command("select", "dehumidifier_level_select", "High")
        rig.command("select", "dehumidifier_level_select", "Low")
        results = rig.wait_results(3)
        self.assertEqual((results[1]["ok"], results[1]["write_sent"]), (True, False))
        self.assertEqual((results[2]["ok"], results[2]["before"], results[2]["after"]), (True, "High", "Low"))
        self.assertEqual(rig.write_requests()[1]["params"]["dehumidifier"], {"modeType": 4, "mOnOff": 1})
        self.assertEqual(rig.partner.config_keys()["device"]["dehumidifier"], stage3()["device"]["dehumidifier"])
        rig.command("select", "dehumidifier_level_select", "Mittel")
        rig.command("select", "dehumidifier_level_select", "hoch")
        for result in rig.wait_results(5)[3:]:
            self.assertFalse(result["ok"])
            self.assertIn("Unknown option", result["reason"])
        self.assertEqual(len(rig.write_requests()), 2)

    def test_dehumidifier_level_is_never_added_or_changed(self):
        # Without level in the object: none is ever added. With level: it stays unchanged, also the value 0.
        for present in (None, 0, 3):
            with self.subTest(level=present):
                def modify(config, present=present):
                    if present is not None:
                        config["device"]["dehumidifier"]["level"] = present

                config = stage3(modify)
                rig = self.rig(peer_config=config, switchable_devices="dehumidifier")
                commands = [("switch", "dehumidifier_enable", "OFF"), ("select", "dehumidifier_level_select", "High"),
                           ("switch", "dehumidifier_enable", "ON"), ("select", "dehumidifier_level_select", "Low"),
                           ("switch", "dehumidifier_enable", "OFF"), ("switch", "dehumidifier_enable", "ON")]
                for index, (kind, name, value) in enumerate(commands, 1):
                    rig.command(kind, name, value)
                    self.assertTrue(rig.wait_results(index)[-1]["ok"], rig.results())
                writes_made = rig.write_requests()
                self.assertEqual(len(writes_made), 6)
                for request in writes_made:
                    params = request["params"]
                    self.assertEqual(params["keyPath"], ["device", "dehumidifier"])
                    obj = params["dehumidifier"]
                    if present is None:
                        self.assertNotIn("level", obj)
                    else:
                        self.assertEqual(obj["level"], present)
                self.assertEqual(rig.partner.config_keys()["device"]["dehumidifier"], config["device"]["dehumidifier"])
                rig.stop_rig()

    def test_unexpected_mLevel_is_not_written(self):
        config = stage3(lambda c: c["device"]["dehumidifier"].update(mLevel=2))
        rig = self.rig(peer_config=config, switchable_devices="dehumidifier")
        rig.wait_entities(ENTITY_COUNT + 2)
        self.assertIn('"dehumidifier_level_select":null', rig.broker.last(PREFIX + "/config"))
        rig.command("select", "dehumidifier_level_select", "High")
        result = rig.wait_results(1)[-1]
        self.assertFalse(result["ok"])
        self.assertIn("unexpected value 2", result["reason"])
        # The enable switch is not affected, mLevel is kept.
        rig.command("switch", "dehumidifier_enable", "OFF")
        self.assertTrue(rig.wait_results(2)[-1]["ok"])
        self.assertEqual(rig.partner.config_keys()["device"]["dehumidifier"], {"modeType": 4, "mLevel": 2})

    def test_device_missing_in_config(self):
        config = stage3(lambda c: c["device"].pop("dehumidifier"))
        rig = self.rig(peer_config=config, switchable_devices="dehumidifier")
        rig.wait_entities(ENTITY_COUNT)
        self.assertIsNone(rig.discovery("select", "dehumidifier_level_select"))
        self.assertIsNone(rig.discovery("switch", "dehumidifier_enable"))
        rig.command("select", "dehumidifier_level_select", "High")
        rig.command("switch", "dehumidifier_enable", "OFF")
        for result in rig.wait_results(2):
            self.assertFalse(result["ok"])
            self.assertIn("missing", result["reason"])
        self.assertEqual(rig.write_requests(), [])


class AlarmTest(BridgeTestCase):
    def test_water_tank_full_and_raw_codes(self):
        rig = self.rig()
        rig.wait_entities()
        state = rig.state()
        self.assertEqual((state["dehumidifier_alarm"], state["dehumidifier_water_tank_full"],
                          state["exhaust_alarm"], state["fan_alarm"]), (0, "OFF", 0, 0))
        self.assertNotIn("humidifier_alarm", state)
        full = rig.discovery("binary_sensor", "dehumidifier_water_tank_full")
        self.assertEqual((full["name"], full["device_class"], full["state_topic"], full["payload_on"], full["payload_off"],
                          full["value_template"], full["unique_id"]),
                         ("Dehumidifier water tank full", "problem", PREFIX + "/state", "ON", "OFF",
                          "{{ value_json.dehumidifier_water_tank_full }}",
                          "icontrol_EXAMPLE_dehumidifier_water_tank_full"))
        for name, display_name in (("dehumidifier", "Dehumidifier"), ("exhaust", "Exhaust"), ("fan", "Fan")):
            raw = rig.discovery("sensor", name + "_alarm")
            self.assertEqual((raw["name"], raw["entity_category"], raw["state_topic"], raw["value_template"]),
                             (display_name + " alarm", "diagnostic", PREFIX + "/state", "{{ value_json.%s_alarm }}" % name))
            for missing in ("device_class", "state_class", "unit_of_measurement"):
                self.assertNotIn(missing, raw)
        self.assertIsNone(rig.discovery("sensor", "humidifier_alarm"))

        rig.partner.control(alarms={"dehumidifier": 5})
        wait_for(lambda: rig.state().get("dehumidifier_alarm") == 5, 10, "alarm 5")
        self.assertEqual(rig.state()["dehumidifier_water_tank_full"], "ON")
        rig.partner.control(alarms={"dehumidifier": 3, "blower": 2, "fan": 9})
        wait_for(lambda: rig.state().get("dehumidifier_alarm") == 3, 10, "alarm 3")
        state = rig.state()
        self.assertEqual((state["dehumidifier_water_tank_full"], state["exhaust_alarm"], state["fan_alarm"]),
                         ("OFF", 2, 9))
        # If the field is missing again, the block is alarm-free.
        rig.partner.control(alarms={})
        wait_for(lambda: rig.state().get("dehumidifier_alarm") == 0 and rig.state()["exhaust_alarm"] == 0, 10, "alarmfrei")
        self.assertEqual(rig.state()["dehumidifier_water_tank_full"], "OFF")
        # An invalid raw code is omitted instead of invented. The other fields keep going.
        for bad in ("5", 256, -1, True):
            rig.partner.control(alarms={"dehumidifier": bad})
            wait_for(lambda: "dehumidifier_alarm" not in rig.state(), 10, f"alarm {bad!r} discarded")
            self.assertNotIn("dehumidifier_water_tank_full", rig.state())
            self.assertEqual(rig.state()["temperature"], 23.3)

    def test_humidifier_alarm_appears_with_the_block(self):
        rig = self.rig()
        rig.wait_entities()
        self.assertIsNone(rig.discovery("sensor", "humidifier_alarm"))
        rig.partner.control(humidifier=True, alarms={"humidifier": 4})
        wait_for(lambda: rig.discovery("sensor", "humidifier_alarm"), 10, "humidifier alarm")
        wait_for(lambda: rig.state().get("humidifier_alarm") == 4, 10, "Alarmcode")
        self.assertEqual(rig.discovery("sensor", "humidifier_alarm")["name"], "Humidifier alarm")
        rig.wait_entities(ENTITY_COUNT + 2)

    def test_last_alarm(self):
        rig = self.rig()
        rig.wait_entities()
        state = rig.state()
        self.assertEqual((state["last_alarm"], state["last_alarm_attributes"]),
                         ("2026-12-20T11:19:27+00:00", {"id": 17, "devType": 26}))
        sensor = rig.discovery("sensor", "last_alarm")
        self.assertEqual((sensor["name"], sensor["device_class"], sensor["entity_category"], sensor["state_topic"],
                          sensor["value_template"], sensor["json_attributes_topic"], sensor["json_attributes_template"]),
                         ("Last alarm", "timestamp", "diagnostic", PREFIX + "/state",
                          "{{ value_json.last_alarm }}", PREFIX + "/state",
                          "{{ value_json.last_alarm_attributes | tojson }}"))
        for missing in ("state_class", "unit_of_measurement"):
            self.assertNotIn(missing, sensor)
        rig.partner.control(alarm_last={"id": 3, "epoch": 1797800000, "devType": 5})
        wait_for(lambda: rig.state().get("last_alarm_attributes") == {"id": 3, "devType": 5}, 10, "new alarm")
        self.assertEqual(rig.state()["last_alarm"], "2026-12-20T20:53:20+00:00")

    def test_without_alarm_last_there_is_no_entity(self):
        rig = self.rig(autostart=False)
        rig.partner.control(alarm_last=None)
        rig.start_rig()
        rig.wait_entities(ENTITY_COUNT - 1)
        self.assertIsNone(rig.discovery("sensor", "last_alarm"))
        self.assertNotIn("last_alarm", rig.state())
        self.assertNotIn("last_alarm_attributes", rig.state())


class ConnectionIndicatorTest(BridgeTestCase):
    def test_binary_sensors_and_system_topic(self):
        rig = self.rig()
        rig.wait_entities()
        for obj, name, field in (("ethernet_connected", "Ethernet connected", "eth_connected"),
                                   ("wifi_connected", "WiFi connected", "wifi_connected"),
                                   ("cloud_connected", "Cloud connected", "mqtt_connected")):
            with self.subTest(obj=obj):
                sensor = rig.discovery("binary_sensor", obj)
                self.assertEqual((sensor["name"], sensor["device_class"], sensor["entity_category"], sensor["state_topic"],
                                  sensor["payload_on"], sensor["payload_off"], sensor["unique_id"]),
                                 (name, "connectivity", "diagnostic", PREFIX + "/system", "ON", "OFF",
                                  "icontrol_EXAMPLE_" + obj))
                self.assertEqual(sensor["value_template"], "{{ 'ON' if value_json.%s else 'OFF' }}" % field)
        system = rig.broker.last_json(PREFIX + "/system")
        self.assertEqual((system["eth_connected"], system["wifi_connected"], system["mqtt_connected"]),
                         (True, False, False))
        rig.partner.control(network={"wifi": 1, "mqtt": 1, "eth": 0})
        wait_for(lambda: rig.broker.last_json(PREFIX + "/system")["mqtt_connected"] is True, 10, "Systemthema")
        system = rig.broker.last_json(PREFIX + "/system")
        self.assertEqual((system["eth_connected"], system["wifi_connected"]), (False, True))


class OutletNamesAndHidingTest(BridgeTestCase):
    def test_names_in_discovery_stay_topics_and_fields_unchanged(self):
        names = "O1:Dehumidifier, O2:Humidifier, O3:Lamp, O4:Fan"
        rig = self.rig(peer_config=stage3(), schedule="O3", names=names)
        rig.wait_entities(ENTITY_COUNT + 2)
        switch_payload = rig.discovery("switch", "outlet_o4")
        self.assertEqual((switch_payload["name"], switch_payload["unique_id"], switch_payload["command_topic"], switch_payload["value_template"]),
                         ("Fan (O4)", "icontrol_EXAMPLE_outlet_o4", PREFIX + "/set/switch/outlet_o4",
                          "{{ value_json.outlet_o4 }}"))
        self.assertEqual(rig.discovery("binary_sensor", "outlet_o1")["name"], "Dehumidifier (O1)")
        self.assertEqual(rig.discovery("sensor", "outlet_o3_mode")["name"], "Lamp (O3) mode")
        text = rig.discovery("text", "outlet_o3_timer_start")
        self.assertEqual((text["name"], text["unique_id"], text["command_topic"]),
                         ("Lamp (O3) timer start", "icontrol_EXAMPLE_outlet_o3_timer_start",
                          PREFIX + "/set/text/outlet_o3_timer_start"))
        self.assertIn("homeassistant/binary_sensor/icontrol_EXAMPLE/outlet_o1/config", rig.broker.retained)
        self.assertIn("outlet_o1", rig.state())
        self.assertIn("outlet_o3_mode", rig.config())
        # The command topics are still named after the outlet.
        rig.command("switch", "outlet_o4", "OFF")
        self.assertTrue(rig.wait_results(1)[-1]["ok"])

    def test_hidden_devices_in_operation(self):
        rig = self.rig(autostart=False, hidden="fan, light2")
        # Earlier entries that the broker still retains are cleared.
        topic = "homeassistant/{}/icontrol_EXAMPLE/{}/config"
        gone = [("sensor", "fan_level"), ("sensor", "fan_alarm"), ("number", "fan_manual_level"),
               ("sensor", "light2_level")]
        for component, obj in gone:
            rig.broker.retained[topic.format(component, obj)] = "{}"
        rig.start_rig()
        rig.wait_entities(ENTITY_COUNT - 4)
        for component, obj in gone:
            self.assertNotIn(topic.format(component, obj), rig.broker.retained)
            self.assertIn("", [n["payload"] for n in rig.broker.topics(topic.format(component, obj))])
        # The fields in the topics stay, including the raw code and the manual level.
        state = rig.state()
        self.assertEqual((state["fan_level"], state["fan_alarm"], state["light2_level"]), (1, 0, 0))
        self.assertEqual(rig.config()["fan_manual_level"], 1)
        # Commands to hidden devices remain possible: hiding only affects the entities.
        rig.command("number", "fan_manual_level", "2")
        self.assertTrue(rig.wait_results(1)[-1]["ok"])


class PreviewTest(Temp):
    def preview(self, **ini_args):
        output = subprocess.run([sys.executable, "-I", "-S", "-B", str(APP / "ble_bridge.py"), "--config",
                                  self.file(**ini_args), "--dry-run"], capture_output=True, text=True, timeout=20)
        return output

    def test_preview_with_the_new_options(self):
        output = self.preview(schedule="O3", switchable_devices="fan, dehumidifier", names="O3:Lamp", hidden="light2")
        self.assertEqual(output.returncode, 0, output.stderr)
        preview = json.loads(output.stdout)
        objs = {(e["component"], e["object_id"]): e["name"] for e in preview["entities"]}
        self.assertEqual(objs[("text", "outlet_o3_timer_start")], "Lamp (O3) timer start")
        self.assertEqual(objs[("text", "outlet_o3_timer_end")], "Lamp (O3) timer end")
        self.assertEqual(objs[("switch", "fan_enable")], "Fan enable")
        self.assertEqual(objs[("switch", "dehumidifier_enable")], "Dehumidifier enable")
        self.assertEqual(objs[("select", "dehumidifier_level_select")], "Dehumidifier level select")
        self.assertNotIn(("switch", "humidifier_enable"), objs)
        self.assertNotIn(("switch", "exhaust_enable"), objs)
        # Two texts, two switches and one select are added, the level of light 2 is dropped.
        self.assertEqual(len(objs), ENTITY_COUNT - tb.DEFERRED + 5 - 1)
        self.assertEqual(preview["config"]["devices"], {
            "switchable_outlets": ["O4"], "light_switchable": True, "config_interval_s": 300, "schedule_outlets": ["O3"],
            "switchable_devices": ["fan", "dehumidifier"], "hidden": ["light2"], "outlet_names": {"O3": "Lamp"}})
        self.assertEqual(preview["texts"]["outlet_o3_timer_start"], {"pattern": "([01][0-9]|2[0-3]):[0-5][0-9]"})
        self.assertNotIn("outlet_o4_timer_start", preview["texts"])
        self.assertEqual(preview["selects"]["dehumidifier_level_select"], ["Low", "High"])
        for obj in ("outlet_o3_timer_start", "fan_enable", "dehumidifier_enable", "dehumidifier_level_select"):
            self.assertIn(obj, preview["after_config"])
        self.assertNotIn("humidifier_enable", preview["after_config"])
        # Whatever only appears after the first live state or system status is listed under entities_deferred.
        for obj in ("dehumidifier_water_tank_full", "dehumidifier_alarm", "exhaust_alarm", "fan_alarm",
                       "humidifier_alarm", "last_alarm", "ethernet_connected", "wifi_connected", "cloud_connected"):
            self.assertIn(obj, preview["entities_deferred"])
        self.assertNotIn("light2_level", preview["entities_deferred"])
        self.assertNotIn("light2_level", [obj for _, obj in objs])

    def test_preview_without_new_options_is_as_before(self):
        preview = json.loads(self.preview().stdout)
        objs = {(e["component"], e["object_id"]) for e in preview["entities"]}
        self.assertEqual(len(objs), ENTITY_COUNT - tb.DEFERRED)
        self.assertEqual(preview["selects"], {"exhaust_strategy": tb.STRATEGIES, "outlet_o4_mode_select": ["Manual", "Timer"]})
        self.assertEqual(set(preview["texts"]), {"day_start", "day_end"})
        self.assertNotIn("_enable", " ".join(preview["after_config"]))
        self.assertEqual(preview["config"]["devices"]["outlet_names"], {})

    def test_config_errors_exit_with_2(self):
        for ini in (dict(schedule="O7"), dict(switchable_devices="exhaust"), dict(hidden="x"), dict(names="O1:a_b"),
                    dict(switchable_devices="fan", hidden="fan")):
            with self.subTest(ini=ini):
                output = self.preview(**ini)
                self.assertEqual((output.returncode, output.stdout), (2, ""))
                self.assertIn("[devices]", output.stderr)


if __name__ == "__main__":
    unittest.main()
