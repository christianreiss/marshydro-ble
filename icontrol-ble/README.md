# Command-line tools

All calls here start in the **top-level project folder**. By default, the Python programs return a JSON preview. With `--help` you get all options directly from the program. `--execute` activates exactly the described operation. [Getting started with example output](../docs/GETTING_STARTED.md)

`ble.py`, `ble_status.py`, `ble_command.py` and `ble_bridge.py` run natively on the Pi. `ble_bridge.py` is the long-running service for Home Assistant and uses `mqtt_lite.py` as its MQTT client. `ble_sniff.py` observes the radio link in the measurement setup. `app_gateway.py`, `app_light.py`, `app_climate.py`, `app_exhaust.py` and `app_outlet.py` trigger reference operations in the original app. `ble_command.py` sends encrypted commands without the vendor app: `getConfigFile` and setting a number via `setConfigField`. The procedure is confirmed on the device for both commands. The tool is tested offline and passed its acceptance test on the device on 21.12.2026. [Acceptance test](MEASUREMENTS.md#acceptance-test-of-ble_auftragpy-on-21-december-2026) [Encryption of the commands](PROTOCOL.md#54-encryption-of-the-commands) · [Acceptance criteria](../docs/STATUS.md#acceptance-test-of-the-native-client)

| Tool | Settings | Return values |
|---|---|---|
| `ble.py` | `--name` default MH-CB43, `--duration` 3–60 s, default 45, optional `--address`, primary services with `--gatt` and an address | 0 hit/preview, 3 no hit, 2 error |
| `ble_status.py` | `--address`, `--device-id`, `--adapter` default hci0, `--count` 1–100 (3), `--duration` 8–600 s (40), `--max-age` 1–120 s (15). `--system-status` for hardware, firmware and connection states, `--bus-groups` for accessory names, `--config` for an incoming configuration, `--events` for all three message types | 0 complete/preview, 2 error or timeout |
| `ble_command.py` | `--address`, `--device-id`, `--adapter` (hci0), `--duration` 8–600 s (60), key source `--key-file` or environment. Either `--config` (with `--raw` additionally the unmodified `configFile`) or `--set PATH VALUE` for a number | 0 success/preview, 2 error, timeout, rejected or unconfirmed set command |
| `ble_bridge.py` | `--config PATH` (INI file, example in `tools/icontrol-bridge.conf.example`), `--once`, `--verbose`. Without `--execute` only the JSON preview with configuration (without password) and entity list | 0 preview, end via SIGTERM/SIGINT or `--once` complete, 2 configuration error or incomplete single run |
| `ble_sniff.py` | `--address`, `--device-id`, `--adapter` (hci0), `--duration` (90 s), optional `--notify-handle` (0x002a). Start on the Pi before opening the target card in the emulator. | 0 fresh configuration / preview, 2 timeout or error |
| `app_gateway.py` | `--adb`, `--name`, `--bt-address`, `--count` 1–60 (1), `--pause` 1–60 s (4). With `--config-from-pi SSH-TARGET --device-id DEVICE_ID`, fetch a fresh configuration via the emulator. | 0 complete/preview, 2 target, view, connection or receive error |
| `app_light.py` | The same three target parameters, `--light` 1 or 2, `--state` on or off | 0 desired state confirmed in the app/preview, 2 error |
| `app_climate.py` | `--measure` for humidity or temperature, optional `--field` for day, night or deadband together with `--value` | Three global app values, unit, time and whether it was saved |
| `app_exhaust.py` | The same three target parameters, `--level` in percent, `--config-from-pi` and `--device-id`. For the timer `--start` and `--end` as `HH:MM`, for environment mode `--environment combined`, `temperature` or `humidity`. | Confirmed exhaust fan mode and percentage level with read-back over a new BLE connection |
| `app_outlet.py` | The same three target parameters and `--outlet` 1 to 4. `--state` on or off in manual mode. `--mode` manual-on, timer or cycle. `--humidity-role` humidify or dehumidify in environment mode. For mode and role, `--config-from-pi` and `--device-id` are required. | 0 state or operating mode confirmed or preview, 2 error |

## Switch an outlet in manual mode

In the official app, open your own device overview or the target dashboard. An unassigned outlet is a good choice for the first attempt. Check the printed number and select manual mode in the app. The following call applies to outlet 4. Replace display name and radio address with your data. With a real tablet, also replace the ADB ID.

```bash
python3 icontrol-ble/app_outlet.py --adb emulator-5584 --name 'YOUR_DISPLAY_NAME' \
  --bt-address 00:00:00:00:00:01 --outlet 4 --state off --dry-run
```

Replace `--dry-run` with `--execute` to operate. The tool looks for the iHub reported online on the selected dashboard, checks the four cards and the open GATT channel, and operates the switch exactly once if needed. `write_sent: false` means the app already showed the target state. `app_on` is the read-back from the app. In case of an unconfirmed change, check the state at the Pi before trying to switch again. You reach the timer, cycle and environment settings in the [emulator window](../docs/EMULATOR.md).

## Change the operating mode of an outlet

With `--mode timer` or `--mode cycle` you activate a daily program already stored on the controller. You define time windows, start times and run times in the original app. The CLI checks the program values shown in the app menu before activating, and afterwards reads back mode and programs over a freshly established BLE connection. Programs with individual weekdays remain reserved for the app.

```bash
python3 icontrol-ble/app_outlet.py --adb emulator-5584 --name 'YOUR_DISPLAY_NAME' \
  --bt-address 00:00:00:00:00:01 --outlet 4 --mode timer \
  --device-id YOUR_DEVICE_ID --config-from-pi user@my-pi --dry-run
```

`--mode manual-on` selects manual mode with the relay switched on. `--state off` then switches off in manual mode. In the verified app menu, switching from an automatic mode via the manual switch first turns the relay on. You set the two all-day humidity roles as described below. If the controller has already stored the desired operating mode, the call returns `write_sent: false`.

## Set the humidity role of an outlet

Set up the [configuration read-back via the Pi](#read-the-configuration-while-the-emulator-link-is-running). In the emulator, open the device overview or the dashboard of the controller. The example programs the free outlet 4 for a humidifier. The control uses the global day and night target and the deadband. The run time in the environment menu must be set to "Whole day".

```bash
python3 icontrol-ble/app_outlet.py --adb emulator-5584 --name 'YOUR_DISPLAY_NAME' \
  --bt-address 00:00:00:00:00:01 --outlet 4 --humidity-role humidify \
  --device-id YOUR_DEVICE_ID --config-from-pi user@my-pi --dry-run
```

For dehumidifying, choose `--humidity-role dehumidify`. With `--execute`, the tool first reads the stored settings. If the desired role is already active, it returns `write_sent: false`. After a change, it checks the combination of `modeType` and `humiAdd` on a new radio connection. This confirms the programming of the relay. The physical effect depends on the connected load. To end the automation, select manual mode and the desired state again in the individual card. [Humidity roles in the radio protocol](PROTOCOL.md#52-humidity-roles-of-an-ihub-4ac-outlet)

## Send native commands

`ble_command.py` encrypts the command itself (AES-128-CBC, frame variant 2) and writes it to `ff02` via `gatttool`. You need no vendor app and no emulator, only the Pi with an adapter and the key values. The controller allows one app connection. Close the emulator, app and other readers beforehand. [Procedure and frame](PROTOCOL.md#54-encryption-of-the-commands)

Key and IV are not part of the package. You read them from your own vendor file 4.4 into a new file that only you may read. The tool never writes the values to standard output. Alternatively, set `ICONTROL_BLE_KEY` and `ICONTROL_BLE_IV`.

```bash
python3 -I -S tools/firmware_info.py /path/to/your/MH-CB43.bin --key-file ~/.icontrol-key
```

The key file has two lines of exactly 16 ASCII characters each: key, then IV. The tool refuses a file that is readable by group or others (`chmod 600`). The preview needs no keys.

```bash
BLE='00:00:00:00:00:01'
DEVICE_ID='YOUR_DEVICE_ID'
python3 icontrol-ble/ble_command.py --address "$BLE" --device-id "$DEVICE_ID" --config --dry-run
python3 icontrol-ble/ble_command.py --address "$BLE" --device-id "$DEVICE_ID" --config \
  --key-file ~/.icontrol-key --execute
python3 icontrol-ble/ble_command.py --address "$BLE" --device-id "$DEVICE_ID" --set target.humi.targetDay 66 --dry-run
```

`--config` outputs the same view as `ble_status.py --config`. With `--raw`, the unmodified `configFile` is additionally available under `config_raw`.

`--set` replaces exactly one number. `PATH` is the dot-separated path starting at `configFile`, `VALUE` a JSON number. The tool works in four steps:

1. It reads the configuration and determines the old value. The path must already exist and contain a number, otherwise the call ends without writing.
2. If the value is already equal, it sends nothing and reports `write_sent: false`.
3. Otherwise it sends exactly one `setConfigField` and waits for `code` 200. On any other code or without a response, it aborts and never repeats the set command. Then check the device state before writing again.
4. It closes the connection, opens a new one, reads the configuration and compares the value at the path.

The output contains `path`, `desired`, `before`, `after`, `write_sent`, `code`, `confirmed` and the device times of the two read operations. `confirmed: false` ends the call with exit 2. If the set command has already been sent, the result is still printed to stdout.

The tool rejects the following inputs:

| Input | Reason |
|---|---|
| Paths under `device.dehumidifier.level` | Never write this field. The level is changed only by `mLevel`. |
| Paths through lists, such as `timePeriod.0.startTime` | The notation of list indices in the `keyPath` is unverified on the device. |
| Strings, objects, `true`/`false`, `null` as `VALUE` | This version writes numbers only. |
| Decimal number for an integer field | Integer fields stay integer. `66.0` is sent as `66`. |

With firmware 4.4, according to the image, the responses are encrypted as well. The tool decrypts variant 2 responses and leaves variant 1 unchanged. This is not verified on the device.

## Long-running service for Home Assistant

`ble_bridge.py` maintains one BLE session, publishes state, system and configuration via MQTT, and on command sets climate targets, CO₂ targets, manual levels, daytime windows, the exhaust fan strategy, as well as enabled outlets and light 1 (all accepted on the device on 21.12.2026). It uses `ble_command.py` for the commands and `mqtt_lite.py` (MQTT 3.1.1, standard library only) for the broker. The preview opens neither key nor password files and establishes no connection:

```bash
python3 icontrol-ble/ble_bridge.py --config tools/icontrol-bridge.conf.example --dry-run
```

Continuous operation runs with `--execute` under systemd. Instructions, topics, entities and security rules are in [Home Assistant over MQTT](../docs/HOMEASSISTANT.md). The bridge is tested offline and passed its acceptance test on 21.12.2026 on the device, on a real broker and on a real Home Assistant. [Acceptance test](MEASUREMENTS.md#acceptance-test-of-the-bridge-on-21-december-2026) While it is running, it occupies the controller's only BLE connection.

## Read advertising, climate and system status

```bash
BLE='00:00:00:00:00:01'
DEVICE_ID='YOUR_DEVICE_ID'
python3 icontrol-ble/ble.py --name MH-CB43 --address "$BLE" --duration 20 --gatt --execute
python3 icontrol-ble/ble_status.py --address "$BLE" --device-id "$DEVICE_ID" --count 2 --duration 45 --execute
python3 icontrol-ble/ble_status.py --address "$BLE" --device-id "$DEVICE_ID" --system-status --count 2 --duration 45 --execute
```

With `--events`, the Pi receives live values, system status and every incoming configuration response on **one** connection. This call ends after a total of 30 valid messages.

```bash
python3 icontrol-ble/ble_status.py --address "$BLE" --device-id "$DEVICE_ID" --events --count 30 --duration 180 --execute
```

Every JSON line contains the `method`. `getDevSta` delivers, among other things, the currently reported modes and relay states, `getSysSta` the system status. Only a line with `getConfigFile` contains stored settings. A successful run may contain only the first two message types. Use `--config` if you want to wait specifically for a configuration response.

Directly at the receiver, the calls above are sufficient. For reading over an already set-up SSH access, the Pi can receive the script on stdin. Replace host, address and ID in this example. The host key must already be stored as trusted. The transient systemd unit requires the corresponding administrative privilege. It restricts only its measurement process to Unix, Bluetooth and Netlink sockets.

```bash
ssh -o StrictHostKeyChecking=yes raspberrypi.example 'systemd-run --quiet --pipe --wait --collect -p "RestrictAddressFamilies=AF_UNIX AF_BLUETOOTH AF_NETLINK" -p IPAddressDeny=any python3 - --address 00:00:00:00:00:01 --device-id YOUR_DEVICE_ID --count 2 --duration 45 --execute' < icontrol-ble/ble_status.py
```

## Read the configuration while the emulator link is running

With one command on the PC you can request a fresh response from your controller. First install the two Python files on the Pi from the top-level project folder. The SSH user needs access to the BlueZ monitor. In the test, administrative SSH access with a known host key and key-based login was used.

```bash
sudo install -d /opt/icontrol
sudo install -m 0644 icontrol-ble/ble_status.py icontrol-ble/ble_sniff.py /opt/icontrol/
```

On the PC, start the [emulator with the Pi adapter](../docs/EMULATOR.md), load the device overview in the logged-in app and leave your own test AVD open. Use the display name from the app as well as the address and device ID from the [getting started guide](../docs/GETTING_STARTED.md). The hostname behind `--config-from-pi` is the SSH target of the Pi.

```bash
python3 icontrol-ble/app_gateway.py --adb emulator-5584 --name 'YOUR_DISPLAY_NAME' \
  --bt-address 00:00:00:00:00:01 --device-id YOUR_DEVICE_ID --config-from-pi user@my-pi --execute
```

The command waits until the Pi has opened its radio monitor. It releases an existing connection to the target by briefly switching Bluetooth off and on in the test AVD. It opens the matching device card and returns the JSON line received by the Pi with device time and `config`. The original app makes the request. A foreign open GATT channel or a missing response leads to an error. For an offline cold start with an empty device list, the app must first load its device overview.

On the Pi you can observe the BLE reception of the [emulator link](../docs/EMULATOR.md). Start the following call **before** the app connection is established. Then open the card of your controller on the PC. If the dashboard is already open, briefly release the radio connection in the guest, switch Bluetooth back on there and open the device card again.

```bash
python3 icontrol-ble/ble_sniff.py --address "$BLE" --device-id "$DEVICE_ID" --duration 90 --execute
```

The reader opens a BlueZ monitor on the local Pi. It assigns the new LE connection by its full address, reassembles received ATT notifications of the specified FF01 handle and checks device ID, time and checksums. Success yields one JSON line with climate targets and the recognized device and time program fields. You read the reported relay states, the active mode and the sensor values with the standalone `ble_status.py`. A Pi outside the active radio link cannot observe another receiver's GATT connection this way.

## Check the configuration

The offline example on the Pi or PC shows day target, night target and deadband under `config.target.humi` as well as the devices under `config.device`.

```bash
python3 tools/demo.py --config
```

For a response of your own that has just arrived on the subscribed channel, you can call the direct reader with `--config --count 1`. It does not request the configuration itself. The request is an encrypted command on `ff02`. If only this subscription is running, the timeout can expire without a response. [`ble_command.py`](#send-native-commands) sends the command. The normal status values are available with the default call above. [Measured configuration response and standalone Pi run](PROTOCOL.md#5-configuration-and-write-channel)

## Read and set climate targets

Open the device overview or the dashboard in the logged-in app. Set the two shell variables to the full device name and your own BLE address. The first example reads day, night and deadband. The second shows the preview for a single change.

```bash
DEVICE_NAME='FULL_DISPLAY_NAME'
BLE='00:00:00:00:00:01'
python3 icontrol-ble/app_climate.py --adb emulator-5584 --name "$DEVICE_NAME" --bt-address "$BLE" --measure temperature --execute
python3 icontrol-ble/app_climate.py --adb emulator-5584 --name "$DEVICE_NAME" --bt-address "$BLE" --measure humidity --field day --value 65 --dry-run
```

For your own chosen setting, replace `--dry-run` with `--execute`. For `--measure`, `humidity` and `temperature` are available, for `--field` the values `day`, `night` and `deadband`. The climate card must show whole percent or °C. The helper checks the selected row and both other values before saving and again in the freshly opened app view. A setting that already matches produces no set command. The independent device evidence is the response on a new radio connection. In the hardware trial, both day targets were changed. [Configuration reader on the Pi](#read-the-configuration-while-the-emulator-link-is-running)

## Set the exhaust fan by time of day and percentage level

The command sets a daily time window in the controller's local time. To do so, it selects timer mode on the separate exhaust fan card. The percentage level corresponds to the "Wind Speed" setting in the app. The timer becomes the active operating mode of the exhaust fan. To return to temperature and humidity control, use the [environment mode](#set-the-exhaust-fan-in-environment-mode).

```bash
python3 icontrol-ble/app_exhaust.py --adb emulator-5584 --name 'YOUR_DISPLAY_NAME' \
  --bt-address 00:00:00:00:00:01 --device-id YOUR_DEVICE_ID \
  --config-from-pi user@my-pi --start 08:00 --end 20:00 --level 30 --dry-run
```

Replace `--dry-run` with `--execute` to program. The original app in the emulator sends the command. The Pi checks `device.blower.modeType=1`, the time window and the percentage level `maxSpeed` on a new connection. If the timer already matches, the CLI returns `write_sent: false`. The controller reports the active speed level in the live status as `exhaust.level`. [Set up the emulator](../docs/EMULATOR.md) · [Hardware trial](MEASUREMENTS.md#exhaust-fan-timer-and-light-outlet-on-23-november-2026)

## Set the exhaust fan in environment mode

With `--environment combined`, the iControl takes over the combined control by temperature and humidity. `--environment temperature` and `--environment humidity` select the respective priority in the app. `--level` sets the stored wind level. In environment mode, the controller decides the run state based on the global climate targets.

```bash
python3 icontrol-ble/app_exhaust.py --adb emulator-5584 --name 'YOUR_DISPLAY_NAME' \
  --bt-address 00:00:00:00:00:01 --device-id YOUR_DEVICE_ID \
  --config-from-pi user@my-pi --environment humidity --level 30 --dry-run
```

The original app sends with `--execute`. A new BLE connection confirms strategy and level. `write_sent: false` indicates a configuration that already matches. [Mode codes read out](MEASUREMENTS.md#exhaust-fan-environment-strategies-on-23-november-2026)

## Dashboard and light

```bash
TABLET='KENNUNG_AUS_ADB_DEVICES'
DEVICE_NAME='FULL_DISPLAY_NAME'
BLE='00:00:00:00:00:01'
python3 icontrol-ble/app_gateway.py --adb "$TABLET" --name "$DEVICE_NAME" --bt-address "$BLE" --count 2 --execute
python3 icontrol-ble/app_light.py --adb "$TABLET" --name "$DEVICE_NAME" --bt-address "$BLE" --light 1 --state off --dry-run
```

A switching attempt of your own uses the same `app_light.py` call with `--execute`. The CLI sets the manual switch. Brightness and schedule are not set by this command. In the example, `write_sent: false` and `app_on: false` mean that the recognized dashboard already showed "off". If the response is unclear, check the state on the device or with the Pi before operating again. In the hardware trial, output 1 was tested. [Evidence](MEASUREMENTS.md)


Existing Linux calls via the former directory name `icontrol-lan/` reach the same Bluetooth tools through a symbolic link.
