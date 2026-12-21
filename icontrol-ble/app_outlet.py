"""Switch and program iHub-4AC outlets through the German or English vendor app."""
import argparse
import json
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import app_gateway as app


OUTLET = re.compile(r"([1-4]) - (Steckdose|Socket)")
MANUAL = {"Manueller Modus", "Manual Mode"}
MODES = {"manual-on": (0, ("Manueller Modus", "Manual Mode")),
         "timer": (1, ("Zeitgesteuerter Modus", "Timer Mode")),
         "cycle": (2, ("Zyklusmodus", "Cycle Mode"))}
HUMIDITY_ROLES = {"humidify": (1, ("Befeuchten", "Humidify")),
                  "dehumidify": (2, ("Entfeuchten", "Dehumidify"))}
EQUIPMENT = ("Temp erhöhen", "Raise temp", "Temp senken", "Lower temp",
             "Befeuchten", "Humidify", "Entfeuchten", "Dehumidify",
             "CO₂ nachfüllen", "Refill CO₂", "CO₂ verringern", "Reduce CO₂")


def four_outlets(entries):
    app.bounds_for(entries, "iHub-4AC")
    outlets = {}
    for label, bounds in entries:
        lines = label.splitlines()
        match = OUTLET.fullmatch(lines[0]) if lines else None
        if not match:
            continue
        port = int(match[1])
        if len(lines) != 3 or port in outlets:
            raise ValueError("Incomplete or duplicate outlet card")
        outlets[port] = (lines[0], lines[1], lines[2], bounds)
    if len(outlets) != 4:
        raise ValueError("Cards are missing in the iHub-4AC overview")
    return outlets


