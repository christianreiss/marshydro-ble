# From first start to your own measurement

A Linux machine is enough for the exercise. For the first real value you also need an activated MH-CB43 and a Linux machine with Bluetooth LE at the controller's location. In our test, the Pi could receive in the basement while the operator PC stood one floor further away. On the Pi you can work directly in the terminal. A remote operator PC can start the commands on the Pi over SSH. In both cases, the connection to the MH-CB43 runs over Bluetooth.

## 1. Open the package and get to know the output

Unpack the source archive and change into the folder containing this README. For a Git checkout, that is its top-level folder. If you received the package as a handover, first check the included checksums. [Opening the archive and Git bundle](OFFLINE.md)

```bash
python3 --version
python3 tools/demo.py
```

The first line in the JSON says `synthetic offline example` (synthetic offline example). Under `sensors.temp` you find 24.5 °C, under `outlets.O1.on` you find 1 and under `exhaust.level` you find 0. The time in the year 1970 belongs to the fixed sample clock. This is deliberately reproducible practice data. Your own device will later deliver current receive and device times.

## 2. Prepare the receiver

A Raspberry Pi 3 B+ has Bluetooth LE on board. Check the equipment of your model or use a supported Linux USB Bluetooth adapter. At first, place the receiver one to two meters away. On Raspberry Pi OS / Debian 12, BlueZ 5.66 provided the required programs. For the following steps, open a terminal **on the receiver**.

```bash
command -v python3 bluetoothctl btmon gatttool stdbuf
bluetoothctl list
bluetoothctl show
date -u
```

Five paths, a `Controller …` and `Powered: yes` show the required tools and a powered-on adapter. `date -u` should give the current universal time. On Debian, the radio programs belong to `bluez` and `stdbuf` to `coreutils`. For the tested 32-bit Pi, the matching BlueZ package is included. For other systems, add missing tools from the package repository there. Some newer BlueZ packages ship `gatttool` separately. [Unpacking BlueZ offline on the Pi](OFFLINE.md)

For the device scan, the user needs access to the HCI monitor. If the message "Bluetooth monitor exited. Check access to the local HCI monitor." appears, use an account with the appropriate permissions or run only this scan with `sudo`. On the tested Pi, Z-Wave was running at the same time via its own USB stick. The iControl reader needs a short Bluetooth process. Changing the Z-Wave service or restarting the Pi is unnecessary for this.

## 3. Assign your own controller

For a device that is already set up, open its detail page in the official app. Note down privately the full **display name** and the **serial ID/device ID**. You will determine the radio address shortly on the receiver. The three values are used in different steps.

