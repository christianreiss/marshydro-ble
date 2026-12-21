"""Stage 4 of the bridge: choose the operating mode of an outlet (Manual or Timer) from Home Assistant.

Everything runs against the simulated broker and the simulated gatttool partner. That the firmware accepts and applies the whole outlet object
with and without modeType like this has not been acceptance-tested on the device yet."""
import copy
from types import SimpleNamespace
import time
import unittest

import ble_bridge
from ble_bridge import Bridge
from simulation import wait_for
from test_bridge import ENTITY_COUNT, BridgeTestCase, PREFIX
from test_bridge_stage3 import Temp, entity_keys, phases, stage3

COMMAND = "outlet_o3_mode_select"


def timer_config(mutation=None):
    """O3 in timer mode with mOnOff switched on, O4 manual with a stored, inactive schedule (like on the device)."""
    return stage3(mutation)


def manual_config(mutation=None):
    """O3 manual with a stored schedule: no modeType, mOnOff 1, schedule in timePeriod."""
    def manual(config):
        del config["device"]["ps4"]["O3"]["modeType"]
        if mutation:
            mutation(config)
    return stage3(manual)


class PureTest(unittest.TestCase):
    def test_choice_from_the_outlet_object(self):
        cases = [({}, "Manual"), ({"mOnOff": 1}, "Manual"), ({"modeType": 1}, "Timer"), ({"modeType": 2}, None),
                  ({"modeType": 3}, None), ({"modeType": 4}, None), ({"modeType": 0}, None), ({"modeType": True}, None),
                  ({"modeType": "1"}, None), ({"modeType": 1.0}, None), ({"modeType": None}, None)]
        for obj, expected in cases:
            with self.subTest(obj=obj):
                self.assertEqual(ble_bridge.outlet_choice(obj), expected)
        self.assertIsNone(ble_bridge.outlet_choice(None))

    def test_active_program(self):
        active = {"enabled": 1, "weekmask": 127}
        cases = [({"timePeriod": phases()}, True), ({"timePeriod": phases((3,))}, True), ({"timePeriod": phases(())}, False),
                  ({"timePeriod": phases((0, 1))}, True), ({"timePeriod": []}, False), ({}, False),
                  ({"timePeriod": {"enabled": 1}}, False), ({"timePeriod": [active, 5]}, True), ({"timePeriod": [5]}, False),
                  ({"timePeriod": [{"enabled": True}]}, False), ({"timePeriod": [{"enabled": "1"}]}, False),
                  ({"timePeriod": [{"enabled": 2}]}, False), ({"timePeriod": None}, False)]
        for obj, expected in cases:
            with self.subTest(obj=obj):
                self.assertIs(ble_bridge.has_active_program(obj), expected)

    def test_config_topic_only_for_switchable_outlets(self):
        ps4 = {"O1": {"mOnOff": 1}, "O2": {"modeType": 1}, "O3": {"modeType": 2}, "O4": {"modeType": 3}}
        cfg = SimpleNamespace(switchable_outlets=("O1", "O2", "O3"), light_switchable=False, schedule_outlets=(), switchable_devices=())
        config_keys = ble_bridge.build_config({"target": {}, "device": {"ps4": ps4}}, cfg)
        self.assertEqual([config_keys.get(f"outlet_o{n}_mode_select", "missing") for n in (1, 2, 3, 4)],
                         ["Manual", "Timer", None, "missing"])
        self.assertEqual([config_keys[f"outlet_o{n}_mode"] for n in (1, 2, 3, 4)],
                         ["Manual", "Timer", "Cycle", "Environment temperature"])

    def test_fresh_live_state(self):
        bridge = Bridge.__new__(Bridge)
        bridge.timings = ble_bridge.Timings(watchdog_s=3)
        bridge.link = object()
        bridge.last_devsta = time.monotonic()
        self.assertTrue(bridge.fresh_live_state())
        bridge.last_devsta = time.monotonic() - 10
        self.assertFalse(bridge.fresh_live_state())
        bridge.last_devsta = None
        self.assertFalse(bridge.fresh_live_state())
        bridge.last_devsta = time.monotonic()
        bridge.link = None
        self.assertFalse(bridge.fresh_live_state())


