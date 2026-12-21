"""Set the timer or environment mode of the iControl exhaust through the original app."""
import argparse
import json
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import app_gateway as app
import app_climate
from app_outlet import clock_labels, require_ble


FAN = ("Abluftventilator", "Inline Fan")
TIMER = ("Zeitgesteuerter Modus", "Timer Mode")
ENVIRONMENT = ("Umweltmodus", "Environmental Mode")
MODE = ("Modus", "Mode")
STRATEGIES = {
    "combined": (13, ("Temperatur & Feuchtigkeit", "Temperatur & Luftfeuchtigkeit", "Temperature & Humidity")),
    "temperature": (7, ("Temperaturpriorität", "Temperatur-Priorität", "Temperature Priority")),
    "humidity": (8, ("Feuchtigkeitspriorität", "Feuchtigkeits-Priorität", "Humidity Priority")),
}
START = ("Startzeit", "Start Time")
END = ("Endzeit", "End Time")
SPEED = ("Windgeschwindigkeit", "Windstärke", "Wind Speed")
TIME_PICKER = ("Stunde\nMinute", "Hour\nMinute")
CONFIRM = ("Bestätigen", "Confirm")


def seconds_of_day(value):
    if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise argparse.ArgumentTypeError("Give the time as HH:MM")
    hour, minute = map(int, value.split(":"))
    return hour * 3600 + minute * 60


def time_row(panel, field):
    rows = [(label.partition("\n")[2], bounds) for label, bounds in panel
            if label.partition("\n")[0] in field and "\n" in label]
    if len(rows) != 1:
        raise ValueError(f"Time field is missing or ambiguous: {field[0]}")
    return rows[0]


def displays_time(label, seconds):
    return any(label.lstrip("0") == formatted.lstrip("0") for formatted in clock_labels(seconds))


def wind_speed(panel):
    _, top, right, bottom = app.rectangle(app.bounds_for(panel, *SPEED))
    matches = []
    for label, bounds in panel:
        match = re.fullmatch(r"([0-9]{1,3})\s*%", label)
        if match:
            left, y, _, end = app.rectangle(bounds)
            if left >= right and y <= (top + bottom) // 2 < end:
                matches.append((int(match[1]), bounds))
    if len(matches) != 1:
        raise ValueError("Exhaust percent level is missing or ambiguous")
    return matches[0]


def clock_wheels(panel):
    app.bounds_for(panel, *TIME_PICKER)
    app.bounds_for(panel, "Abbrechen", "Cancel")
    app.bounds_for(panel, *CONFIRM)
    wheels = [(label, bounds) for label, bounds in panel if re.fullmatch(r"AM|PM|[0-9]{1,2}", label)]
    wheels.sort(key=lambda entry: app.rectangle(entry[1])[0])
    labels = [label for label, _ in wheels]
    if len(labels) == 3 and labels[0] in ("AM", "PM") and all(value.isdigit() for value in labels[1:]):
        return wheels
    if len(labels) == 2 and all(value.isdigit() for value in labels):
        return wheels
    raise ValueError("Unexpected fields in the app time picker")


def wheel_value(label):
    return ("AM", "PM").index(label) if label in ("AM", "PM") else int(label)


