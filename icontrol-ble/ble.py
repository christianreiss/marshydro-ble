"""Receive advertisements from an iControl and read its primary GATT services."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time


MAC = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")
ENV = dict(os.environ, LC_ALL="C")


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def advertising_reports(lines):
    """btmon separates HCI events in column one. One event can contain several reports."""
    active = False
    packet = {}
    for line in lines:
        if line.startswith((">", "<", "@", "=")):
            if packet:
                yield packet
            packet = {}
            active = False
        text = line.strip()
        if re.match(r"LE (?:Extended )?Advertising Report \(0x", text):
            active = True
        if not active:
            continue
        key, _, value = text.partition(": ")
        if key == "Event type":
            if packet:
                yield packet
            packet = {"type": value}
        elif key == "Address" and MAC.fullmatch(value.split(" ")[0]):
            packet["address"] = value.split(" ")[0].upper()
        elif key == "Address type":
            packet["address_type"] = value.split(" ")[0].lower()
        elif key in ("Name (complete)", "Name (short)"):
            packet["name"] = value
        elif key == "RSSI" and re.match(r"-?\d+ dBm\b", value):
            packet["rssi_dbm"] = int(value.split(" ")[0])
    if packet:
        yield packet


def observe(name, address, seconds):
    adapters = [p.name for p in Path("/sys/class/bluetooth").glob("hci*")
                if re.fullmatch(r"hci\d+", p.name)]
    if len(adapters) != 1:
        raise RuntimeError("This measurement run needs exactly one local Bluetooth adapter")
    adapter = adapters[0]
    found = {}
    count = 0
    start = utc()
    monitor = subprocess.Popen(["stdbuf", "-oL", "btmon", "-i", adapter[3:]],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               env=ENV, text=True, errors="replace")

    def receive():
        nonlocal count
        for packet in advertising_reports(monitor.stdout):
            count += 1
            addr = packet.get("address")
            if not addr or packet.get("name") != name or (address and addr != address):
                continue
            row = found.setdefault(addr, {"name": name, "address": addr, "packets": 0,
                                          "first_packet_utc": utc()})
            row.update(packet)
            row["packets"] += 1
            row["last_packet_utc"] = utc()

    reader = threading.Thread(target=receive, daemon=True)
    reader.start()
    try:
        time.sleep(0.4)
        if monitor.poll() is not None:
            raise RuntimeError("Bluetooth monitor exited. Check access to the local HCI monitor.")
        scan = subprocess.run(["bluetoothctl", "--timeout", str(seconds), "scan", "le"],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=ENV,
                              text=True, errors="replace", timeout=seconds + 4)
        if scan.returncode or "Discovery started" not in scan.stdout or monitor.poll() is not None:
            raise RuntimeError("BlueZ could not complete the LE measurement run")
    finally:
        monitor.terminate()
        try:
            monitor.wait(timeout=2)
        except subprocess.TimeoutExpired:
            monitor.kill()
            monitor.wait()
        reader.join()
        monitor.stdout.close()
    return {"start_utc": start, "end_utc": utc(), "scan_duration_s": seconds, "adapter": adapter,
            "received_reports": count, "hits": list(found.values())}


def primary_services(adapter, address, address_type):
    if address_type not in ("public", "random"):
        raise ValueError("The address type must come from a radio observation")
    result = subprocess.run(["gatttool", "-i", adapter, "-b", address, "-t", address_type, "--primary"],
                            capture_output=True, text=True, env=ENV, timeout=20)
    uuids = re.findall(r"^attr handle = .*? uuid: ([0-9a-fA-F-]{36})$", result.stdout, re.M)
    if result.returncode or not uuids:
        raise RuntimeError("The GATT connection returned no primary services")
    return {"time_utc": utc(), "primary_services": uuids}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--name", default="MH-CB43", help="Exact advertised device name")
    ap.add_argument("--address", help="Address previously matched over the air")
    ap.add_argument("--duration", type=int, default=45, help="Seconds, 3 to 60")
    ap.add_argument("--gatt", action="store_true", help="Query services at the recognized address")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    if not 3 <= args.duration <= 60 or (args.address and not MAC.fullmatch(args.address)):
        ap.error("Invalid scan duration or BLE address")
    if args.gatt and not args.address:
        ap.error("--gatt requires the matched --address")
    if not args.execute:
        print(json.dumps({"dry_run": True, "name": args.name, "scan_s": args.duration, "gatt": args.gatt}))
        return 0
    report = {}
    try:
        report = observe(args.name, args.address.upper() if args.address else None, args.duration)
        if args.gatt and report["hits"]:
            target = report["hits"][0]
            report["gatt"] = primary_services(report["adapter"], target["address"], target.get("address_type"))
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report["error"] = str(exc)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if "error" in report:
        return 2
    return 0 if report.get("hits") else 3


if __name__ == "__main__":
    sys.exit(main())
