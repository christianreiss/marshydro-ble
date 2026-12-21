"""Read global climate targets in the connected Mars Hydro dashboard and set them one at a time."""
import argparse
import json
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import app_gateway as app


MEASURES = {"humidity": (("Feuchtigkeit", "Humidity"), "%"),
            "temperature": (("Temperatur", "Temperature"), "°C")}
FIELDS = {"day": ("Tagesziel", "Day Target"), "night": ("Nachtziel", "Night Target"),
          "deadband": ("Totzone", "Deadband")}
CLIMATE = ("Klimaeinstellungen", "Climate Settings")
SAVE = ("Speichern", "Save")


def require_ble(device, address):
    if not app.ble_open(device, address):
        raise ConnectionError("The app has no current BLE channel to the target device")


def controls(entries, name, measure):
    app.bounds_for(entries, name)
    unit = MEASURES[measure][1]
    numbers = [(int(match[1]), bounds) for label, bounds in entries
               if (match := re.fullmatch(r"(-?\d+)\s*" + re.escape(unit), label))]
    result = {}
    for field, labels in FIELDS.items():
        _, top, right, bottom = app.rectangle(app.bounds_for(entries, *labels))
        matches = []
        for value, bounds in numbers:
            x, y, _, end = app.rectangle(bounds)
            if x >= right and y <= (top + bottom) // 2 < end:
                matches.append((value, bounds))
        if len(matches) != 1:
            raise ValueError(f"Climate value for {field} is missing or ambiguous")
        result[field] = matches[0]
    return result


def open_panel(device, name, measure):
    entries = app.open_dashboard(device, name)
    app.tap(device, app.bounds_for(entries, *CLIMATE))
    entries = app.view(device)
    app.bounds_for(entries, name)
    app.tap(device, app.bounds_for(entries, *MEASURES[measure][0]))
    return controls(app.view(device), name, measure)


def picker(entries):
    app.bounds_for(entries, "Abbrechen", "Cancel")
    confirm = app.bounds_for(entries, "Bestätigen", "Confirm")
    numbers = [(int(label), bounds) for label, bounds in entries if re.fullmatch(r"-?\d+", label)]
    if len(numbers) != 1:
        raise ValueError("The number picker shows no unambiguous value")
    value, bounds = numbers[0]
    return value, bounds, confirm


def choose(device, address, start, wanted):
    entries = app.view(device)
    current, bounds, confirm = picker(entries)
    if current != start:
        raise ValueError("The number picker does not match the previously read value")
    # The Flutter picker wheel of the tested build moves one step per fifth of the visible height.
    while current != wanted:
        left, top, right, bottom = app.rectangle(bounds)
        x, y = (left + right) // 2, (top + bottom) // 2
        direction = 1 if wanted > current else -1
        app.adb(device, "shell", "input", "swipe", str(x), str(y), str(x),
                str(y - direction * ((bottom - top) // 5)), "470")
        previous = current
        entries = app.view(device)
        current, bounds, confirm = picker(entries)
        if not 0 < direction * (current - previous) <= abs(wanted - previous):
            app.tap(device, app.bounds_for(entries, "Abbrechen", "Cancel"))
            raise ValueError("Target on the picker wheel not reached. Selection discarded.")
    require_ble(device, address)
    app.tap(device, confirm)


def save(device, name, address):
    for attempt in range(4):
        entries = app.view(device)
        app.bounds_for(entries, name)
        if any(label in SAVE for label, _ in entries):
            button = app.bounds_for(entries, *SAVE)
            require_ble(device, address)
            app.tap(device, button)
            return
        if attempt < 3:
            left, top, right, _ = app.rectangle(app.bounds_for(entries, "Dashboard"))
            x = str((left + right) // 2)
            app.adb(device, "shell", "input", "swipe", x, str(top * 8 // 10),
                    x, str(top // 3), "450")
    raise ValueError("Save is not visible in the climate view")


def climate(device, name, address, measure, field=None, wanted=None):
    with app.ui_session():
        panel = open_panel(device, name, measure)
        before = {key: value for key, (value, _) in panel.items()}
        require_ble(device, address)
        changed = field is not None and before[field] != wanted
        if changed:
            app.tap(device, panel[field][1])
            choose(device, address, before[field], wanted)
            expected = {**before, field: wanted}
            draft = controls(app.view(device), name, measure)
            if {key: val for key, (val, _) in draft.items()} != expected:
                raise ValueError("The draft differs from the requested single value")
            save(device, name, address)
            time.sleep(.7)
            entries = app.view(device)
            app.bounds_for(entries, name)
            app.tap(device, app.bounds_for(entries, "Dashboard"))
            readback = open_panel(device, name, measure)
            if {key: val for key, (val, _) in readback.items()} != expected:
                raise ValueError("The reopened climate view does not confirm the change")
            require_ble(device, address)
            before = expected
        return {"read_utc": app.utc(), "measure": measure, "unit": MEASURES[measure][1],
                "app_values": before, "write_sent": changed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--bt-address", required=True)
    parser.add_argument("--measure", choices=MEASURES, required=True)
    parser.add_argument("--field", choices=FIELDS)
    parser.add_argument("--value", type=int)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if not app.MAC.fullmatch(args.bt_address) or not args.adb.strip() or not args.name.strip():
        parser.error("Give ADB target, device name and BLE address")
    if (args.field is None) != (args.value is None):
        parser.error("To set a value, give --field and --value together")
    if args.value is not None and args.measure == "humidity" and not 0 <= args.value <= 100:
        parser.error("Relative humidity must be between 0 and 100 percent")
    if not args.execute:
        print(json.dumps({"dry_run": True, "measure": args.measure, "field": args.field, "value": args.value}))
        return 0
    try:
        report = climate(args.adb, args.name, args.bt_address, args.measure, args.field, args.value)
        print(json.dumps(report, ensure_ascii=False))
    except (OSError, ValueError, ET.ParseError, subprocess.TimeoutExpired) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
