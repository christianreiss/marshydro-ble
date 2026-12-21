"""Check the Bluetooth tools, documentation and bundled BlueZ packages offline."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "icontrol-ble"
VENDOR = ROOT / "third_party"


def check_inputs():
    pi = VENDOR / "bluez-pi"
    lines = (pi / "SHA256SUMS").read_text().splitlines()
    packages = {p.name for p in pi.iterdir() if p.name not in {"COPYRIGHT", "SHA256SUMS"}}
    if {line.split()[1] for line in lines} != packages or len(packages) != 4:
        raise ValueError("Incomplete Pi binary or source package")
    for line in lines:
        digest, name = line.split()
        if hashlib.sha256((pi / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"SHA-256 checksum mismatch for {name}")
    if not shutil.which("stdbuf"):
        raise FileNotFoundError("stdbuf is missing. The base setup is described in docs/OFFLINE.md")


def test_docs():
    files = list(ROOT.glob("*.md")) + list((ROOT / "docs").glob("*.md"))
    files += list(APP.glob("*.md")) + list(VENDOR.glob("*.md"))
    for page in files:
        for link in re.findall(r"\[[^\]\n]+\]\(([^)\s]+)\)", page.read_text()):
            if link.startswith(("https://", "http://", "#")):
                continue
            target = (page.parent / unquote(link.split("#")[0])).resolve()
            if not target.is_relative_to(ROOT) or not target.is_file():
                raise ValueError(f"Broken local link in {page.name}: {link}")


def test_commands():
    commands = {
        "ble.py": ["--name", "MH-CB43"],
        "ble_status.py": ["--address", "00:00:00:00:00:01", "--device-id", "EXAMPLE"],
        "ble_sniff.py": ["--address", "00:00:00:00:00:01", "--device-id", "EXAMPLE"],
        "app_gateway.py": ["--adb", "DEMO", "--name", "DEMO", "--bt-address", "00:00:00:00:00:01"],
        "app_climate.py": ["--adb", "DEMO", "--name", "DEMO", "--bt-address", "00:00:00:00:00:01",
                     "--measure", "humidity", "--field", "day", "--value", "65"],
        "app_light.py": ["--adb", "DEMO", "--name", "DEMO", "--bt-address", "00:00:00:00:00:01",
                     "--light", "1", "--state", "off"],
        "app_outlet.py": ["--adb", "DEMO", "--name", "DEMO", "--bt-address", "00:00:00:00:00:01",
                         "--outlet", "4", "--state", "off"],
    }
    config = ["--device-id", "EXAMPLE", "--config-from-pi", "example-pi"]
    bridge = ["--config", str(ROOT / "tools" / "icontrol-bridge.conf.example")]
    variants = [
        ("app_exhaust.py", commands["app_gateway.py"] + config + ["--start", "08:00", "--end", "20:00", "--level", "30"]),
        ("app_exhaust.py", commands["app_gateway.py"] + config + ["--environment", "humidity", "--level", "30"]),
        ("ble_status.py", commands["ble_status.py"] + ["--events"]),
        ("ble_command.py", commands["ble_status.py"] + ["--config"]),
        ("ble_command.py", commands["ble_status.py"] + ["--set", "target.humi.targetDay", "66"]),
        ("ble_bridge.py", bridge),
        ("ble_bridge.py", bridge + ["--once"]),
        ("app_gateway.py", commands["app_gateway.py"] + config),
        ("app_outlet.py", commands["app_gateway.py"] + ["--outlet", "4", "--humidity-role", "humidify"] + config),
    ]
    for program, args in [*commands.items(), *variants]:
        for flag in ([], ["--dry-run"]):
            out = subprocess.check_output([sys.executable, "-B", str(APP / program), *args, *flag])
            if json.loads(out).get("dry_run") is not True:
                raise ValueError(f"Preview for {program} is missing")
    # As in the systemd unit: -I keeps the script directory off the search path, -S omits site.
    out = subprocess.check_output([sys.executable, "-I", "-S", "-B", str(APP / "ble_bridge.py"), *bridge])
    if json.loads(out).get("dry_run") is not True:
        raise ValueError("Preview for ble_bridge.py under -I -S is missing")
    launcher = str(ROOT / "tools/emulator-radio.sh")
    subprocess.run(["bash", "-n", launcher], check=True)
    for flag in ([], ["--dry-run"]):
        preview = subprocess.check_output(["bash", launcher, *flag, "example-pi", "example-avd"])
        if not preview.startswith(b"Preview:"):
            raise ValueError("Preview for the emulator radio test is missing")
    demo = subprocess.check_output([sys.executable, "-B", str(ROOT / "tools/demo.py")])
    row = json.loads(demo)
    if row["outlets"]["O1"]["on"] != 1 or row["exhaust"]["level"] != 0:
        raise ValueError("Unexpected result of the replica demo")
    system_demo = subprocess.check_output([sys.executable, "-B", str(ROOT / "tools/demo.py"), "--system-status"])
    system = json.loads(system_demo)
    if system["system"]["hwver"] != "V54" or system["network"]["bluetooth"]["isConnect"] != 1:
        raise ValueError("Hardware version or Bluetooth connection missing in the system status")
    config_demo = subprocess.check_output([sys.executable, "-B", str(ROOT / "tools/demo.py"), "--config"])
    config = json.loads(config_demo)["config"]
    if config["target"]["humi"]["deadband"] != 10 or config["device"]["ps4"]["O4"]["modeType"] != 3:
        raise ValueError("Humidity threshold or outlet mode missing in the config example")


def run():
    sys.dont_write_bytecode = True
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    check_inputs()
    test_docs()
    test_commands()
    sys.path.insert(0, str(APP))
    print("BlueZ checksums, document links, CLI previews and three offline demos checked.", flush=True)
    suite = unittest.defaultTestLoader.discover(str(APP / "tests"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.skipped or result.testsRun == 0:
        raise RuntimeError("Incomplete test suite (empty selection or skipped tests)")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    try:
        sys.exit(run())
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