class EntitiesTest(Temp):
    def test_only_for_switchable_outlets_with_name_and_topics(self):
        cfg = ble_bridge.Config(self.file(switchable_outlets="O3, O4", names="O3:Lamp"))
        items = {e.obj: e.payload for e in ble_bridge.entities(cfg) if e.component == "select"}
        self.assertEqual(sorted(items), ["exhaust_strategy", "outlet_o3_mode_select", "outlet_o4_mode_select"])
        lamp = items[COMMAND]
        self.assertEqual((lamp["name"], lamp["unique_id"], lamp["state_topic"], lamp["command_topic"], lamp["options"],
                          lamp["value_template"]),
                         ("Lamp (O3) mode select", "icontrol_EXAMPLE_" + COMMAND, cfg.topic + "/config",
                          cfg.topic + "/set/select/" + COMMAND, ["Manual", "Timer"],
                          "{{ value_json.outlet_o3_mode_select | default('None', true) }}"))
        self.assertEqual(items["outlet_o4_mode_select"]["name"], "Outlet O4 mode select")
        # Without the enable there is no selection, and an earlier entry is cleared.
        without = ble_bridge.Config(self.file(switchable_outlets=""))
        self.assertFalse({o for k, o in entity_keys(without) if o.endswith("_mode_select")})
        for outlet in ble_bridge.OUTLETS:
            self.assertIn(("select", f"outlet_{outlet.lower()}_mode_select"), ble_bridge.removed_entities(without))
        self.assertNotIn(("select", "outlet_o3_mode_select"), ble_bridge.removed_entities(
            ble_bridge.Config(self.file(switchable_outlets="O3"))))

    def test_only_after_the_config_and_only_with_the_field(self):
        cfg = ble_bridge.Config(self.file(switchable_outlets="O3, O4"))
        self.assertNotIn(("select", COMMAND), entity_keys(cfg, config_keys=frozenset()))
        self.assertIn(("select", COMMAND), entity_keys(cfg, config_keys=frozenset({COMMAND})))
        self.assertIn(("select", COMMAND), ble_bridge.removed_entities(cfg, frozenset()))
        self.assertNotIn(("select", COMMAND), ble_bridge.removed_entities(cfg, frozenset({COMMAND})))
        # At startup, before the first configuration, nothing is dropped for that reason.
        self.assertNotIn(("select", COMMAND), ble_bridge.removed_entities(cfg, None))


