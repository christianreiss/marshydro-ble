# Home Assistant over MQTT

The bridge `ble_bridge.py` holds a persistent BLE connection to the MH-CB43 and mirrors state and configuration to MQTT. Home Assistant finds the entities through MQTT discovery. From Home Assistant you can set the climate targets, CO₂ targets, manual levels, the day times and the exhaust fan strategy, and switch enabled outlets and light 1. Since Stage 3 there are also the timer window of an outlet, the enable switches for circulation fan, humidifier and dehumidifier, the dehumidifier level, alarm and connection indicators, display names for the outlets and hiding of devices. Since Stage 4 you choose the operating mode of a switchable outlet (Manual or Timer) from Home Assistant.

**Stage 3 was partly accepted on the device on 21.12.2026.** Proven are the timer window of an outlet (start and end shifted by one minute on two outlets and set back), the rejections, outlet names, hiding, and the creation of the new entities in Home Assistant. [Acceptance test Stage 3](../icontrol-ble/MEASUREMENTS.md#acceptance-test-of-the-bridge-stage-3-on-21-december-2026) The remaining tests run against a simulated broker and a simulated `gatttool` counterpart. Unverified remains the assumption that for the bus devices (circulation fan, humidifier, dehumidifier) `mOnOff` is the on/off switch, also in the environment modes (present = on, missing = off), and that for the dehumidifier a present `mLevel` (value 1) means "High" and a missing one means "Low". The same applies to alarm code 5 ("water tank full" according to the vendor documentation, never triggered on the device). A command that has no effect on the device fails on a code other than 200 or on the read-back and then appears with `ok: false` in the topic `result`.

**Stage 4 (choosing the operating mode of an outlet) was accepted on the device on 21.12.2026.** The switch between Manual and Timer ran on two outlets without the relay switching. [Acceptance test Stage 4](../icontrol-ble/MEASUREMENTS.md#acceptance-test-of-the-bridge-stage-4-on-21-december-2026) Still open are a switch outside the time window and manual switching on an outlet that was previously in Timer.

**Status:** The bridge was accepted on 21.12.2026 on the real controller (MH-CB43, firmware 3.8), on a real Mosquitto broker and on a real Home Assistant. Since that day it has run as a systemd service on the Pi `raspberrypi.example`. Proven are service operation with the supplied unit, the 25 discovery entries, the creation of the device and 25 entities in Home Assistant, a numeric command (`humidity_day`), light 1 on and off, the rejection of an outlet that is not enabled and of a value outside the limits, and a one-time BLE drop (`gatttool` terminated): the bridge reported `offline`, rebuilt after 5 s and was `online` again after 8 s, without restarting the service. The commands came from an MQTT test client. Operation from the Home Assistant user interface has not been tested. The switch `outlet_o4` was not operated through the bridge. Switching O4 is proven only with the measurement script. Not tested are continuous operation over hours or days, behavior on broker failure on the real system, TLS, responses of firmware 4.4, and CO₂, PPFD and soil sensors. During the acceptance test a bug in the keepalive of the MQTT client was noticed. It is fixed. The tests additionally run against a simulated broker and a simulated `gatttool` counterpart. **Stage 2:** All numbers, the two day times and the exhaust fan strategy were set on the device through the bridge on 21.12.2026, read back and set back. Home Assistant then listed 39 entities. The effect of the values on the control loop was not measured. [Acceptance test Stage 2](../icontrol-ble/MEASUREMENTS.md#acceptance-test-of-the-bridge-stage-2-on-21-december-2026) · [Measurement report of the first acceptance test](../icontrol-ble/MEASUREMENTS.md#acceptance-test-of-the-bridge-on-21-december-2026) · [Native switching](../icontrol-ble/MEASUREMENTS.md#native-switching-on-21-december-2026) · [Feature status](STATUS.md) · [Feature list](FEATURES.md#14-bridge-functions-around-it-home-assistant)

## Architecture

```
MH-CB43 --BLE-- Raspberry Pi (ble_bridge.py) --MQTT-- Broker --MQTT-- Home Assistant
```

The Pi sits within radio range of the controller and runs day and night. Broker and Home Assistant can run on other machines. The bridge is a single process without threads. One `select` loop serves the pipe of `gatttool` and the MQTT socket together. The MQTT client `mqtt_lite.py` uses only the standard library (MQTT 3.1.1, QoS 0, optional TLS).

**One BLE connection.** The controller allows only one connection. As long as the bridge is running, the vendor app cannot connect. To use the app, stop the service (`sudo systemctl stop icontrol-bridge`) and start it again afterwards.

## Requirements

- Raspberry Pi with a Bluetooth adapter, Raspberry Pi OS Bookworm, Python 3.9 or newer (tested with 3.11), BlueZ with `gatttool` and GNU `stdbuf`. [BlueZ package and notes](OFFLINE.md#bluez-offline-on-the-matching-pi)
- Your own BLE address and the device ID of the controller. [Reading the first measurement](GETTING_STARTED.md#4-read-two-fresh-device-values)
- Key file with key and IV from your own vendor file. [Description](../icontrol-ble/README.md#send-native-commands)
- An MQTT broker that the Pi and Home Assistant can reach, and the MQTT integration in Home Assistant with discovery prefix `homeassistant`.

## Installation

The service runs as root. The files in `/opt/icontrol/` must therefore be owned by root and must not be writable by others.

```bash
sudo install -d -m 755 /opt/icontrol
sudo install -m 644 icontrol-ble/ble_status.py icontrol-ble/aes128.py icontrol-ble/ble_command.py \
  icontrol-ble/mqtt_lite.py icontrol-ble/ble_bridge.py /opt/icontrol/
sudo install -d -m 700 /etc/icontrol
sudo install -m 600 tools/icontrol-bridge.conf.example /etc/icontrol/bridge.conf
sudo install -m 600 /path/to/your/key-file /etc/icontrol/ble.key
sudo editor /etc/icontrol/bridge.conf
```

In `bridge.conf` you enter address, device ID, broker and password. [Example file with all options](../tools/icontrol-bridge.conf.example) You can enter a password directly or put it in a separate file with mode 600 (`password_file`). If the configuration contains a password, the service refuses to start when group or others can read the file. Comments are allowed only on lines of their own. A password may contain `;`, `#` and `%`.

Check in three steps before you enable the service:

```bash
# 1. Preview: shows the configuration without the password and the entities. Opens neither key nor connections.
sudo python3 -I -S -B /opt/icontrol/ble_bridge.py --config /etc/icontrol/bridge.conf --dry-run
# 2. One-shot run: connects, publishes state, system, configuration and discovery, then exits.
sudo python3 -I -S -B /opt/icontrol/ble_bridge.py --config /etc/icontrol/bridge.conf --execute --once
# 3. Continuous operation
sudo install -m 644 tools/icontrol-bridge.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now icontrol-bridge
journalctl -u icontrol-bridge -f
```

`--once` ends with exit 0 when state, system and configuration have arrived, otherwise with 2. The last status afterwards is `offline`, because the process exits cleanly. With `mosquitto_sub -v -t 'icontrol/#'` you can see the topics. [Service file](../tools/icontrol-bridge.service)

## Entities

All entities belong to one device "Mars Hydro iControl" (manufacturer Mars Hydro, model MH-CB43, firmware version from `getSysSta`). They are available as long as `<p>/status` is `online`. The `unique_id` is `icontrol_<device_id>_<object_id>`.

| Kind | Entities (object id: name) |
|---|---|
| `sensor` | `temperature`: Temperature (°C), `humidity`: Humidity (%), `vpd`: VPD (kPa), `exhaust_level`: Exhaust level (%), `fan_level`: Fan level, `light1_level`: Light 1 level (%), `light2_level`: Light 2 level (%) |
| `sensor`, only if the field appears in the state | `co2`: CO₂ (ppm), `ppfd`: PPFD, `soil_temperature`: Soil temperature, `soil_humidity`: Soil humidity, `soil_ec`: Soil EC, `humidifier_level`: Humidifier level, `dehumidifier_level`: Dehumidifier level. The discovery is sent as soon as the field appears for the first time. |
| `sensor`, diagnostic | `firmware`: Firmware, `ip`: IP address, `exhaust_mode_type`: Exhaust mode type (raw code) |
| `sensor`, diagnostic, only if the block appears in the state (Stage 3) | `exhaust_alarm`: Exhaust alarm, `fan_alarm`: Fan alarm, `humidifier_alarm`: Humidifier alarm, `dehumidifier_alarm`: Dehumidifier alarm: the raw code of the field `alarm` in the respective block of `getDevSta`, 0 if the field is missing. An invalid value is missing from the state. |
| `sensor`, diagnostic, class `timestamp` (Stage 3) | `last_alarm`: Last alarm: `alarmLast.epoch` as ISO 8601 time in UTC, with `id` and `devType` as attributes. What `id` and `devType` mean is unknown. Without `alarmLast` the entity does not exist. |
| `sensor`, diagnostic, from the configuration | `exhaust_mode`: Exhaust mode, `outlet_o1_mode` to `outlet_o4_mode`: Outlet O1 to O4 mode (with `outlet_names`: "Name (O1) mode"). Text: `Manual`, `Timer`, `Cycle`, for the exhaust fan `Environment`, for outlets `Environment temperature` or `Environment humidity`, otherwise `Unknown (<modeType>)`. If `modeType` is missing, the output is manual. |
| `binary_sensor` | `outlet_o1` to `outlet_o4`: Outlet O1 to O4 (only the non-switchable ones), `day_mode`: Day mode (`day_target`) |
| `binary_sensor`, class `problem` (Stage 3) | `dehumidifier_water_tank_full`: Dehumidifier water tank full: `getDevSta.dehumidifier.alarm == 5` (state field `dehumidifier_water_tank_full`, `ON`/`OFF`). The meaning of code 5 comes from the vendor documentation. |
| `binary_sensor`, class `connectivity`, diagnostic (Stage 3) | `ethernet_connected`: Ethernet connected, `wifi_connected`: WiFi connected, `cloud_connected`: Cloud connected: `eth`, `wifi` and `mqtt` from `sys.*.isConnect` in the topic `system` (`mqtt` is the controller's MQTT connection, interpreted as the cloud link). The BLE connection of the bridge itself appears as availability (`<p>/status`). |
| `number` | `temp_day`, `temp_night`, `temp_deadband`: Temperature day, night, deadband; `humidity_day`, `humidity_night`, `humidity_deadband`: Humidity day, night, deadband; `co2_day`, `co2_night`, `co2_deadband`: CO₂ day, night, deadband; `exhaust_wind_level`: Exhaust wind level; `fan_manual_level`: Fan manual level; `humidifier_manual_level`: Humidifier manual level; and, if `light_switchable = yes`, `light1_manual_level`: Light 1 manual level. A number exists only as long as its field is in the controller's configuration (see below). |
| `text` | `day_start`, `day_end`: Day start, Day end as `HH:MM` (`target.dayTime`, pattern `^([01][0-9]\|2[0-3]):[0-5][0-9]$`, length 5). Stage 3: for each outlet in `schedule_outlets`, `outlet_o3_timer_start` and `outlet_o3_timer_end` ("Outlet O3 timer start" and "end"; O3 as an example), only with exactly one active phase with `weekmask` 127 (see below). |
| `select` | `exhaust_strategy`: Exhaust strategy: `Temperature priority`, `Humidity priority`, `Temperature and humidity`. Stage 3: `dehumidifier_level_select`: Dehumidifier level select (`Low`, `High`), only with `dehumidifier` in `switchable_devices`. Stage 4: for each outlet in `switchable_outlets`, `outlet_o3_mode_select`: Outlet O3 mode select (`Manual`, `Timer`, see below). |
| `switch` | One switch `outlet_o1` to `outlet_o4` per enabled outlet (replaces the binary sensor of that outlet), and `light1`: Light 1 if `light_switchable = yes`. Stage 3: for each device in `switchable_devices` an enable switch (`fan_enable`: Fan enable, `humidifier_enable`: Humidifier enable, `dehumidifier_enable`: Dehumidifier enable), only if the device exists in the controller's configuration. It shows `mOnOff` from the configuration, not the live state. |

If the enabling in the configuration changes, the bridge overwrites the old discovery entries with empty messages on the next start.

**Entities by controller configuration.** All entities that are based on `<p>/config` (`number`, `text`, `select` and the operating mode sensors) are created by the bridge only after it has read the configuration, and only if the controller contains the field. If a field is missing (for example `device.humidifier` without a humidifier, `target.co2` or `device.fan`), there is no discovery, and the bridge clears a previously created entry with an empty message. At startup none of this applies until the first configuration has been read: the bridge then neither creates nor deletes anything. If the set of present fields changes, it sends the discovery again. A command for a missing field is rejected without writing. The day times appear only for whole minutes within the day range, otherwise they are missing from the topic and the entity is omitted. The switch of an outlet or of light 1 in Home Assistant shows the live state from `getDevSta`, not the command that was sent. The enable switches of the bus devices, in contrast, show the configuration (`mOnOff` present = `ON`), because the live state shows the control loop and not the enabling. The entities for timer, enable and dehumidifier level exist only if the option is set and the field is in the configuration. If it is missing later, the bridge clears the entry. Alarm, water tank, `last_alarm` and connection indicators are created when their field first appears in the state or system topic.

### Options in the `[devices]` section

| Option | Effect |
|---|---|
| `switchable_outlets` | Outlets that Home Assistant may switch (O1 to O4). Empty: none. Each of them also gets the operating mode selector (Manual or Timer). |
| `light_switchable` | Light 1 as a switch and manual level. Boolean, see below. |
| `schedule_outlets` | Outlets (O1 to O4) whose timer window Home Assistant may change, for example `O3` for the plant lamp. Independent of `switchable_outlets`. Empty: none. |
| `switchable_devices` | Bus devices with an enable switch: `fan`, `humidifier`, `dehumidifier`. With `dehumidifier` the Low/High selection is added. Empty: none. The exhaust fan is never switchable: in the setup it has constant power, supplies the bus and is controlled only through the level. `exhaust` in this list is a configuration error. |
| `outlet_names` | Display names of the outlets, `O1:Dehumidifier, O2:Humidifier, O3:Lamp, O4:Fan`. "Outlet O1" becomes "Dehumidifier (O1)", "Outlet O3 timer start" becomes "Lamp (O3) timer start", "Outlet O4 mode select" becomes "Fan (O4) mode select". This changes only the `name` field of the discovery. `unique_id`, discovery topics, MQTT topics and JSON field names stay, as do the names of the commands. 1 to 32 characters: letters, digits, spaces, hyphen. Empty: the previous names. |
| `hidden` | Devices without entities in Home Assistant: `fan`, `light1`, `light2`, `humidifier`, `dehumidifier`, `exhaust`. The bridge creates no sensors, numbers, switches or alarm raw codes for them and clears previously created discovery entries. The fields in `state` and `config` remain, and commands to the device are still accepted. A device in both `switchable_devices` and `hidden` is a configuration error. `hidden = light1` hides the light 1 level sensor (`light1_level`), the light 1 switch (`light1`) and the manual level (`light1_manual_level`). It cannot be combined with `light_switchable = yes`. |
| `config_interval_s` | How often the stored configuration is re-read (10 to 86400 s). |

**Booleans** (`tls`, `light_switchable`) accept `yes`/`no`, `true`/`false`, `on`/`off` and `1`/`0`, in any case. The German values `ja`/`nein` are no longer accepted.

Unknown names in these lists are a configuration error (exit 2 at startup and with `--dry-run`). Example from the setup, not a general case: the dehumidifier is attached to O1, the humidifier to O2 (both with mains supply: when the outlet was switched off, the bus device disappeared from `getDevSta` after 20 and 15 s respectively and came back 4 and 7 s after switching on), the lamp to O3, and an indoor circulation fan without a data cable to O4. The `fan` block of the controller therefore has no device there, and `hidden = fan` hides its entities.

## Topics

`<p>` stands for `prefix/device_id`, in the example `icontrol/OWN_DEVICE_ID`.

| Topic | Direction | Content |
|---|---|---|
| `<p>/status` | Bridge, retained, also Last Will | `online` as long as BLE is connected and a valid `getDevSta` arrived within the last 45 s, otherwise `offline` |
| `<p>/state` | Bridge, retained | Flat JSON on every valid `getDevSta` (about every 6 s). Missing fields are missing; there are no invented zeros. |
| `<p>/system` | Bridge, retained | Firmware, hardware, connection flags, IP and MAC, `uptime_s`. On change, otherwise at most once per minute. |
| `<p>/config` | Bridge, retained | Targets, manual levels, day window (`day_start_s` and `day_end_s` in seconds, `day_start` and `day_end` as `HH:MM`), `…_manual` flags, `exhaust_strategy` (option or `null`), `exhaust_mode`, `outlet_o1_mode` to `outlet_o4_mode`, with an enabled schedule `outlet_o3_timer_start` and `outlet_o3_timer_end` (for each outlet in `schedule_outlets`, `HH:MM`), with `switchable_devices` `fan_enable`, `humidifier_enable`, `dehumidifier_enable` (`ON`/`OFF`) and `dehumidifier_level_select` (`Low`, `High` or `null`), for each switchable outlet `outlet_o3_mode_select` (`Manual`, `Timer` or `null`), and under `raw` the unmodified `configFile`. At startup, every `config_interval_s` s and after every write command. |
| `<p>/result` | Bridge, not retained | One JSON per command with `command`, `value`, `ok`, on errors `reason`, additionally `code`, `before`, `after`, `write_sent` |
| `<p>/set/number/<key>` | Home Assistant | Integer as payload |
| `<p>/set/switch/<key>` | Home Assistant | `ON` or `OFF` (`light1`, `outlet_o1` to `outlet_o4`, `fan_enable`, `humidifier_enable`, `dehumidifier_enable`. The short forms `fan`, `humidifier`, `dehumidifier` are equally valid.) |
| `<p>/set/text/<key>` | Home Assistant | Time of day `HH:MM` (`day_start`, `day_end`, `outlet_o1_timer_start` to `outlet_o4_timer_end`) |
| `<p>/set/select/<key>` | Home Assistant | One option as text, UTF-8 (`exhaust_strategy`, `dehumidifier_level_select`, `outlet_o1_mode_select` to `outlet_o4_mode_select`) |
| `homeassistant/<component>/icontrol_<device_id>/<object_id>/config` | Bridge, retained | Discovery |

Fields in `state`: `temperature`, `humidity`, `vpd`, optionally `co2`, `ppfd`, `soil_temperature`, `soil_humidity`, `soil_ec`, `day_target`, `day_sensor` (`ON`/`OFF`), `light1_level`, `light1_on`, `light2_level`, `exhaust_level`, `exhaust_mode_type`, `fan_level`, `fan_on`, `humidifier_level`, `humidifier_mode_type`, `dehumidifier_level`, `dehumidifier_mode_type`, `outlet_o1` to `outlet_o4` (`ON`/`OFF`), `outlet_o1_mode_type` to `outlet_o4_mode_type` (only with a mode), `exhaust_alarm`, `fan_alarm`, `humidifier_alarm`, `dehumidifier_alarm` (raw code, 0 if the field is missing, only if the block is present), `dehumidifier_water_tank_full` (`ON` on code 5), `last_alarm` (ISO 8601, UTC) with `last_alarm_attributes` (`{"id":…,"devType":…}`), `device_time_unix`. If the field `on` is missing for light, exhaust fan or circulation fan and the block is present, the device counts as off.

The bridge uses only messages with its own device ID and `code` 200. Numbers must be finite and within the value range, `UTC` must be an integer. Other messages are discarded.

## Commands and safety rules

The command is the topic suffix `<kind>/<key>`, for example `number/humidity_day`.

| Command | Limits |
|---|---|
| `number/temp_day`, `number/temp_night` | 10 to 40 |
| `number/temp_deadband` | 1 to 10 |
| `number/humidity_day`, `number/humidity_night` | 20 to 95 |
| `number/humidity_deadband` | 1 to 20 |
| `number/light1_manual_level` | 10 to 100, only with `light_switchable = yes` |
| `number/co2_day`, `number/co2_night` | 300 to 2000 (ppm) |
| `number/co2_deadband` | 10 to 500 (ppm) |
| `number/exhaust_wind_level` | 25 to 100 (`device.blower.maxSpeed`) |
| `number/fan_manual_level` | 1 to 10 (`device.fan.mLevel`) |
| `number/humidifier_manual_level` | 1 to 4 (`device.humidifier.mLevel`), only with a humidifier block in the configuration |
| `text/day_start`, `text/day_end` | `HH:MM` from `00:00` to `23:59`, start and end never equal |
| `select/exhaust_strategy` | `Temperature priority` (modeType 7), `Humidity priority` (8), `Temperature and humidity` (13), only if the exhaust fan already runs in one of these strategies |
| `switch/outlet_o1` to `switch/outlet_o4` | `ON`, `OFF`, only for outlets in `switchable_outlets` |
| `switch/light1` | `ON`, `OFF`, only with `light_switchable = yes` |
| `text/outlet_o1_timer_start` to `text/outlet_o4_timer_end` | `HH:MM`, only for outlets in `schedule_outlets`, start and end never equal, only with exactly one active phase with `weekmask` 127 |
| `switch/fan_enable`, `switch/humidifier_enable`, `switch/dehumidifier_enable` | `ON`, `OFF`, only for devices in `switchable_devices` |
| `select/dehumidifier_level_select` | `Low`, `High`, only with `dehumidifier` in `switchable_devices` |
| `select/outlet_o1_mode_select` to `select/outlet_o4_mode_select` | `Manual`, `Timer`, only for outlets in `switchable_outlets`. Example: topic `icontrol/OWN_DEVICE_ID/set/select/outlet_o3_mode_select`, payload `Manual` |

- **Integers only.** `66` and `66.0` are accepted, `66.5` and `1e1` are not. The bridge rejects other values and values outside the limits without sending anything.
- **Setting a number.** The bridge reads the current configuration. If the field is missing there, it rejects without writing. If the value is the same, it sends nothing. Otherwise it sends exactly one `setConfigField` for the single field, waits for `code` 200, reads back on the same connection and compares.
- **Setting a day time.** The bridge converts `HH:MM` to seconds since midnight (`08:00` is 28800) and sends only the field `startTime` or `endTime` as a single-field command, with read-back. It rejects `24:00`, `8:00`, `08:00:30` and anything else other than `HH:MM`. If the new time equals the other day time in the configuration, it also rejects. A window across midnight (start later than end) is allowed. `result` gives `before` and `after` as `HH:MM`.
- **Changing the exhaust fan strategy.** The bridge reads the configuration and allows the change only if `device.blower.modeType` itself is 7, 8 or 13. It then sends a single `setConfigField` on `modeType` and reads back. If the exhaust fan runs manually (no `modeType`), in timer mode (1), in cycle mode (2) or in an unknown mode, it rejects with the current operating mode in the reason: a mode change is not part of the bridge. An option outside the three names is rejected without reading or writing anything. In these states `exhaust_strategy` is `null` in the configuration topic and Home Assistant shows "unknown" (the template turns `null` into the text `None`, which the MQTT select reads as unknown).
- **Switching.** The bridge reads the current configuration and copies the device's object (`device.ps4.O4` or `device.light`). If it has a field `modeType`, it rejects: the output then runs in a time program or environment mode, and a mode change is not part of the bridge. For an outlet, the rejection then states that the operating mode can first be set to Manual (see "Choosing the operating mode of an outlet"). Otherwise it sets `mOnOff` to 1 (on) or removes the field (off). All other fields remain unchanged. It then sends exactly one `setConfigField` with the whole object, checks `code` 200 and reads back.
- **Timer window of an outlet (Stage 3).** The bridge reads the fresh configuration and copies the whole object `device.ps4.O3` (O3 stands for the outlet here). There must be exactly one phase in `timePeriod` with `enabled` equal to 1, and its `weekmask` must be 127. Otherwise it rejects with a reason (no active phase, several active phases, `weekmask` not 127), writes nothing, and the entities are missing. It changes only `startTime` or `endTime` of that one phase (seconds, whole minutes). Everything else remains unchanged, including the inactive phases, `modeType` and `mOnOff`. It then sends a single `setConfigField` with `keyPath ["device","ps4","O3"]` and the whole object. An object above 400 bytes of ciphertext goes out as several frames. The read-back compares the whole object. It rejects start equal to end, as well as a time of day outside `HH:MM`. This applies regardless of the outlet's mode: if it is manual (no `modeType`), the program is only stored and inactive. The operating mode indicator of the outlet shows whether the timer is currently running.
- **Choosing the operating mode of an outlet (Stage 4).** For each outlet in `switchable_outlets` there is the selection "Outlet O3 mode select" (`outlet_o3_mode_select`) with `Manual` and `Timer`, for example for a lamp on an outlet with a timer. The state comes from the configuration: no `modeType` means `Manual`, `modeType` 1 means `Timer`, anything else (cycle, environment, unknown) is `null`, and Home Assistant shows "unknown". The diagnostic sensor `outlet_o3_mode` (outlet O3 mode) continues to show the plain text. The switch replaces the whole object `device.ps4.O3` in a single `setConfigField`. All fields not mentioned remain unchanged, including the stored program in `timePeriod`. The read-back compares the whole object. The rules:
  - To `Timer`: only if `timePeriod` is a list with at least one phase with `enabled` equal to 1, otherwise the bridge rejects ("No active schedule stored"). It sets `modeType` to 1. `mOnOff` and everything else remain as they are.
  - To `Manual`: it removes `modeType`. So that the outlet does not switch unexpectedly during the change, it takes over the current relay position from the last valid `getDevSta`: relay on means `mOnOff: 1`, relay off means the field is missing. If the live state is older than the watchdog value (`watchdog_s`) or the outlet's position is missing from it, it rejects and writes nothing.
  - The switch from cycle or environment to `Manual` goes the same way, and to `Timer` too if an active program is stored. If the desired operating mode is already set, the bridge sends nothing (`write_sent: false`).
  - It rejects an outlet that is not enabled and any other option, without reading or writing anything.
  - In Timer, the controller determines the position of the outlet. The outlet switch (`switch`) continues to reject there. For manual operation you first set the operating mode to `Manual`, after which the switch works. Back on `Timer`, the stored program applies again. The position the outlet is in at the change to `Manual` counts there as the manual position.
  - Proven on the device is that the vendor app changes the operating mode by rewriting the whole object and that inactive programs remain stored. That the firmware accepts the change by the bridge in the same way has not been verified in acceptance testing.
- **Switching bus devices (Stage 3, unverified assumption).** The bridge copies the object `device.fan`, `device.humidifier` or `device.dehumidifier`, sets `mOnOff` to 1 or removes the field, and leaves all other fields unchanged. Unlike with outlets and light, a set `modeType` is not a reason to reject. The switch in Home Assistant follows the configuration (`mOnOff` present = `ON`). Whether the firmware treats `mOnOff` as an on/off switch for these devices also in the environment modes has not been verified on the device.
- **Dehumidifier level (Stage 3, unverified assumption).** `High` sets `mLevel` to 1 in the object `device.dehumidifier`, `Low` removes the field. If another value is there, the bridge rejects and Home Assistant shows "unknown".
- **Never retry.** On `code` other than 200, without acknowledgement or on a connection drop, the bridge does not send the write command a second time. The result reports `ok: false` with a reason. Check the device state before you write again.
- **One after another.** Write commands run one at a time, at least 1 s apart. At most ten commands wait.
- **Discard without BLE.** As long as there is no BLE connection, the bridge discards commands and reports that in the result. It buffers nothing. Commands older than 60 s also expire.
- **Retained commands do not count.** The bridge ignores a retained message under `<p>/set/#`, so that an old command does not run again after a restart. Publish commands without retain.
- **Ignore the unknown.** Unknown topics, keys and unreadable payloads are logged and ignored.
- **Iron rule.** The bridge never writes `device.dehumidifier.level`. When replacing the object `device.dehumidifier`, an existing `level` stays unchanged, and one is never added. A test covers this, and a guard in the bridge rejects any change to `level`.
- **The exhaust fan is never switchable.** `switch/exhaust` and `switch/exhaust_enable` are unknown commands and are only logged. The bridge controls its level through `number/exhaust_wind_level`.

Example:

```bash
mosquitto_pub -t icontrol/OWN_DEVICE_ID/set/number/humidity_day -m 66
mosquitto_pub -t icontrol/OWN_DEVICE_ID/set/switch/outlet_o4 -m OFF
mosquitto_pub -t icontrol/OWN_DEVICE_ID/set/text/day_start -m 07:30
mosquitto_pub -t icontrol/OWN_DEVICE_ID/set/select/exhaust_strategy -m 'Temperature and humidity'
mosquitto_pub -t icontrol/OWN_DEVICE_ID/set/text/outlet_o3_timer_start -m 07:30
mosquitto_pub -t icontrol/OWN_DEVICE_ID/set/switch/dehumidifier_enable -m OFF
mosquitto_pub -t icontrol/OWN_DEVICE_ID/set/select/dehumidifier_level_select -m High
mosquitto_sub -v -t icontrol/OWN_DEVICE_ID/result
```

## Operation

- **Recovery.** If no valid `getDevSta` arrives for 45 s or `gatttool` dies, the bridge ends the BLE session and rebuilds it. The wait grows from 5 s to at most 60 s and resets after the first valid `getDevSta`. BLE errors never end the process. Only a configuration error at startup ends it, with exit 2.
- **MQTT loss.** The bridge reconnects with a growing wait. Afterwards it sends status, discovery and the last state, system and configuration again. The BLE side keeps running during the outage.
- **Shutdown.** `SIGTERM` and `SIGINT` publish `offline`, disconnect MQTT cleanly and terminate `gatttool`.
- **Logs.** The bridge writes to stderr, i.e. into the journal. It reports state changes, commands and errors, not every message. Key and password never appear in the log. With `--verbose` more messages are added.
- **Time values.** Watchdog time, wait times and write interval can be changed in the `[advanced]` section. The defaults are the operating values.
- **TLS.** With `tls = yes` the bridge verifies the broker's certificate against the system's certificate authorities or against `tls_ca`. The test for this runs only with a simulated context. The acceptance test on the device ran without TLS (port 1883); against a real TLS broker it has not been verified.

## Troubleshooting

| Observation | Possible cause and step |
|---|---|
| Service does not start, exit 2 | Configuration error, shown in the journal. Set the permissions of `bridge.conf` (with password), password file and key file to 600. |
| `status` stays `offline` | No BLE connection. App or another reader occupies the controller, wrong address or device ID, adapter not free. Cross-check with `ble_status.py`. |
| "No valid getDevSta for … s" several times | Radio link unstable or wrong device ID. Check distance and adapter. |
| Entities are missing in Home Assistant | Discovery prefix is wrong, MQTT integration not active or broker discards retained messages. `mosquitto_sub -v -t 'homeassistant/#'` shows the entries. |
| Switch jumps back | The controller rejected the command or the outlet is not running in manual mode. `<p>/result` gives the reason. |
| `result` reports "Not in manual mode (modeType set)" | The output runs in a program. For an outlet, first choose the operating mode `Manual` (selection `outlet_o3_mode_select`). For light 1, change the mode in the app, with the bridge stopped. |
| `result` reports "No active schedule stored" or "No fresh live state of the outlet" | The change to `Timer` needs a phase with `enabled` 1 in `timePeriod`; you create the program in the app. The change to `Manual` needs a fresh `getDevSta` with the outlet's position. Send again after the BLE connection has been rebuilt. |
| Command discarded | BLE was not connected. Send again after the rebuild. |
| `result` reports "Current operating mode is …" | The exhaust fan runs manually, in timer or in cycle mode. The strategy can be changed only if it already runs in an environment strategy. Change the mode in the app, with the bridge stopped. |
| The timer texts of an outlet are missing, the command is rejected | The outlet is not in `schedule_outlets`, or its timer has no or more than one active phase or a `weekmask` other than 127. `result` gives the reason, `raw` in the topic `config` shows `timePeriod`. |
| An enable switch or the dehumidifier level is missing | The device is not in `switchable_devices`, is in `hidden`, or `device.fan`, `device.humidifier`, `device.dehumidifier` is missing from the configuration. |
| An entity is missing, but the fields are in the state topic | The device is in `hidden`. |
| A number, day time or selection is missing in Home Assistant | The controller does not have the field in its configuration (for example without a humidifier). Check with `mosquitto_sub -v -t 'icontrol/#'` in the topic `config` under `raw`. |

## Upgrading from the German version

On 2026-12-21 the project switched to English as a hard cut, with no aliases: command-line flags and choice values, config keys and values, MQTT topics, JSON keys, Home Assistant entity names and object ids, and messages all changed. An existing installation needs these steps.

1. **Service unit.** The `ExecStart` flags changed. Install the current [service file](../tools/icontrol-bridge.service) or edit your copy so that it reads `ble_bridge.py --config /etc/icontrol/bridge.conf --execute` (was `--konfig ... --ausfuehren`), then run `sudo systemctl daemon-reload`.
2. **`bridge.conf`.** Rename the sections and keys as in the table. Booleans are now `yes`/`no` (also `true`/`false`, `on`/`off`, `1`/`0`); `ja`/`nein` are rejected. In `hidden` and `switchable_devices` the device names are now `exhaust`, `fan`, `humidifier`, `dehumidifier`, `light2` (was `abluft`, `ventilator`, `befeuchter`, `entfeuchter`, `licht2`). The sample password file path is now `/etc/icontrol/mqtt.password`.
3. **MQTT topics.** `<p>/zustand` is now `<p>/state`, `<p>/konfiguration` is `<p>/config`, `<p>/ergebnis` is `<p>/result`, and commands go to `<p>/set/<kind>/<key>` (was `<p>/setze/...`) with the kinds `number`, `switch`, `text`, `select` (was `zahl`, `schalter`, `text`, `auswahl`). `status` and `system` are unchanged. The JSON keys and the keys in the command names changed as well, see [Topics](#topics). Adjust your automations and dashboards.
4. **New entities.** The `unique_id` is built from the object id, so Home Assistant creates new entities and keeps the old ones as unavailable. Delete the old device entities in Home Assistant. Statistics history of the old entities does not carry over, and entity ids used in dashboards and automations change (for example `sensor.mars_hydro_icontrol_luftfeuchte` becomes `sensor.mars_hydro_icontrol_humidity`).
5. **Old discovery topics.** The new bridge does not clear the retained German discovery topics. Clear each one once with an empty retained message to `homeassistant/<component>/icontrol_<id>/<old_object_id>/config`, for example:

   ```bash
   mosquitto_pub -r -n -t homeassistant/sensor/icontrol_YOUR_DEVICE_ID/feuchte/config
   mosquitto_pub -r -n -t homeassistant/number/icontrol_YOUR_DEVICE_ID/temp_tag/config
   ```

   `mosquitto_sub -v -t 'homeassistant/+/icontrol_YOUR_DEVICE_ID/#' --retained-only` lists what is left. Clear only the old object ids from the second table below. Ids that did not change (`vpd`, `co2`, `ppfd`, `firmware`, `ip`) must stay, because the new bridge uses them.

| Old config key (section) | New |
|---|---|
| `[geraete]` | `[devices]` |
| `[erweitert]` | `[advanced]` |
| `serie` | `device_id` |
| `adresse` | `address` |
| `schluesseldatei` | `key_file` |
| `benutzer` | `username` |
| `passwort` | `password` |
| `passwortdatei` | `password_file` |
| `praefix` | `prefix` |
| `discovery_praefix` | `discovery_prefix` |
| `schaltbare_dosen` | `switchable_outlets` |
| `licht_schaltbar` | `light_switchable` |
| `konfiguration_alle_s` | `config_interval_s` |
| `zeitplan_dosen` | `schedule_outlets` |
| `schaltbare_geraete` | `switchable_devices` |
| `dosen_namen` | `outlet_names` |
| `ausgeblendet` | `hidden` |
| `wachhund_s` | `watchdog_s` |
| `schreibabstand_s` | `write_interval_s` |
| `einmal_limit_s` | `once_limit_s` |

Unchanged keys: `host`, `port`, `tls`, `tls_ca`, `client_id`, `adapter`, `backoff_min_s`, `backoff_max_s` and the other `mqtt_*` timing keys.

| Old object id (discovery) | New |
|---|---|
| `temperatur`, `feuchte` | `temperature`, `humidity` |
| `abluft_stufe`, `ventilator_stufe`, `licht1_stufe`, `licht2_stufe` | `exhaust_level`, `fan_level`, `light1_level`, `light2_level` |
| `boden_temperatur`, `boden_feuchte`, `boden_ec` | `soil_temperature`, `soil_humidity`, `soil_ec` |
| `befeuchter_stufe`, `entfeuchter_stufe` | `humidifier_level`, `dehumidifier_level` |
| `abluft_alarm`, `ventilator_alarm`, `befeuchter_alarm`, `entfeuchter_alarm`, `letzter_alarm` | `exhaust_alarm`, `fan_alarm`, `humidifier_alarm`, `dehumidifier_alarm`, `last_alarm` |
| `abluft_modus`, `abluft_betriebsart` | `exhaust_mode_type`, `exhaust_mode` |
| `dose_o1` to `dose_o4` | `outlet_o1` to `outlet_o4` |
| `dose_oN_betriebsart`, `dose_oN_betriebsart_soll` | `outlet_oN_mode`, `outlet_oN_mode_select` |
| `dose_oN_timer_beginn`, `dose_oN_timer_ende` | `outlet_oN_timer_start`, `outlet_oN_timer_end` |
| `tagbetrieb` | `day_mode` |
| `entfeuchter_wasserbehaelter_voll` | `dehumidifier_water_tank_full` |
| `ethernet_verbunden`, `wlan_verbunden`, `cloud_verbunden` | `ethernet_connected`, `wifi_connected`, `cloud_connected` |
| `temp_tag`, `temp_nacht`, `temp_totzone` | `temp_day`, `temp_night`, `temp_deadband` |
| `feuchte_tag`, `feuchte_nacht`, `feuchte_totzone` | `humidity_day`, `humidity_night`, `humidity_deadband` |
| `co2_tag`, `co2_nacht`, `co2_totzone` | `co2_day`, `co2_night`, `co2_deadband` |
| `licht1_handstufe`, `abluft_windstufe`, `ventilator_handstufe`, `befeuchter_handstufe` | `light1_manual_level`, `exhaust_wind_level`, `fan_manual_level`, `humidifier_manual_level` |
| `tag_beginn`, `tag_ende` | `day_start`, `day_end` |
| `abluft_strategie` | `exhaust_strategy` |
| `licht1` | `light1` |
| `ventilator_freigabe`, `befeuchter_freigabe`, `entfeuchter_freigabe` | `fan_enable`, `humidifier_enable`, `dehumidifier_enable` |
| `entfeuchter_stufe_soll` | `dehumidifier_level_select` |

Unchanged object ids: `vpd`, `co2`, `ppfd`, `firmware`, `ip`. Select options and mode texts are English now: `Manual`, `Timer`, `Cycle`, `Low`, `High`, `Temperature priority`, `Humidity priority`, `Temperature and humidity` (was `Manuell`, `Zyklus`, `Niedrig`, `Hoch`, `Temperatur-Priorität`, `Feuchte-Priorität`, `Temperatur und Feuchte`).

## Not covered

For outlets the bridge switches only between Manual and Timer (Stage 4), otherwise no modes (cycle, environment, modes of exhaust fan and light), and it changes no time programs (`timePeriod`, `cycleTime`, environment roles). It switches only between the three environment strategies of the exhaust fan, and only from within one of them. For circulation fan, humidifier and dehumidifier it sets the manual levels and (Stage 3, with enabling in `switchable_devices`) the enable `mOnOff`, and for the dehumidifier additionally Low/High through `mLevel`. For the timer of an outlet it changes only the start and end of the one active phase. It does not create or activate phases or change weekmasks and cycles. Light 2, alarm limits, calibration, system settings and an alarm history are likewise missing. The alarms appear only as a raw code and as `last_alarm`. A selection for the remaining modes and a fan entity are on the [feature list](FEATURES.md). The bridge does not set the device time (`setTimeSync`).
