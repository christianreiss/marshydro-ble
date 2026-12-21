# Recovery and cross-check

## When no fresh measurement arrives

| Symptom | Check | Action |
|---|---|---|
| `ble.py` reports no hits | `bluetoothctl show`, distance, exactly one adapter, active tablet connection | Release the assigned radio client and repeat the time-limited scan at the receiver. |
| Default MTU or missing CCCD | Service `00ff`, notify characteristic `ff01` and descriptor `2902` must be within the discovered service | Compare firmware and device identity. The direct reader ends the attempt if the profile does not match. |
| Connection present, but timeout | Exact serial ID, UTC clock of the receiver and missing/old messages | Check `date -u`, request two current telegrams again. The default allows an age of 15 seconds. |
| App shows values despite "Connection lost" | Target name plus current open GATT connection | Switch on Bluetooth on the tablet and reopen your own dashboard. For an independent measurement, leave the radio connection to the Pi. |
| Device list stays empty after app restart | App logged in, suitable permissions, normal network state and bound account | In the trial, the card became usable again after the WAN returned and after logging in again. A separate Pi run had already worked with the WAN blocked. |
| ADB reports `offline` | `adb devices -l`, local debugging authorization and current connection port | On the tablet, check your own PC pairing, connect with the displayed port and adopt the confirmed ID. |
| Light command without clear acknowledgment | Operating mode, original state and real load | Check the state independently at the Pi or on site. The client does not repeat the switching pulse automatically. |
| Live values arrive, but `ble_status.py --config` times out | Check who requested the configuration | For temperature, relay and system, use `--events`. For stored targets, have the original app in the emulator establish a new connection via `app_gateway.py --config-from-pi`. [Instructions](README.md#read-the-configuration-while-the-emulator-link-is-running) |
| The emulator disappears after a set command | The AVD is missing from `adb devices -l`. Check the state of `hci0` at the Pi | Restart the launch helper, load the device overview and read the current setting from a new connection. In the verified abort, the humidity role was already stored. The repeated CLI call reported `write_sent: false`. [Sequence with times](MEASUREMENTS.md#humidity-roles-on-the-free-o4) |

## Backing up settings and history

Before a set attempt, record the output, connected load, initial state, mode and existing schedules privately. For separate measurement links, note receive time, device time and source for each. A dashboard view documents the observed state. A complete backup or restoration of the original firmware was not tried.

On the trial tablet, the display should afterwards turn off again **after ten minutes of inactivity**. Android stores `screen_off_timeout` in milliseconds. The following commands set the desired value for user 0 and read it back. If "Stay awake while charging" is active, check your own developer option. An open scrcpy window can run without `--stay-awake`.

```bash
adb -s "$TABLET" shell settings --user 0 put system screen_off_timeout 600000
adb -s "$TABLET" shell settings --user 0 get system screen_off_timeout
```

## Two independent proofs for a light output

1. On site, check the freely usable output, the permitted reset and the initial state. In the trial, light 1 was unassigned and off. The app was in manual mode.
2. For an offline acceptance test, limit the test in time. The trial used an automatically expiring WAN block for the tablet including existing IPv4/IPv6 connections, disabled mobile data, and a separately scheduled rollback. ADB to the tablet and SSH to the Pi remained reachable for operation. A Pi reader process with restricted socket families proves its radio path independently. [Call](README.md)
3. In the already loaded app, request exactly one change, read the confirmation and release the tablet radio connection for the Pi. Capture two consecutive status messages at the Pi. Then let the Pi reader end.
4. Reconnect the tablet, restore the original state and check with two more fresh Pi values. For evidence at the load, provide a suitable physical measuring point. This guide does not require a switching attempt on a production dehumidifier or exhaust fan system.
5. Bring tablet Bluetooth, mobile data, display timer and any temporary router rules to the intended operating state. The recorded UTC times and acknowledgments allow the cross-check in the [measurement report](MEASUREMENTS.md).

## Changing computers and controller restart

Transfer the source archive or the full Git bundle, verify SHA-256 and run the offline demo and tests. Keep your own three device IDs and any local credentials ready separately. For a new PC, ADB requires the normal authorization on the tablet. The local reading software needs neither a permanent service nor stored cloud credentials on the Pi.

With a continuously powered controller, the restart of the **reading client** was verified. A power failure at the iControl, automatic recovery of connected loads, factory reset, firmware flash and restoring a device backup are open. The exact iControl board revision, the electrical pinout and a verified original image with a recovery path are missing. Data on a different iHub Pro board is not sufficient for this. [Hardware and source status](../docs/SOURCES.md)

## Compare and reset the readers on the Pi

In the final run on 22.11.2026, the reference Pi used the two files from Git commit `bbbde6350750906a2f0b53b10c70d3fcfdbd0345`. In the project folder on your Pi, the following commands show the checksums of your sources and the installed copies.

```bash
sha256sum icontrol-ble/ble_status.py icontrol-ble/ble_sniff.py
sha256sum /opt/icontrol/ble_status.py /opt/icontrol/ble_sniff.py
```

| File | SHA-256 of the reference state |
|---|---|
| `ble_status.py` · standalone reader | `e68a01721f8f844035f59f964798c09536eeee700e5e96aa887ff45f4e2631b0` |
| `ble_sniff.py` · configuration reader for the emulator connection | `02e2cb5b0ee22c48299b6c6cb1e548d868d7a36097df92af0d744179830d1803` |

To roll back to the previous software state, you can obtain both files from the full offline Git bundle. Stop running readers and the emulator session. Run the following block in the **Git checkout on the Pi**. It first places the old files in a new directory and uses two comparisons to show which installed files would be affected.

```bash
BEFORE='afeba0ecbf582b571e59b26052b4d8aac333916c'
RUECKBAU=$(mktemp -d)
git archive --output="$RUECKBAU/leser.tar" "$BEFORE" -- icontrol-ble/ble_status.py icontrol-ble/ble_sniff.py &&
  tar -xf "$RUECKBAU/leser.tar" -C "$RUECKBAU"
diff -q /opt/icontrol/ble_status.py "$RUECKBAU/icontrol-ble/ble_status.py"
diff -q /opt/icontrol/ble_sniff.py "$RUECKBAU/icontrol-ble/ble_sniff.py"
```

A reported difference in the comparison is expected when switching to the older state. The following command overwrites the two **already existing** Python files in the described installation. For existing regular target files, `cp` retains their owner and file permissions.

```bash
sudo cp -- "$RUECKBAU/icontrol-ble/ble_status.py" "$RUECKBAU/icontrol-ble/ble_sniff.py" /opt/icontrol/
```

To switch back to the verified version, use the same steps with `BEFORE=bbbde6350750906a2f0b53b10c70d3fcfdbd0345`. Afterwards, check two fresh device messages with the direct reader. With the older reader, use the default call without the later-added switch `--events`. [Direct measurement](../docs/GETTING_STARTED.md#4-read-two-fresh-device-values)