class OutletModeTest(BridgeTestCase):
    def start(self, config, extra_entities=1, **ini):
        """With outlets O3 and O4 enabled, a select is added to the standard entities."""
        rig = self.rig(peer_config=config, **dict({"switchable_outlets": "O3,O4"}, **ini))
        rig.wait_entities(ENTITY_COUNT + extra_entities)
        wait_for(lambda: rig.bridge.ready, 10, "Bridge ready for commands")
        return rig

    def relay(self, rig, outlet, value):
        """Give the controller a relay position and wait until the bridge shows it in the state."""
        rig.partner.control(relay={outlet: value})
        target = "ON" if value else "OFF"
        wait_for(lambda: rig.state().get("outlet_" + outlet.lower()) == target, 10, f"relay {outlet} {target}")

    def request(self, rig, outlet="O3"):
        (request,) = rig.write_requests()
        self.assertEqual(request["params"]["keyPath"], ["device", "ps4", outlet])
        return request["params"][outlet]

    def test_discovery_and_state_in_operation(self):
        rig = self.start(timer_config(), names="O3:Lamp")
        select = rig.discovery("select", COMMAND)
        self.assertEqual((select["name"], select["command_topic"], select["options"]),
                         ("Lamp (O3) mode select", f"{PREFIX}/set/select/{COMMAND}", ["Manual", "Timer"]))
        config_keys = rig.config()
        self.assertEqual((config_keys[COMMAND], config_keys["outlet_o4_mode_select"]), ("Timer", "Manual"))
        # The diagnostic sensor still shows the plain text, the select only Manual and Timer.
        self.assertEqual((config_keys["outlet_o3_mode"], config_keys["outlet_o4_mode"]), ("Timer", "Manual"))
        # Outlets that are not enabled have no select and no key in the topic.
        self.assertIsNone(rig.discovery("select", "outlet_o1_mode_select"))
        self.assertNotIn("outlet_o1_mode_select", config_keys)
        without_names = self.rig(peer_config=timer_config(), switchable_outlets="O4")
        without_names.wait_entities()
        self.assertEqual(without_names.discovery("select", "outlet_o4_mode_select")["name"], "Outlet O4 mode select")
        self.assertIsNone(without_names.discovery("select", COMMAND))
        self.assertNotIn(COMMAND, without_names.config())

    def test_state_cycle_and_environment_is_unknown(self):
        for mode, text in ((2, "Cycle"), (3, "Environment temperature"), (4, "Environment humidity"), (9, "Unknown (9)")):
            with self.subTest(mode=mode):
                rig = self.start(timer_config(lambda c, mode=mode: c["device"]["ps4"]["O3"].update(modeType=mode)))
                config_keys = rig.config()
                self.assertIn(COMMAND, config_keys)
                self.assertIsNone(config_keys[COMMAND])
                self.assertEqual(config_keys["outlet_o3_mode"], text)
                self.assertIn(f'"{COMMAND}":null', rig.broker.last(PREFIX + "/config"))
                self.assertIsNotNone(rig.discovery("select", COMMAND))
                rig.stop_rig()

    def test_timer_after_manual_with_relay_on(self):
        rig = self.start(timer_config())
        original = timer_config()["device"]["ps4"]["O3"]
        self.relay(rig, "O3", 1)
        rig.command("select", COMMAND, "Manual")
        result = rig.wait_results(1)[-1]
        self.assertEqual({k: result[k] for k in ("command", "value", "ok", "before", "after", "code", "write_sent")},
                         {"command": f"select/{COMMAND}", "value": "Manual", "ok": True, "before": "Timer",
                          "after": "Manual", "code": 200, "write_sent": True})
        expected = {key: item for key, item in original.items() if key != "modeType"}
        self.assertEqual(self.request(rig), expected)
        self.assertNotIn("modeType", self.request(rig))
        self.assertEqual(self.request(rig)["mOnOff"], 1)
        self.assertEqual(self.request(rig)["timePeriod"], original["timePeriod"])
        self.assertEqual(rig.partner.config_keys()["device"]["ps4"]["O3"], expected)
        requests = rig.partner.events("request")[rig.basis:]
        self.assertEqual([a["request"]["method"] for a in requests], ["getConfigFile", "setConfigField", "getConfigFile"])
        wait_for(lambda: rig.config()[COMMAND] == "Manual", 5, "config topic")
        self.assertEqual(rig.config()["outlet_o3_mode"], "Manual")
        # Everything else in the configuration stayed untouched.
        rest = rig.partner.config_keys()
        rest["device"]["ps4"]["O3"] = original
        self.assertEqual(rest, timer_config())

    def test_timer_after_manual_with_relay_off(self):
        # The schedule says mOnOff 1, but the relay is currently off: the outlet stays off.
        rig = self.start(timer_config())
        original = timer_config()["device"]["ps4"]["O3"]
        self.relay(rig, "O3", 0)
        rig.command("select", COMMAND, "Manual")
        result = rig.wait_results(1)[-1]
        self.assertTrue(result["ok"], result)
        expected = {key: item for key, item in original.items() if key not in ("modeType", "mOnOff")}
        self.assertEqual(self.request(rig), expected)
        self.assertNotIn("mOnOff", self.request(rig))
        self.assertEqual(self.request(rig)["timePeriod"], original["timePeriod"])
        self.assertEqual(rig.partner.config_keys()["device"]["ps4"]["O3"], expected)
        wait_for(lambda: rig.config()[COMMAND] == "Manual", 5, "config topic")

    def test_timer_without_mOnOff_and_relay_on_becomes_manual_on(self):
        # Reverse case: no mOnOff in the schedule, but the relay is on. The outlet stays on.
        rig = self.start(timer_config(lambda c: c["device"]["ps4"]["O3"].pop("mOnOff")))
        self.relay(rig, "O3", 1)
        rig.command("select", COMMAND, "Manual")
        self.assertTrue(rig.wait_results(1)[-1]["ok"])
        new = self.request(rig)
        self.assertEqual((new["mOnOff"], "modeType" in new), (1, False))

    def test_manual_after_timer_stays_as_it_is(self):
        for m_on_off in (True, False):
            with self.subTest(m_on_off=m_on_off):
                def modify(config, m_on_off=m_on_off):
                    if not m_on_off:
                        del config["device"]["ps4"]["O3"]["mOnOff"]

                config = manual_config(modify)
                original = copy.deepcopy(config["device"]["ps4"]["O3"])
                rig = self.start(config)
                self.assertEqual(rig.config()[COMMAND], "Manual")
                rig.command("select", COMMAND, "Timer")
                result = rig.wait_results(1)[-1]
                self.assertEqual({k: result[k] for k in ("ok", "before", "after", "code", "write_sent")},
                                 {"ok": True, "before": "Manual", "after": "Timer", "code": 200, "write_sent": True})
                # Only modeType is added: mOnOff, timePeriod and all other fields stay as they are.
                expected = dict(original, modeType=1)
                self.assertEqual(self.request(rig), expected)
                self.assertEqual(rig.partner.config_keys()["device"]["ps4"]["O3"], expected)
                self.assertEqual(("mOnOff" in expected), m_on_off)
                wait_for(lambda: rig.config()[COMMAND] == "Timer", 5, "config topic")
                self.assertEqual(rig.config()["outlet_o3_mode"], "Timer")
                rig.stop_rig()

    def test_manual_after_timer_with_stored_program_of_another_phase(self):
        config = manual_config(lambda c: c["device"]["ps4"]["O3"].update(timePeriod=phases((3,)), tempAdd=1))
        original = copy.deepcopy(config["device"]["ps4"]["O3"])
        rig = self.start(config)
        rig.command("select", COMMAND, "Timer")
        self.assertTrue(rig.wait_results(1)[-1]["ok"])
        self.assertEqual(self.request(rig), dict(original, modeType=1))

    def test_timer_without_active_program_is_rejected(self):
        cases = {"no active phase": lambda c: c["device"]["ps4"]["O3"].update(timePeriod=phases(())),
                  "no timePeriod": lambda c: c["device"]["ps4"]["O3"].pop("timePeriod"),
                  "empty list": lambda c: c["device"]["ps4"]["O3"].update(timePeriod=[]),
                  "no list": lambda c: c["device"]["ps4"]["O3"].update(timePeriod={"enabled": 1})}
        for name, mutation in cases.items():
            with self.subTest(case=name):
                config = manual_config(mutation)
                rig = self.start(config)
                rig.command("select", COMMAND, "Timer")
                result = rig.wait_results(1)[-1]
                self.assertFalse(result["ok"])
                self.assertIn("No active schedule", result["reason"])
                self.assertNotIn("write_sent", result)
                rig.barrier()
                self.assertEqual(rig.write_requests(), [])
                self.assertEqual(rig.partner.config_keys(), config)
                self.assertEqual(rig.config()[COMMAND], "Manual")
                rig.stop_rig()

    def test_manual_without_fresh_live_state_is_rejected(self):
        rig = self.start(timer_config())
        self.relay(rig, "O3", 1)
        # The bridge considers the time of the last valid getDevSta too old.
        rig.bridge.fresh_live_state = lambda: False
        rig.command("select", COMMAND, "Manual")
        result = rig.wait_results(1)[-1]
        self.assertFalse(result["ok"])
        self.assertIn("No fresh live state", result["reason"])
        rig.barrier()
        self.assertEqual(rig.write_requests(), [])
        self.assertEqual(rig.partner.config_keys(), timer_config())

    def test_manual_without_relay_position_in_live_state_is_rejected(self):
        rig = self.start(timer_config())
        # The getDevSta has no on for O3: the position is unknown, even if the live state is otherwise fresh.
        rig.partner.control(relay={"O3": None})
        wait_for(lambda: "outlet_o3" not in rig.state(), 10, "state without outlet_o3")
        rig.command("select", COMMAND, "Manual")
        result = rig.wait_results(1)[-1]
        self.assertFalse(result["ok"])
        self.assertIn("No fresh live state", result["reason"])
        rig.barrier()
        self.assertEqual(rig.write_requests(), [])
        self.assertEqual(rig.partner.config_keys(), timer_config())

    def test_cycle_and_environment_after_manual_and_after_timer(self):
        for mode in (2, 3, 4, 9):
            with self.subTest(mode=mode, target="Manual"):
                config = timer_config(lambda c, mode=mode: c["device"]["ps4"]["O3"].update(modeType=mode))
                rig = self.start(config)
                self.relay(rig, "O3", 0)
                rig.command("select", COMMAND, "Manual")
                result = rig.wait_results(1)[-1]
                self.assertTrue(result["ok"], result)
                self.assertEqual(result["before"], ble_bridge.mode({"modeType": mode}, ble_bridge.OUTLET_MODE))
                self.assertEqual(result["after"], "Manual")
                expected = {key: item for key, item in config["device"]["ps4"]["O3"].items()
                            if key not in ("modeType", "mOnOff")}
                self.assertEqual(self.request(rig), expected)
                rig.stop_rig()
            with self.subTest(mode=mode, target="Timer"):
                config = timer_config(lambda c, mode=mode: c["device"]["ps4"]["O3"].update(modeType=mode))
                rig = self.start(config)
                rig.command("select", COMMAND, "Timer")
                result = rig.wait_results(1)[-1]
                self.assertTrue(result["ok"], result)
                self.assertEqual(result["after"], "Timer")
                self.assertEqual(self.request(rig), dict(config["device"]["ps4"]["O3"], modeType=1))
                rig.stop_rig()

    def test_cycle_after_timer_without_active_program_is_rejected(self):
        config = timer_config(lambda c: c["device"]["ps4"]["O3"].update(modeType=2, timePeriod=phases(())))
        rig = self.start(config)
        rig.command("select", COMMAND, "Timer")
        result = rig.wait_results(1)[-1]
        self.assertFalse(result["ok"])
        self.assertIn("No active schedule", result["reason"])
        rig.barrier()
        self.assertEqual(rig.write_requests(), [])

    def test_same_mode_sends_nothing(self):
        rig = self.start(timer_config())
        # O3 is in timer mode, O4 manual. Neither live state nor schedule is needed here.
        rig.partner.control(relay={"O3": None, "O4": None})
        rig.command("select", COMMAND, "Timer")
        rig.command("select", "outlet_o4_mode_select", "Manual")
        results = rig.wait_results(2)
        self.assertEqual([(e["command"], e["ok"], e["write_sent"], e["before"], e["after"]) for e in results],
                         [(f"select/{COMMAND}", True, False, "Timer", "Timer"),
                          ("select/outlet_o4_mode_select", True, False, "Manual", "Manual")])
        self.assertEqual(rig.write_requests(), [])
        self.assertEqual(rig.partner.config_keys(), timer_config())

    def test_not_enabled_outlet_and_unknown_options(self):
        rig = self.start(timer_config(), extra_entities=0, switchable_outlets="O4")
        rig.command("select", COMMAND, "Manual")
        rig.command("select", "outlet_o1_mode_select", "Timer")
        rig.command("select", "outlet_o2_mode_select", "Manual")
        results = rig.wait_results(3)
        for result in results:
            self.assertFalse(result["ok"])
            self.assertIn("is not enabled for switching commands", result["reason"])
        self.assertEqual([e["reason"][:9] for e in results], ["Outlet O3", "Outlet O1", "Outlet O2"])
        cases = ["Cycle", "Environment", "manual", "timer", "TIMER", "Off", "1", "None", ""]
        for value in cases:
            rig.command("select", "outlet_o4_mode_select", value)
        for value, result in zip(cases, rig.wait_results(3 + len(cases))[3:]):
            with self.subTest(value=value):
                self.assertFalse(result["ok"])
                self.assertEqual(result["value"], value)
                self.assertIn("Unknown option, allowed are Manual, Timer", result["reason"])
        # Unknown names are ignored without a result as before.
        count = len(rig.results())
        rig.command("select", "outlet_o5_mode_select", "Manual")
        rig.command("select", "outlet_o3_mode", "Manual")
        rig.command("select", "outlet_o3_mode_select/x", "Manual")
        self.assertTrue(rig.barrier()["ok"])
        self.assertEqual(len(rig.results()), count + 1)
        self.assertEqual(rig.write_requests(), [])
        self.assertEqual(rig.partner.config_keys(), timer_config())

    def test_code_not_200_and_differing_readback(self):
        rig = self.start(timer_config())
        self.relay(rig, "O3", 1)
        rig.partner.control(code=400)
        rig.command("select", COMMAND, "Manual")
        (result,) = rig.wait_results(1)
        self.assertEqual((result["ok"], result["code"], result["before"], result["after"]),
                         (False, 400, "Timer", "Timer"))
        rig.barrier()
        self.assertEqual(len(rig.write_requests()), 1)
        self.assertEqual(rig.partner.config_keys(), timer_config())
        # If the target field matches but another field of the object differs, the read-back is wrong.
        rig.partner.control(code=200)
        original = rig.bridge.fetch_config_file
        counter = {"n": 0}

        def tampered():
            config = original()
            counter["n"] += 1
            if counter["n"] == 2:
                config["device"]["ps4"]["O3"]["timePeriod"][2]["startTime"] = 1
            return config

        rig.bridge.fetch_config_file = tampered
        rig.command("select", COMMAND, "Manual")
        result = rig.wait_results(3)[-1]
        self.assertFalse(result["ok"])
        self.assertIn("differs", result["reason"])
        self.assertEqual(result["after"], "Manual")

    def test_afterwards_the_outlet_switch_works_in_manual_mode(self):
        rig = self.start(timer_config())
        # In timer mode the switch rejects and names the way.
        rig.command("switch", "outlet_o3", "OFF")
        result = rig.wait_results(1)[-1]
        self.assertFalse(result["ok"])
        self.assertIn("Not in manual mode", result["reason"])
        self.assertIn("set to Manual first", result["reason"])
        self.assertIn(COMMAND, result["reason"])
        self.assertEqual(rig.write_requests(), [])
        self.relay(rig, "O3", 1)
        rig.command("select", COMMAND, "Manual")
        self.assertTrue(rig.wait_results(2)[-1]["ok"])
        # The relay now follows the configuration (mOnOff) again, no longer the preset value.
        rig.partner.control(relay={})
        rig.command("switch", "outlet_o3", "OFF")
        result = rig.wait_results(3)[-1]
        self.assertEqual((result["ok"], result["write_sent"], result["before"], result["after"]),
                         (True, True, "ON", "OFF"))
        manual = {key: item for key, item in timer_config()["device"]["ps4"]["O3"].items()
                   if key not in ("modeType", "mOnOff")}
        self.assertEqual(rig.partner.config_keys()["device"]["ps4"]["O3"], manual)
        rig.command("switch", "outlet_o3", "ON")
        self.assertTrue(rig.wait_results(4)[-1]["ok"])
        self.assertEqual(rig.partner.config_keys()["device"]["ps4"]["O3"], dict(manual, mOnOff=1))
        # Back to timer: only modeType is added, the schedule applies again.
        rig.command("select", COMMAND, "Timer")
        self.assertTrue(rig.wait_results(5)[-1]["ok"])
        self.assertEqual(rig.partner.config_keys()["device"]["ps4"]["O3"], dict(manual, mOnOff=1, modeType=1))
        self.assertEqual(len(rig.write_requests()), 4)
        wait_for(lambda: rig.config()[COMMAND] == "Timer", 5, "config topic")

    def test_light_stays_unchanged(self):
        # The rejection for light 1 in the schedule still mentions the mode change, there is no select for it.
        config = timer_config(lambda c: c["device"]["light"].update(modeType=1))
        rig = self.start(config)
        rig.command("switch", "light1", "ON")
        result = rig.wait_results(1)[-1]
        self.assertFalse(result["ok"])
        self.assertIn("changing the mode is not part of the bridge", result["reason"])
        self.assertIsNone(rig.discovery("select", "light1_mode_select"))
        self.assertEqual(rig.write_requests(), [])


class PreviewTest(Temp):
    def test_selects_and_after_config_only_for_switchable_outlets(self):
        preview = ble_bridge.preview(ble_bridge.Config(self.file(switchable_outlets="O3, O4", names="O3:Lamp")))
        objs = {(e["component"], e["object_id"]): e["name"] for e in preview["entities"]}
        self.assertEqual(objs[("select", COMMAND)], "Lamp (O3) mode select")
        self.assertEqual(objs[("select", "outlet_o4_mode_select")], "Outlet O4 mode select")
        self.assertEqual(preview["selects"][COMMAND], ["Manual", "Timer"])
        self.assertEqual(preview["selects"]["outlet_o4_mode_select"], ["Manual", "Timer"])
        self.assertIn(COMMAND, preview["after_config"])
        without = ble_bridge.preview(ble_bridge.Config(self.file(switchable_outlets="")))
        self.assertFalse([k for k in without["selects"] if k.endswith("_mode_select")])
        self.assertFalse([o for o in without["after_config"] if o.endswith("_mode_select")])


if __name__ == "__main__":
    unittest.main()
