"""Read synthetic climate values, or a received configuration or fragmented system status, offline."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "icontrol-ble"))
from ble_status import SystemFragments, config_sample, sample, system_sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--config", action="store_true", help="Read climate targets and device settings from a synthetic reply")
    mode.add_argument("--system-status", action="store_true", help="Decode device version and connection status from two BLE fragments")
    args = parser.parse_args()
    fixtures = ROOT / "icontrol-ble/tests/data"
    # The demo uses the example's fixed receive clock. The live program uses the system clock.
    if args.config:
        payload = (fixtures / "climate_config.json").read_bytes()
        report = config_sample(payload, "EXAMPLE", received=1001.5, previous=None, max_age=15)
    elif args.system_status:
        fragments = SystemFragments()
        report = None
        for line in (fixtures / "system_status.hex").read_text().splitlines():
            body = fragments.feed(bytes.fromhex(line), now=1.0)
            if body is not None:
                report = system_sample(body, "EXAMPLE", received=1001.5, previous=None, max_age=15)
    else:
        payload = (fixtures / "radio_status.json").read_bytes().rstrip(b"\n")
        report = sample(payload, "EXAMPLE", received=1001.5, previous=None, max_age=15)
    if report is None:
        sys.exit("The protocol decoder rejected the synthetic example.")
    print(json.dumps({"source": "synthetic offline example", **report}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