def choose_time(device, panel, field, wanted):
    current, bounds = time_row(panel, field)
    if displays_time(current, wanted):
        return
    app.tap(device, bounds)
    picker = app.view(device)
    wheels = clock_wheels(picker)
    hour, minute = divmod(wanted // 60, 60)
    goal = (hour // 12, hour % 12 or 12, minute) if len(wheels) == 3 else (hour, minute)
    for index, target in enumerate(goal):
        for _ in range(15):
            label, bounds = wheels[index]
            delta = target - wheel_value(label)
            if delta == 0:
                break
            left, top, right, bottom = app.rectangle(bounds)
            x, y = (left + right) // 2, (top + bottom) // 2
            step = (bottom - top) * 15 // 100 * (1 if delta > 0 else -1)
            for _ in range(min(abs(delta), 5)):
                app.adb(device, "shell", "input", "swipe", str(x), str(y + step), str(x), str(y - step), "420")
                time.sleep(.18)
            picker = app.view(device)
            wheels = clock_wheels(picker)
            if len(wheels) != len(goal):
                raise ValueError("The app time picker changed its format")
        else:
            raise ValueError(f"Time picker did not reach the target for {field[0]}")
    if tuple(wheel_value(label) for label, _ in wheels) != goal:
        raise ValueError("The app time picker shows a different time")
    app.tap(device, app.bounds_for(picker, *CONFIRM))


def blower_card(device, name):
    panel = app.open_dashboard(device, name)
    for attempt in range(4):
        cards = [bounds for label, bounds in panel if label.split("\n", 1)[0] in FAN and "\n" in label]
        if len(cards) == 1:
            return cards[0]
        if cards or attempt == 3:
            raise ValueError("Dashboard shows no unambiguous exhaust card")
        x, top, right, _ = app.rectangle(app.bounds_for(panel, "Dashboard"))
        center = str((x + right) // 2)
        app.adb(device, "shell", "input", "swipe", center, str(top // 3), center, str(top * 9 // 10), "400")
        panel = app.view(device)


def open_mode(device, name, address, labels):
    card = blower_card(device, name)
    require_ble(device, address)
    app.tap(device, card)
    panel = app.view(device)
    app.bounds_for(panel, *FAN)
    app.tap(device, app.bounds_for(panel, *labels))


def choose_speed(device, address, speed):
    current, bounds = wind_speed(app.view(device))
    if current != speed:
        app.tap(device, bounds)
        app_climate.choose(device, address, current, speed)


def save_mode(device, address, panel):
    require_ble(device, address)
    app.tap(device, app.bounds_for(panel, "Einschalten", "Turn on"))
    app.bounds_for(app.view(device), *FAN)
    app.adb(device, "shell", "input", "keyevent", "KEYCODE_BACK")


def program_timer(device, name, address, start, end, speed):
    open_mode(device, name, address, TIMER)
    choose_time(device, app.view(device), START, start)
    choose_time(device, app.view(device), END, end)
    choose_speed(device, address, speed)
    panel = app.view(device)
    app.bounds_for(panel, *FAN)
    if (not displays_time(time_row(panel, START)[0], start)
            or not displays_time(time_row(panel, END)[0], end) or wind_speed(panel)[0] != speed):
        raise ValueError("Exhaust draft differs from the requested time window or percent level")
    save_mode(device, address, panel)


def program_environment(device, name, address, strategy, speed):
    open_mode(device, name, address, ENVIRONMENT)
    panel = app.view(device)
    app.bounds_for(panel, *FAN)
    current, bounds = time_row(panel, MODE)
    _, labels = STRATEGIES[strategy]
    if current not in labels:
        app.tap(device, bounds)
        picker = app.view(device)
        for _, choices in STRATEGIES.values():
            app.bounds_for(picker, *choices)
        app.tap(device, app.bounds_for(picker, *labels))
    choose_speed(device, address, speed)
    panel = app.view(device)
    app.bounds_for(panel, *FAN)
    if time_row(panel, MODE)[0] not in labels or wind_speed(panel)[0] != speed:
        raise ValueError("Exhaust draft differs from the requested environment strategy or percent level")
    save_mode(device, address, panel)


def read_blower(device, name, address, pi, serial):
    report = app.fetch_config_locked(device, name, address, pi, serial)
    blower = report["config"].get("device", {}).get("blower")
    if not isinstance(blower, dict):
        raise ValueError("The controller returned no exhaust config")
    return report, blower


def matches_timer(blower, start, end, speed):
    periods = [period for period in blower.get("timePeriod", []) if period.get("enabled") == 1]
    return (blower.get("modeType") == 1 and blower.get("maxSpeed") == speed and len(periods) == 1
            and (periods[0].get("startTime", 0), periods[0].get("endTime", 0), periods[0].get("weekmask"))
            == (start, end, 127))


def configure_blower(args, matches, program, description):
    with app.ui_session():
        report, blower = read_blower(*args)
        if matches(blower):
            return {"received_utc": report["received_utc"], "device_time_unix": report["device_time_unix"],
                    "write_sent": False}
        try:
            program()
            after, blower = read_blower(*args)
        except (OSError, ValueError, ET.ParseError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"{description} not confirmed. {exc} Open the dashboard before calling again.") from exc
        if after["device_time_unix"] <= report["device_time_unix"] or not matches(blower):
            raise ValueError(f"The new BLE connection does not yet confirm the requested {description}")
        return {"received_utc": after["received_utc"], "device_time_unix": after["device_time_unix"],
                "write_sent": True}


def set_timer(device, name, address, pi, serial, start, end, speed):
    report = configure_blower((device, name, address, pi, serial),
                              lambda blower: matches_timer(blower, start, end, speed),
                              lambda: program_timer(device, name, address, start, end, speed), "exhaust timer")
    return {**report, "modeType": 1, "start_s": start, "end_s": end, "level_percent": speed}


def set_environment(device, name, address, pi, serial, strategy, speed):
    mode, _ = STRATEGIES[strategy]
    report = configure_blower((device, name, address, pi, serial),
                              lambda blower: blower.get("modeType") == mode and blower.get("maxSpeed") == speed,
                              lambda: program_environment(device, name, address, strategy, speed), "exhaust environment mode")
    return {**report, "modeType": mode, "environment": strategy, "level_percent": speed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--bt-address", required=True)
    parser.add_argument("--config-from-pi", required=True, metavar="SSH-TARGET")
    parser.add_argument("--device-id", required=True)
    parser.add_argument("--start", type=seconds_of_day, metavar="HH:MM")
    parser.add_argument("--end", type=seconds_of_day, metavar="HH:MM")
    parser.add_argument("--environment", choices=STRATEGIES, help="Combined control, temperature priority or humidity priority")
    parser.add_argument("--level", type=int, required=True, metavar="PERCENT")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if not app.MAC.fullmatch(args.bt_address) or not args.name.strip() or not args.adb.strip():
        parser.error("Give ADB target, device name and BLE address")
    if not 1 <= args.level <= 100:
        parser.error("Give a percent level from 1 to 100")
    if args.environment and (args.start is not None or args.end is not None):
        parser.error("Give --environment without --start and --end")
    if not args.environment and (args.start is None or args.end is None or args.start == args.end):
        parser.error("For the timer, give two different switching times with --start and --end")
    if not args.execute:
        wanted = {"environment": args.environment} if args.environment else {"start_s": args.start, "end_s": args.end}
        print(json.dumps({"dry_run": True, **wanted, "level_percent": args.level}))
        return 0
    target = (args.adb, args.name, args.bt_address, args.config_from_pi, args.device_id)
    try:
        report = (set_environment(*target, args.environment, args.level) if args.environment
                  else set_timer(*target, args.start, args.end, args.level))
        print(json.dumps(report, ensure_ascii=False))
    except (OSError, ValueError, ET.ParseError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"time_utc": app.utc(), "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