In our first run, the tablet was running the German-language Mars Hydro app 2.2.0 with a logged-in account and the Android permission **Nearby devices**. Via **Add device → Activate device → Wi-Fi settings → Skip → Confirm** (German app labels: "Gerät hinzufügen → Gerät aktivieren → WLAN-Einstellungen → Überspringen → Bestätigen"), the Wi-Fi setup could be skipped. The app found the BLE device even though it had not been recognizable in the ordinary Android device list beforehand. Activating a factory-new device purely offline remains open so far. [Official app listing](https://play.google.com/store/apps/details?id=com.marspro.meizhi)

For the measurement, end the active app Bluetooth connection to the controller, for example by briefly switching off Bluetooth on this tablet. The Pi takes over the connection. For example, copy the source archive to the Pi via USB or home network and open the project folder there again.

```bash
python3 icontrol-ble/ble.py --name MH-CB43 --duration 30 --execute
```

Under `hits`, look for `name: MH-CB43` and `address_type: public`. The `address` given there is the BLE address. If several devices match, compare the app assignment and the physical location. If the hit list is empty, check whether the app is still holding the radio connection, whether the Pi is in range and whether exactly one local adapter is available to `ble.py`.

## 4. Read two fresh device values

Replace both example values with your own. The preview does not open a connection.

```bash
BLE='00:00:00:00:00:01'
DEVICE_ID='YOUR_DEVICE_ID'
python3 icontrol-ble/ble_status.py --address "$BLE" --device-id "$DEVICE_ID" --dry-run
python3 icontrol-ble/ble_status.py --address "$BLE" --device-id "$DEVICE_ID" --count 2 --duration 45 --execute
```

Two JSON lines are expected, with rising `device_time_unix`, current `received_utc` and, on the tested device, `mtu: 500`. `humi` means relative humidity, `vpd` vapor pressure deficit. With `echo $?` directly after the call, the shell shows the return value. With `0`, the requested number has arrived. With `2`, read the last error message. Lines already output remain usable individually. Without further hardware, you can reproduce the filters and output with the demo at any time. [Field directory](../icontrol-ble/PROTOCOL.md)

For the firmware and hardware version, you use the same identifiers. This time the reader waits for two fully reassembled system messages. On the tested controller, these contained `system.ver="3.8"` and `system.hwver="V54"`. The additional group `network` (network) reflects the interface states reported by the controller over radio.

```bash
python3 icontrol-ble/ble_status.py --address "$BLE" --device-id "$DEVICE_ID" --system-status --count 2 --duration 45 --execute
```

For accessory detection, you can replace `--system-status` with `--bus-groups` in the same call. `outlets.O1.on` holds the reported relay position, `dehumidifier` the separate status of a detected dehumidifier. The wiring shows you which outlet supplies the device. [Setting up ports and environment mode](PORT_ROLES.md)

For climate, relays, bus devices and system status together, start the event reader on the Pi. The following call ends after six fresh messages or at the time limit.

```bash
python3 icontrol-ble/ble_status.py --address "$BLE" --device-id "$DEVICE_ID" --events --count 6 --duration 60 --execute
```

Under `method` (method), `getDevSta` denotes a device message, `getSysSta` a system message. The six lines can be distributed differently across the methods. For this operation, you can place `ble_status.py` as a single file on the Pi. The reader needs the system tools from step 2. In the reference setup, a separate short call under `/opt/icontrol/status` supplies the private IDs. [Files on the reference Pi](../icontrol-ble/RECOVERY.md#compare-and-reset-the-readers-on-the-pi)

## 5. Retrieve stored targets and programs

How humid is it right now? That is in `sensors.humi` of the device message. Which value should the controller reach? That is in `config.target.humi` of a separate report. First try `python3 tools/demo.py --config`. The sample file has a daytime target of 60 %, a night target of 50 % and a deadband of ten percentage points.

For your device's settings, set up the emulator and the two readers on the Pi once. End the direct reader, start the emulator with the Pi's radio adapter and load the device overview in the app. On the **operator PC**, open a second terminal in the top-level project folder. Set your four values there. The call queries settings and leaves the programmed values in place. [Preparing emulator and Pi](EMULATOR.md) · [Installing both readers on the Pi](../icontrol-ble/README.md#read-the-configuration-while-the-emulator-link-is-running)

```bash
PI='root@mein-pi'
DEVICE_NAME='FULL_DISPLAY_NAME'
BLE='00:00:00:00:00:01'
DEVICE_ID='YOUR_DEVICE_ID'
python3 icontrol-ble/app_gateway.py --adb emulator-5584 --name "$DEVICE_NAME" --bt-address "$BLE" \
  --config-from-pi "$PI" --device-id "$DEVICE_ID" --execute
```

Success yields a JSON line with a new `device_time_unix`, `config.target` and the recognized fields under `config.device`. The app triggers the request, the Pi receives the response on the new connection setup. The similarly named switch `ble_status.py --config` on the Pi connected alone waits passively. In the reference test, this wait expired without a response. The controller sends the configuration only in response to an encrypted command. On 21 December 2026, the Pi generated this command itself in one measurement. Since then, the package contains a tool for it with `ble_command.py`. It has been accepted on the device. [Sending native commands](../icontrol-ble/README.md#send-native-commands) · [Encryption of the commands](../icontrol-ble/PROTOCOL.md#54-encryption-of-the-commands) After the emulator session ends, you can immediately read the current device values again with step 4. [Verified setting options](STATUS.md)

## 6. Operate the tablet from the PC if needed

Use the Pi for reading or the app as the BLE central. Have the other radio client release the connection in each case. For app operation on Android, open the developer options and **Wireless debugging**. Pair only your own PC using the code shown on the tablet. Replace the entries for IP and ports in the shell. The pairing port and the subsequent connection port appear in different Android views and can change. With USB debugging, you confirm the PC on the tablet and take over its ID from `adb devices -l`. [Android documentation on ADB](https://developer.android.com/tools/adb)

```bash
adb pair TABLET_IP:KOPPLUNGSPORT
adb connect TABLET_IP:VERBINDUNGSPORT
adb devices -l
```

Set `TABLET` exactly to the ID next to which `device` appears. On the tablet, open the installed German app and its device dashboard, switch Bluetooth back on and wait for the connection.

```bash
TABLET='KENNUNG_AUS_ADB_DEVICES'
DEVICE_NAME='FULL_DISPLAY_NAME'
scrcpy --serial "$TABLET"
```

The mirror window opens on the PC on which this command runs. Leave it open if needed and use a second terminal for the next command. Set `TABLET`, `DEVICE_NAME` and `BLE` there again.

```bash
python3 icontrol-ble/app_gateway.py --adb "$TABLET" --name "$DEVICE_NAME" --bt-address "$BLE" --count 2 --execute
```

`gatt_open: true` together with the matching dashboard confirms the open app radio link at the time of the reading. The interface may also show stale numbers. You get the device time from direct reading on the Pi. For the optional light command, first check the output, connected load, mode and original position. Operation and the independent cross-check are described separately. [Operating the light](../icontrol-ble/README.md) · [Recovery and cross-check](../icontrol-ble/RECOVERY.md)