def left_of_card(device, bounds):
    x, y, right, bottom = app.rectangle(bounds)
    app.adb(device, "shell", "input", "tap", str(x + (right - x) // 4), str((y + bottom) // 2))


def hub(device, name):
    # Accessory pages that are already open may belong to a different controller.
    for _ in range(2):
        labels = {label for label, _ in app.view(device)}
        if "iHub-4AC" not in labels and not any(OUTLET.fullmatch(label) for label in labels):
            break
        app.adb(device, "shell", "input", "keyevent", "KEYCODE_BACK")
    entries = app.open_dashboard(device, name)
    for attempt in range(4):
        app.bounds_for(entries, name)
        nav = app.bounds_for(entries, "Dashboard")
        cards = [bounds for label, bounds in entries if label.startswith("iHub-4AC\nOnline\n")]
        if len(cards) == 1:
            left_of_card(device, cards[0])
            return four_outlets(app.view(device))
        if cards or attempt == 3:
            raise ValueError("Online card of the target iHub is missing or ambiguous")
        x, bottom, right, _ = app.rectangle(nav)
        x_pos = str((x + right) // 2)
        app.adb(device, "shell", "input", "swipe", x_pos, str(bottom * 9 // 10),
                x_pos, str(bottom // 3), "380")
        entries = app.view(device)


def manual_state(card):
    _, mode, state, _ = card
    if mode not in MANUAL or state not in {"Ein", "ON", "OFF"}:
        raise ValueError("The outlet shows no unambiguous manual setting")
    return state != "OFF"


def require_ble(device, address):
    if not app.ble_open(device, address):
        raise ConnectionError("The vendor app has no open BLE channel to the selected controller")


def read_outlet(device, name, address, port, pi, serial):
    report = app.fetch_config_locked(device, name, address, pi, serial)
    outlet = report["config"].get("device", {}).get("ps4", {}).get(f"O{port}")
    if not isinstance(outlet, dict):
        raise ValueError(f"The received config contains no outlet O{port}")
    return report, outlet


def switch(device, name, address, port, wanted):
    with app.ui_session():
        outlets = hub(device, name)
        card = outlets[port]
        before = manual_state(card)
        require_ble(device, address)
        if before != wanted:
            left_of_card(device, card[3])
            panel = app.view(device)
            app.bounds_for(panel, card[0])
            control = app.bounds_for(panel, "Schalter", "Switch")
            require_ble(device, address)
            app.tap(device, control, right=True)
            time.sleep(.7)
            app.bounds_for(app.view(device), card[0])
            app.adb(device, "shell", "input", "keyevent", "KEYCODE_BACK")
            for _ in range(3):
                after = four_outlets(app.view(device))[port]
                if manual_state(after) == wanted:
                    break
                time.sleep(.4)
            else:
                raise ValueError("Setting not confirmed after the switching pulse. Read the relay separately.")
            require_ble(device, address)
        return {"time_utc": app.utc(), "output": f"O{port}", "write_sent": before != wanted, "app_on": wanted}


def clock_labels(seconds):
    if type(seconds) is not int or not 0 <= seconds < 86400 or seconds % 60:
        raise ValueError("The stored time cannot be verified in the app menu")
    hour, minute = divmod(seconds // 60, 60)
    suffix = "AM" if hour < 12 else "PM"
    return f"{hour:02d}:{minute:02d}", f"{hour % 12 or 12:02d}:{minute:02d} {suffix}"


def duration_label(seconds):
    if type(seconds) is not int or not 0 < seconds < 86400:
        raise ValueError("The stored cycle lacks valid run and pause times")
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}h {minutes:02d}min {seconds:02d}s"


def check_program(panel, mode, outlet):
    app.bounds_for(panel, "Wiederholen\nJeden Tag", "Repeat\nEvery Day")
    labels = [label for label, _ in panel]
    if mode == "timer":
        periods = [p for p in outlet.get("timePeriod", []) if p.get("enabled") == 1]
        ranges = [re.split(r"\s*[-–]\s*", label) for label in labels
                  if re.fullmatch(r"\d{2}:\d{2}(?: [AP]M)?\s*[-–]\s*\d{2}:\d{2}(?: [AP]M)?", label)]
        if (not periods or len(ranges) != len(periods)
                or any(p.get("weekmask") != 127 or start not in clock_labels(p.get("startTime", 0))
                       or end not in clock_labels(p.get("endTime", 0)) for p, (start, end) in zip(periods, ranges))):
            raise ValueError("The app does not show the stored daily timer phases")
        return
    cycle = outlet.get("cycleTime", {})
    if cycle.get("weekmask") != 127 or cycle.get("times", 0) <= 0:
        raise ValueError("No stored daily cycle with a repeat count")
    fields = (("Startzeit", "Start Time", clock_labels(cycle.get("startTime", 0))),
              ("Laufzeit", "Running Duration", (duration_label(cycle.get("openDur")),)),
              ("Pausendauer", "Pause Duration", (duration_label(cycle.get("closeDur")),)),
              ("Schleifenanzahl", "Loop Count", (str(cycle["times"]),)))
    for german, english, expected in fields:  # vendor UI labels
        app.bounds_for(panel, german, english)
        value_index = labels.index(german if german in labels else english) + 1
        if value_index == len(labels) or labels[value_index] not in expected:
            raise ValueError(f"The app shows a different value for {german} than the controller")


def program_mode(device, name, address, port, mode, outlet):
    card = hub(device, name)[port]
    require_ble(device, address)
    left_of_card(device, card[3])
    panel = app.view(device)
    app.bounds_for(panel, card[0])
    app.tap(device, app.bounds_for(panel, *MODES[mode][1]))
    panel = app.view(device)
    app.bounds_for(panel, card[0])
    manual = mode == "manual-on"
    if manual:
        if outlet.get("mOnOff", 0) != 0:
            raise ValueError("Manual target setting in the app switch is not unambiguous")
        control = app.bounds_for(panel, "Schalter", "Switch")
    else:
        check_program(panel, mode, outlet)
        control = app.bounds_for(panel, "Einschalten", "Turn on")
    require_ble(device, address)
    app.tap(device, control, right=manual)
    app.bounds_for(app.view(device), card[0])
    app.adb(device, "shell", "input", "keyevent", "KEYCODE_BACK")
    four_outlets(app.view(device))
    app.adb(device, "shell", "input", "keyevent", "KEYCODE_BACK")


def set_mode(device, name, address, port, mode, pi, serial):
    expected, _ = MODES[mode]

    def matches(outlet):
        return outlet.get("modeType", 0) == expected and (expected != 0 or outlet.get("mOnOff") == 1)

    with app.ui_session():
        args = (device, name, address, port, pi, serial)
        report, before = read_outlet(*args)
        changed = not matches(before)
        if changed:
            try:
                program_mode(device, name, address, port, mode, before)
                after_report, after = read_outlet(*args)
            except (OSError, ValueError, ET.ParseError, subprocess.TimeoutExpired) as exc:
                raise ValueError(f"Mode not confirmed. {exc} Open the dashboard before calling again.") from exc
            if not matches(after) or after_report["device_time_unix"] <= report["device_time_unix"]:
                raise ValueError("The new radio connection does not yet confirm the requested mode")
            if any(after.get(field) != before.get(field) for field in ("timePeriod", "cycleTime")):
                raise ValueError("After the mode change, the stored schedules differ from the previous state")
            report = after_report
        return {"received_utc": report["received_utc"], "device_time_unix": report["device_time_unix"],
                "output": f"O{port}", "mode": mode, "modeType": expected, "write_sent": changed}


def program_humidity(device, name, address, port, labels):
    card = hub(device, name)[port]
    require_ble(device, address)
    left_of_card(device, card[3])
    panel = app.view(device)
    app.bounds_for(panel, card[0])
    if not any(label in ("Gerätetyp", "Equipment type") for label, _ in panel):
        app.tap(device, app.bounds_for(panel, "Umweltmodus", "Environmental Mode"))
        panel = app.view(device)
    app.bounds_for(panel, card[0])
    app.bounds_for(panel, "Gerätetyp", "Equipment type")
    app.bounds_for(panel, "Ganzer Tag", "Whole day")
    selected = app.bounds_for(panel, *EQUIPMENT)
    if not any(label in labels for label, _ in panel):
        app.tap(device, selected)
        picker = app.view(device)
        app.bounds_for(picker, "Befeuchten", "Humidify")
        app.bounds_for(picker, "Entfeuchten", "Dehumidify")
        app.tap(device, app.bounds_for(picker, *labels))
        panel = app.view(device)
    app.bounds_for(panel, card[0])
    app.bounds_for(panel, *labels)
    app.bounds_for(panel, "Ganzer Tag", "Whole day")
    require_ble(device, address)
    app.tap(device, app.bounds_for(panel, "Einschalten", "Turn on"))
    app.bounds_for(app.view(device), card[0])
    app.adb(device, "shell", "input", "keyevent", "KEYCODE_BACK")
    four_outlets(app.view(device))
    app.adb(device, "shell", "input", "keyevent", "KEYCODE_BACK")


def humidity_role(device, name, address, port, role, pi, serial):
    expected, labels = HUMIDITY_ROLES[role]
    with app.ui_session():
        args = (device, name, address, port, pi, serial)
        report, outlet = read_outlet(*args)
        changed = (outlet.get("modeType"), outlet.get("humiAdd")) != (4, expected)
        if changed:
            try:
                program_humidity(device, name, address, port, labels)
                report, outlet = read_outlet(*args)
            except (OSError, ValueError, ET.ParseError, subprocess.TimeoutExpired) as exc:
                raise ValueError(f"Humidity role not confirmed. {exc} A repeated call reads the device state first.") from exc
            if (outlet.get("modeType"), outlet.get("humiAdd")) != (4, expected):
                raise ValueError("The new radio connection does not yet confirm the requested humidity role")
        return {"received_utc": report["received_utc"], "device_time_unix": report["device_time_unix"],
                "output": f"O{port}", "humidity_role": role, "modeType": 4, "humiAdd": expected,
                "write_sent": changed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--bt-address", required=True)
    parser.add_argument("--outlet", type=int, choices=range(1, 5), required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--state", choices=("on", "off"))
    action.add_argument("--mode", choices=tuple(MODES), help="Activate manual on or a stored daily program")
    action.add_argument("--humidity-role", choices=tuple(HUMIDITY_ROLES), help="Program an all-day environment role")
    parser.add_argument("--config-from-pi", metavar="SSH-TARGET", help="For reading back the mode or humidity role")
    parser.add_argument("--device-id", help="Device ID for reading back the config")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if not app.MAC.fullmatch(args.bt_address) or not args.name.strip() or not args.adb.strip():
        parser.error("Give ADB target, device name and BLE address")
    if (args.humidity_role or args.mode) and not (args.config_from_pi and args.device_id):
        parser.error("For the mode or humidity role, give --config-from-pi and --device-id")
    if args.state and (args.config_from_pi or args.device_id):
        parser.error("--config-from-pi and --device-id belong to --mode or --humidity-role")
    if not args.execute:
        wanted = {key: getattr(args, key) for key in ("humidity_role", "mode", "state") if getattr(args, key)}
        print(json.dumps({"dry_run": True, "outlet": args.outlet, **wanted}))
        return 0
    try:
        if args.humidity_role:
            report = humidity_role(args.adb, args.name, args.bt_address, args.outlet, args.humidity_role,
                                   args.config_from_pi, args.device_id)
        elif args.mode:
            report = set_mode(args.adb, args.name, args.bt_address, args.outlet, args.mode,
                              args.config_from_pi, args.device_id)
        else:
            report = switch(args.adb, args.name, args.bt_address, args.outlet, args.state == "on")
        print(json.dumps(report, ensure_ascii=False))
    except (OSError, ValueError, ET.ParseError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"time_utc": app.utc(), "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
