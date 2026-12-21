"""Switch a manual light output of the assigned MH-CB43 through the app gateway."""
import argparse
import json
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

from app_gateway import MAC, adb, ble_open, dashboard, open_dashboard, tap, ui_session, utc, view


PORT_LABELS = {"Licht 1": ("Licht 1", "Light 1"), "Licht 2": ("Licht 2", "Light 2")}


def card(entries, name, port):
    dashboard(entries, name)
    cards = [(label.splitlines(), bounds) for label, bounds in entries
             if label.split("\n", 1)[0] in PORT_LABELS[port]]
    if len(cards) != 1:
        raise ValueError("Light card is not unambiguous")
    lines, bounds = cards[0]
    if len(lines) != 3 or lines[1] not in {"Manueller Modus", "Manual Mode"}:
        raise ValueError("Light output is not in manual mode")
    level = re.fullmatch(r"(100|[1-9]?\d)\s*%", lines[2])
    if lines[2] == "OFF":
        return False, bounds
    if lines[2] == "ON" or level and int(level[1]) > 0:
        return True, bounds
    raise ValueError("Unknown light display. Check the setting in the app.")


def switch(device, name, address, port, wanted):
    with ui_session():
        return _switch_in_session(device, name, address, port, wanted)


def _switch_in_session(device, name, address, port, wanted):
    entries = view(device)
    labels = {label for label, _ in entries}
    switches = {"Schalter", "Switch"}
    ports = set(PORT_LABELS[port])
    if ports & labels and switches & labels:
        # After an interrupted operation, first verify the identity on the dashboard.
        adb(device, "shell", "input", "keyevent", "KEYCODE_BACK")
    entries = open_dashboard(device, name)
    before, bounds = card(entries, name, port)
    if not ble_open(device, address):
        raise ConnectionError("The vendor app has no open BLE channel to the target")
    if before == wanted:
        return {"time_utc": utc(), "output": port, "write_sent": False, "app_on": before}
    tap(device, bounds)
    panel = view(device)
    controls = [b for label, b in panel if label in switches]
    if len(controls) != 1 or len(ports & {label for label, _ in panel}) != 1:
        raise ValueError("Expected light switch is missing")
    if not ble_open(device, address):
        raise ConnectionError("BLE connection lost before operating the switch")
    # A single switching pulse. Never repeat automatically, even without a reply.
    tap(device, controls[0], right=True)
    time.sleep(.7)
    after_tap = view(device)
    labels = {label for label, _ in after_tap}
    if len(ports & labels) != 1 or len(switches & labels) != 1:
        raise ValueError("The app left the switch view. Check the initial state.")
    adb(device, "shell", "input", "keyevent", "KEYCODE_BACK")
    for _ in range(3):
        after, _ = card(view(device), name, port)
        if after == wanted and ble_open(device, address):
            return {"time_utc": utc(), "output": port, "write_sent": True, "app_on": after}
        time.sleep(.5)
    raise ValueError("Target setting not confirmed after the switching pulse. Check the output.")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--adb", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--bt-address", required=True)
    p.add_argument("--light", type=int, choices=(1, 2), required=True)
    p.add_argument("--state", choices=("on", "off"), required=True)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--execute", action="store_true")
    a = p.parse_args()
    if not MAC.fullmatch(a.bt_address) or not a.name.strip() or not a.adb.strip():
        p.error("Give target, device name and BLE address")
    if not a.execute:
        print(json.dumps({"dry_run": True, "light": a.light, "state": a.state}))
        return 0
    try:
        report = switch(a.adb, a.name, a.bt_address, f"Licht {a.light}", a.state == "on")
        print(json.dumps(report, ensure_ascii=False))
    except (OSError, ValueError, ET.ParseError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"time_utc": utc(), "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
