"""Local access through the German or English Mars Hydro app on your own Android device."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import math
import re
import select
import subprocess
import sys
import time
import xml.etree.ElementTree as ET


PACKAGE = "com.marspro.meizhi"
SENSORS = {"Temperatur": (("Temperatur", "temperature", "°C"), ("Feuchtigkeit", "humidity", "%")),
           "Temperature": (("Temperature", "temperature", "°C"), ("Humidity", "humidity", "%"))}
PORTS = {"Licht 1", "Licht 2", "Ventilator", "Abluftventilator", "iHub-4AC", "iHub-Pro",
         "Light 1", "Light 2", "Fan", "Inline Fan"}
MAC = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")
CARD_MARKERS = ("\nTemperatur\nAVG\n", "\nTemperature\nAVG\n")


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def ui_session():
    # All CLIs open the same inode, even on a read-only bind mount.
    with open(__file__, "rb") as common_file:
        try:
            fcntl.flock(common_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ConnectionError("Another gateway call is currently operating the app.") from exc
        yield


def adb(device, *command, timeout=16):
    result = subprocess.run(["adb", "-s", device, *command], capture_output=True, timeout=timeout)
    if result.returncode:
        if (b"device" in result.stderr and b"not found" in result.stderr) or b"device offline" in result.stderr:
            raise ConnectionError("ADB target is unreachable. Check the emulator or tablet with adb devices.")
        raise ConnectionError(f"ADB call failed (exit {result.returncode}). Check the connection to the ADB target.")
    return result.stdout


def parse_view(output):
    start, end = output.find(b"<?xml"), output.rfind(b"</hierarchy>")
    if start < 0 or end < start:
        raise ValueError("Android returned an incomplete view tree")
    root = ET.fromstring(output[start:end + len(b"</hierarchy>")])
    entries = []
    for n in root.iter("node"):
        if n.get("package") != PACKAGE or n.get("password") == "true":
            continue
        label = (n.get("content-desc") or n.get("text") or "").replace("\u200b", "").strip()
        if label:
            entries.append((label, n.get("bounds", "")))
    return entries


def view(device):
    for attempt in range(2):
        try:
            return parse_view(adb(device, "exec-out", "uiautomator", "dump", "/dev/tty"))
        except (ValueError, ET.ParseError, subprocess.TimeoutExpired):
            if attempt:
                raise
    raise RuntimeError("No view")


def rectangle(bounds):
    match = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds)
    if not match:
        raise ValueError("Control has no unambiguous position")
    x, y, x2, y2 = map(int, match.groups())
    if x2 <= x or y2 <= y:
        raise ValueError("Control has no usable area")
    return x, y, x2, y2


def bounds_for(entries, *labels):
    matches = [bounds for label, bounds in entries if label in labels]
    if len(matches) != 1:
        raise ValueError(f"Control is missing or ambiguous: {labels[0]}")
    return matches[0]


def tap(device, bounds, *, right=False):
    x, y, x2, y2 = rectangle(bounds)
    pos = x + (x2 - x) * 9 // 10 if right else (x + x2) // 2
    adb(device, "shell", "input", "tap", str(pos), str((y + y2) // 2))


def connected(report, address):
    """Android 16 can mask four MAC octets. Use only the current channel line."""
    matches = []
    for line in report.splitlines():
        m = re.match(r"\s*id:\s*\d+\s+address:\s*([0-9a-fx:]+)\s+transport:\s*BT_TRANSPORT_LE\s+"
                     r"ch_state:\s*GATT_CH_OPEN,\s*ACL holders gatt_if:\s*(.*)", line, re.I)
        if not m or not re.search(r"\bcom\.marspro\.meizhi\s*\(", m[2]):
            continue
        observed = m[1].lower().split(":")
        expected = address.lower().split(":")
        if len(observed) == 6 and observed[-2:] == expected[-2:] and all(
                left in ("xx", right) for left, right in zip(observed, expected)):
            matches.append(m[1])
    return len(matches) == 1


def ble_open(device, address):
    report = adb(device, "shell", "dumpsys", "bluetooth_manager").decode(errors="replace")
    return connected(report, address)


def controller_cards(entries, name):
    return [bounds for label, bounds in entries if any(label.startswith(name + m) for m in CARD_MARKERS)]


def dashboard(entries, target):
    labels = [label for label, _ in entries]
    if target not in labels or "Dashboard" not in labels:
        raise ValueError("The dashboard of the selected device is not open")
    clusters = [label.splitlines() for label in labels if label.startswith(("Temperatur\n", "Temperature\n"))]
    if len(clusters) != 1:
        raise ValueError("No unambiguous sensor view")
    fields = clusters[0]
    result = {}
    for label, field, unit in (*SENSORS[fields[0]], ("VPD", "vpd", "kPa")):
        if fields.count(label) != 1:
            raise ValueError(f"Field {label} is not unambiguous")
        i = fields.index(label) + 1
        if i >= len(fields):
            raise ValueError(f"Value for {label} is missing")
        if fields[i] == "--":
            continue
        if i + 1 >= len(fields) or fields[i+1] != unit:
            raise ValueError(f"Unexpected unit for {label}")
        n = float(fields[i].replace(",", "."))
        if not math.isfinite(n) or (field == "humidity" and not 0 <= n <= 100) or (field == "vpd" and n < 0):
            raise ValueError(f"Invalid value for {label}")
        result[field] = {"value": n, "unit": unit}
    if not result:
        raise ValueError("All three sensor values are missing")
    ports = {}
    for label in labels:
        lines = label.splitlines()
        if len(lines) > 1 and lines[0] in PORTS:
            ports[lines[0]] = lines[1:]
    return result, ports


def open_dashboard(device, name):
    entries = view(device)
    labels = {label for label, _ in entries}
    if name in labels and "Dashboard" in labels:
        if not any(label.startswith(("Temperatur\n", "Temperature\n")) for label in labels):
            # The navigation is also visible under climate settings and history.
            tap(device, bounds_for(entries, "Dashboard"))
            entries = view(device)
            bounds_for(entries, name)
            bounds_for(entries, "Dashboard")
        return entries
    cards = controller_cards(entries, name)
    if len(cards) != 1:
        raise ValueError("Selected device card is missing. Open the device overview in the app.")
    if labels & {"Verbindung verloren", "Connection lost"} and sum(
            any(marker in label for marker in CARD_MARKERS) for label in labels) == 1:
        raise ConnectionError("The app reports a lost connection. Check Bluetooth.")
    tap(device, cards[0])
    deadline = time.monotonic() + 25
    while True:
        entries = view(device)
        labels = {label for label, _ in entries}
        if name in labels and "Dashboard" in labels:
            return entries
        if time.monotonic() >= deadline:
            raise ConnectionError("Device card opened, target dashboard not connected yet")
        time.sleep(.5)


def wait_radio(device, state):
    deadline = time.monotonic() + 12
    while True:
        status = adb(device, "shell", "dumpsys", "bluetooth_manager")
        if re.search(rb"^\s*state:\s*" + state + rb"\s*$", status, re.M):
            return
        if time.monotonic() >= deadline:
            raise ConnectionError("Emulator Bluetooth did not reach the expected state")
        time.sleep(.3)


def fetch_config(device, name, address, pi, serial):
    with ui_session():
        return fetch_config_locked(device, name, address, pi, serial)


def fetch_config_locked(device, name, address, pi, serial):
    if not re.fullmatch(r"(?:[A-Za-z0-9_][\w.-]*@)?[A-Za-z0-9][A-Za-z0-9.-]*", pi, re.ASCII):
        raise ValueError("Give the SSH target for the Pi as user@host or host")
    if not MAC.fullmatch(address) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", serial):
        raise ValueError("Invalid BLE address or device ID")
    if not re.fullmatch(r"emulator-[0-9]+", device) or adb(device, "shell", "getprop", "ro.boot.qemu").strip() != b"1":
        raise ValueError("Give your own Android emulator for this fetch")
    entries = view(device)
    labels = {label for label, _ in entries}
    if name in labels and "Dashboard" in labels:
        dashboard(entries, name)
        adb(device, "shell", "input", "keyevent", "KEYCODE_BACK")
        entries = view(device)
    if len(controller_cards(entries, name)) != 1:
        raise ValueError("For the config fetch, open the device overview with the unambiguous target card")
    report = adb(device, "shell", "dumpsys", "bluetooth_manager").decode(errors="replace")
    if not re.search(r"^\s*state:\s*ON\s*$", report, re.M):
        raise ConnectionError("Turn on Bluetooth in the test emulator")
    channels = [line for line in report.splitlines() if re.match(r"\s*id:\s*\d+\s+address:", line)
                and "ch_state: GATT_CH_OPEN," in line]
    if channels and (len(channels) != 1 or not connected(channels[0], address)):
        raise ConnectionError("Another GATT channel is open in the emulator")
    cmd = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=5",
           "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2", pi,
           "python3", "-E", "-s", "-S", "-B", "/opt/icontrol/ble_sniff.py", "--address", address,
           "--device-id=" + serial, "--duration", "75", "--ready-signal", "--execute"]
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, bufsize=0) as reader:
        try:
            if not select.select([reader.stdout], [], [], 12)[0] or reader.stdout.readline(80) != b'{"ready":true}\n':
                raise ConnectionError("The config reader on the Pi reports no readiness")
            if channels:
                try:
                    adb(device, "shell", "svc", "bluetooth", "disable")
                    wait_radio(device, b"OFF")
                finally:
                    adb(device, "shell", "svc", "bluetooth", "enable")
                wait_radio(device, b"ON")
            # A new connection can already arise when the device card is found again.
            deadline = time.monotonic() + 48
            next_tap = 0
            while time.monotonic() < deadline:
                if select.select([reader.stdout], [], [], .5)[0]:
                    break
                if time.monotonic() >= next_tap:
                    cards = controller_cards(view(device), name)
                    if len(cards) > 1:
                        raise ValueError("Several device cards match the selected target")
                    if cards:
                        tap(device, cards[0])
                    next_tap = time.monotonic() + 6
            output, _ = reader.communicate(timeout=8)
            if reader.returncode or not output:
                raise ConnectionError("No fresh config reply received from the Pi")
            row = json.loads(output)
            if not isinstance(row, dict) or not isinstance(row.get("config"), dict):
                raise ValueError("Unexpected reply from the config reader")
            return row
        finally:
            if reader.poll() is None:
                reader.kill()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--adb", required=True, help="Already paired tablet as listed by adb devices")
    p.add_argument("--name", required=True, help="Exact display name of your own controller")
    p.add_argument("--bt-address", required=True, help="BLE address assigned to the device")
    p.add_argument("--count", type=int, default=1, help="Number of measurements, 1-60")
    p.add_argument("--pause", type=int, default=4, help="Seconds between measurements, 1-60")
    p.add_argument("--config-from-pi", metavar="SSH-TARGET",
                   help="Fetch the stored settings once through the Pi and the original app in the emulator")
    p.add_argument("--device-id", help="Device ID of the controller for --config-from-pi")
    action = p.add_mutually_exclusive_group()
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--execute", action="store_true")
    a = p.parse_args()
    if not MAC.fullmatch(a.bt_address) or not a.name.strip() or not a.adb.strip():
        p.error("Give target, device name and BLE address")
    if not (1 <= a.count <= 60 and 1 <= a.pause <= 60):
        p.error("Count and pause must be in the range 1-60")
    if a.config_from_pi and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", a.device_id or ""):
        p.error("For the config fetch, give --device-id with the device ID")
    if not a.execute:
        if a.config_from_pi:
            print(json.dumps({"dry_run": True, "method": "getConfigFile", "source": "pi-ble"}))
        else:
            print(json.dumps({"dry_run": True, "measurements": a.count, "pause_s": a.pause}))
        return 0
    previous = None
    try:
        if a.config_from_pi:
            print(json.dumps(fetch_config(a.adb, a.name, a.bt_address, a.config_from_pi, a.device_id),
                             ensure_ascii=False, allow_nan=False))
            return 0
        for i in range(a.count):
            with ui_session():
                entries = view(a.adb) if i else open_dashboard(a.adb, a.name)
                values, ports = dashboard(entries, a.name)
                if not ble_open(a.adb, a.bt_address):
                    raise ConnectionError("The vendor app has no open GATT channel to the target")
            print(json.dumps({"read_utc": utc(), "gatt_open": True, "sensors": values,
                              "values_changed": None if previous is None else previous != values,
                              "ports": ports}, ensure_ascii=False, allow_nan=False), flush=True)
            previous = values
            if i + 1 < a.count:
                time.sleep(a.pause)
    except (OSError, ValueError, ET.ParseError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"time_utc": utc(), "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
