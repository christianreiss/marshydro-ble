# Feature list of the stock firmware and app (checklist for the BLE bridge)

**Ticking off:** Every function has two checkboxes. *Implemented* = code present in the bridge and tested (offline tests). *Verified* = confirmed on a real MH-CB43 (for write commands: code 200 from the controller plus read-back on a fresh connection, and for an effect additionally the live state). Ticked are the read paths, the native `getConfigFile`, the native `setConfigField` (single field and whole actuator object) and the parts of the bridge that were tested on 21.12.2026 on the device, the broker and Home Assistant ([Acceptance test of the bridge](../icontrol-ble/MEASUREMENTS.md#acceptance-test-of-the-bridge-on-21-december-2026)). Where only part of an entry is proven, "Verified" stays open and the text names the proven part.

**Tool `ble_command.py`:** It sends both commands from the package ([Description](../icontrol-ble/README.md#send-native-commands)). The commands themselves are confirmed on the device. The tool is tested offline against a simulated counterpart and was accepted on the device on 21.12.2026 ([Acceptance test](../icontrol-ble/MEASUREMENTS.md#acceptance-test-of-ble_commandpy-on-21-december-2026)).

Status 21.12.2026. Device: MH-CB43, firmware 3.8. App: Mars Hydro 2.2.0.
Sources: [Feature status](STATUS.md), [Protocol](../icontrol-ble/PROTOCOL.md), [Port roles](PORT_ROLES.md), [Firmware analysis 4.4](FIRMWARE_ANALYSIS.md) and the MQTT API reference from iClint/MarsHydroAPIDocs.

**Legend of the evidence abbreviations (`L`/`S`/`N`/`?`/`—`):** `L` = reading proven on the device · `S` = writing through the app proven on the device (read-back) · `N` = written natively from the Pi and proven · `?` = present according to the vendor documentation or firmware image, not tested on the own device · `—` = cannot be tested on the setup (hardware missing).
Proven natively so far are `getConfigFile`, two `setConfigField` on single fields (inactive `cycleTime.closeDur` on O4 and the active humidity day target `target.humi.targetDay`) and, since 21.12.2026, switching through `setConfigField` with the whole actuator object: light 1 on and off (`keyPath ["device","light"]`) as well as outlet O4 off and on (`keyPath ["device","ps4","O4"]`), each with code 200 and a matching live state in `getDevSta` ([Measurement](../icontrol-ble/MEASUREMENTS.md#native-switching-on-21-december-2026)). Manual on means `mOnOff: 1`, manual off means: the field `mOnOff` is missing. Mode changes, exhaust fan and time programs are still open natively. Every write command needs its own proof (code 200 + read-back on a fresh connection). The bridge for Home Assistant (`ble_bridge.py`) uses these commands. It is tested offline and ran on 21.12.2026 as a service on the Pi with a real broker and a real Home Assistant. Tested are service operation, discovery with 25 entities in Home Assistant, `humidity_day` (65→66→65) and light 1 on and off over MQTT, the rejection of an outlet that is not enabled and of a value outside the limits, and a BLE drop with recovery ([Measurement report](../icontrol-ble/MEASUREMENTS.md#acceptance-test-of-the-bridge-on-21-december-2026)). Not written through the bridge were `temp_day`, `temp_night`, `temp_deadband`, `humidity_night`, `humidity_deadband`, `light1_manual_level` and the switch `outlet_o4`. Operation from the Home Assistant user interface, broker failure, continuous operation and TLS have not been tested. The bridge extension "Stage 2" (CO₂ targets, exhaust fan wind level, manual levels of circulation fan and humidifier, day times as text, exhaust fan strategy as a selection, operating mode sensors) was accepted on the device on 21.12.2026 ([Acceptance test Stage 2](../icontrol-ble/MEASUREMENTS.md#acceptance-test-of-the-bridge-stage-2-on-21-december-2026)): all numbers, both day times and the exhaust fan strategy were set through the bridge, read back and set back. The bridge extension "Stage 3" (timer window of an outlet, on/off of the bus devices circulation fan, humidifier and dehumidifier, dehumidifier level, alarm and connection indicators, display names of the outlets, hiding of devices) is tested only offline against the simulators. There "Implemented" is ticked, "Verified" stays open until the acceptance test on the device has been done. The assumption that `mOnOff` and `mLevel` act on the bus devices as described is unverified. The bridge extension "Stage 4" (choosing the operating mode of a switchable outlet between Manual and Timer) is likewise tested only offline against the simulators: "Implemented" only where it applies, "Verified" stays open. The measurement of the native switching operations is in the [Measurement report](../icontrol-ble/MEASUREMENTS.md#native-switching-on-21-december-2026).

## 0. Transport and protocol (foundation)

- GATT connection, MTU 517, subscribe to notify on `ff01` (`L`)
  - [x] Implemented
  - [x] Verified
- Frame `aa aa`, CRC-16/MODBUS, fragments up to 400 bytes (`L`, `N`)
  - [x] Implemented
  - [x] Verified
- AES-128-CBC/PKCS#7 for commands to `ff02`, variant 2 (`N`: proven on the device with `getConfigFile` and `setConfigField`, including a command over two write frames with more than 400 bytes of ciphertext (O4 on 21.12.2026), which the controller reassembled. In the package: `ble_command.py` with `aes128.py`, tested offline)
  - [x] Implemented
  - [x] Verified
- Decrypt responses of firmware 4.4 (encrypted according to the firmware image, untested on the device; `ble_command.py` decrypts variant 2, tested offline)
  - [x] Implemented
  - [ ] Verified
- Connection setup like the app: `setTimeSync` (code 200 observed), then `getDevSta`/`getSysSta`/`getConfigFile`
  - [ ] Implemented
  - [ ] Verified
- `getDevSta` (spontaneously every ~6 s) · `getSysSta` (spontaneously every ~10 s) · `getConfigFile` (on request)
  - [x] Implemented
  - [x] Verified
- Send `setConfigField` natively: `params.pid`, `params.keyPath` down to the single field (proven on 21.12.2026: `O4.cycleTime.closeDur` 12→13, code 200, read-back, set back; commit 41a9dd6). The whole actuator object (which is also how the vendor app switches) is proven natively on 21.12.2026 for light 1 and O4, other actuators and fields are open. In the package: `ble_command.py --set PATH VALUE` for single numbers, paths without lists, tested offline and accepted on the device (humidity day target 65→66→65)
  - [x] Implemented
  - [x] Verified
- Read-back after every write: `getConfigFile` on a fresh connection + `getDevSta` for the live state (`ble_command.py --set` reads back only `getConfigFile` on a new connection, so still open)
  - [ ] Implemented
  - [ ] Verified
- Error handling: code ≠ 200, timeout, abort on out-of-range value (vendor warning: invalid values corrupt the configuration). `ble_command.py` handles code ≠ 200, timeout and mismatching read-back without retry. `ble_bridge.py` additionally checks fixed value ranges for its seven numeric fields, rejects non-integers and never retries (tested offline). Proven on the device are the rejection of `temp_day` = 99 ("value outside 10 to 40") and of the non-enabled outlet O3 without a write command. Code ≠ 200, timeout and connection drop during writing were not triggered on the device, so "Verified" stays open
  - [x] Implemented
  - [ ] Verified
- Protection: before every write, read the current configuration and keep it in memory (rollback), no files as backup (`ble_command.py` reads the old value and prints it, an automatic rollback is missing, so still open)
  - [ ] Implemented
  - [ ] Verified
- Serialization: only one writer at a time (the controller allows one app connection). `ble_bridge.py` holds the one connection and runs write commands strictly one after another with a 1 s minimum interval (tested offline. On the device the commands of the acceptance test ran one after another; simultaneous commands and the minimum interval were not specifically tested)
  - [x] Implemented
  - [ ] Verified

## 1. Sensors and live status (`getDevSta`, read only)

- Temperature °C (`sensor.temp`)
  - [x] Implemented
  - [x] Verified
- Relative humidity % (`sensor.humi`)
  - [x] Implemented
  - [x] Verified
- VPD kPa (`sensor.vpd`)
  - [x] Implemented
  - [x] Verified
- CO₂ ppm (`sensor.co2`, decoder synthetic, no sensor on the setup) `—`
  - [x] Implemented
  - [ ] Verified
- PPFD (`sensor.ppfd`) `—`
  - [x] Implemented
  - [ ] Verified
- Soil sensors: `tempSoil`, `humiSoil`, `ECSoil` `—`
  - [x] Implemented
  - [ ] Verified
- Day/night flags `isDayEnvTarget`, `isDaySensor`
  - [x] Implemented
  - [x] Verified
- `alarmLast` (content/meaning open; `ble_bridge.py` shows `epoch` as the timestamp sensor `letzter_alarm` with `id` and `devType` as attributes, tested offline, the meaning of `id` and `devType` remains unknown)
  - [x] Implemented
  - [x] Verified
- State per actuator: `light`, `light2`, `blower`, `fan`, `ps4.O1–O4`, `ps4.psmode`
  - [x] Implemented
  - [x] Verified
- `ps10` (10-slot power strip, present in the firmware image) `—`
  - [ ] Implemented
  - [ ] Verified
- `humidifier` / `dehumidifier` block (dehumidifier observed, humidifier `—`). `ble_bridge.py` evaluates the field `alarm` of the blocks `blower`, `fan`, `humidifier`, `dehumidifier` as a raw-code diagnostic sensor, and for the dehumidifier additionally `alarm == 5` as `dehumidifier_water_tank_full` (tested offline, an alarm was never triggered on the device)
  - [x] Implemented
  - [ ] Verified

## 2. System status (`getSysSta`, read only)

- Firmware version, `hwcode`, `hwver`, `buildTime`
  - [x] Implemented
  - [x] Verified
- Connection flags `eth`, `wifi`, `mqtt`, `bluetooth` (`isConnect`) including IP/MAC (`ble_bridge.py` shows `eth`, `wifi` and `mqtt` since Stage 3 as diagnostic binary sensors `ethernet_connected`, `wifi_connected`, `cloud_connected`, tested offline)
  - [x] Implemented
  - [x] Verified
- Runtime/uptime, Wi-Fi details (present according to the documentation, not evaluated)
  - [ ] Implemented
  - [ ] Verified

## 3. Climate control (`configFile.target`)

- Day start/night start `dayTime.startTime/endTime` (seconds since 00:00) (`L`)
  - [x] Implemented
  - [x] Verified
- Write day/night times `?` (`ble_bridge.py`: text entities `day_start`, `day_end` as `HH:MM`, single-field command on `startTime`/`endTime` in seconds, whole minutes only, start equal to end rejected; on 21.12.2026 set through the bridge on the device, read back and set back: 08:00→08:01→08:00 and 20:00→20:01→20:00)
  - [x] Implemented
  - [x] Verified
- Temperature: `targetDay`, `targetNight`, `deadband` (`L`, day `S`)
  - [x] Implemented
  - [x] Verified
- Write temperature night target and deadband `?` (`ble_bridge.py`: `temp_night` 10–40, `temp_deadband` 1–10, tested offline, on 21.12.2026 set through the bridge on the device, read back and set back)
  - [x] Implemented
  - [x] Verified
- Humidity: `targetDay`, `targetNight`, `deadband` (`L`, day `S` and `N`: on 21.12.2026 natively 65→66→65 with read-back, likewise through the bridge via MQTT `set/number/humidity_day` with `before`, `after` and code 200)
  - [x] Implemented
  - [x] Verified
- Write humidity night target and deadband `?` (`ble_bridge.py`: `humidity_night` 20–95, `humidity_deadband` 1–20, tested offline, on 21.12.2026 set through the bridge on the device, read back and set back)
  - [x] Implemented
  - [x] Verified
- CO₂: `targetDay`, `targetNight`, `deadband` (`L`, set back) `—` (`ble_bridge.py`: `co2_day`, `co2_night` 300–2000 ppm, `co2_deadband` 10–500 ppm as numbers, on 21.12.2026 set through the bridge on the device, read back and set back, without effect since the setup has no CO₂ sensor)
  - [x] Implemented
  - [x] Verified
- Represent derived thresholds (start humidifying/dehumidifying = target ∓ deadband) correctly
  - [ ] Implemented
  - [ ] Verified

## 4. Alarms and calibration (`configFile.alarm` / `calibration`)

- Read alarm limits: `temp`, `humi`, `vpd`, `co2`, `tempSoil`, `humiSoil`, `ECSoil` (each min/max), `ppfd` (max only); the app showed temp 16/32 °C, humidity 40/90 % (`L` via app)
  - [ ] Implemented
  - [ ] Verified
- Write alarm limits `?`
  - [ ] Implemented
  - [ ] Verified
- Alarm messages/history (`notice_msg/queryMessageList` is cloud, not BLE) · triggering never observed
  - [ ] Implemented
  - [ ] Verified
- Humidity calibration (`calibration.humi`, additive offset) read/write `?`
  - [ ] Implemented
  - [ ] Verified
- Further calibration values (temperature etc.): check in the app
  - [ ] Implemented
  - [ ] Verified

## 5. Outlets iHub-4AC (`device.ps4.O1–O4`)

For each outlet O1…O4:

- Read relay position (`ps4.On.on`)
  - [x] Implemented
  - [x] Verified
- Write manual on/off (`mOnOff`) · app `S` on O3/O4; natively `N` proven on O4 on 21.12.2026 (off: field `mOnOff` missing, on: `mOnOff: 1`, whole object, code 200, `getDevSta.data.ps4.O4.on` 0 or 1, configuration without or with `mOnOff`). The proof comes from the measurement script; O4 was off for about 21 s. `ble_bridge.py` switches enabled outlets in manual mode (tested offline). The switch `outlet_o4` was not operated through the bridge on the device. An effect on a load on O4 was not observed
  - [x] Implemented
  - [x] Verified
- Read mode (`modeType`: missing = manual, 1 timer, 2 cycle, 3 environment, 4 humidity)
  - [x] Implemented
  - [x] Verified
- Timer mode: up to 5 `timePeriod[]` (`enabled`, `startTime`, `endTime`, `weekmask`) (`S`). Since Stage 3, `ble_bridge.py` changes only start and end of the one active phase (option `schedule_outlets`, texts `outlet_o3_timer_start` and `outlet_o3_timer_end`, only with exactly one active phase with `weekmask` 127, whole outlet object in one `setConfigField`, tested offline, not tested on the device). Creating phases, activating them or changing the weekmask is missing, hence not ticked
  - [ ] Implemented
  - [ ] Verified
- Cycle mode: `cycleTime` (`openDur`, `closeDur`, `times`, `startTime`, `weekmask`) (`S`)
  - [ ] Implemented
  - [ ] Verified
- Environment mode: role temperature raise/lower (`modeType=3`, `heatingSoil` settings), CO₂ role (`S` only "raise temp"; rest open)
  - [ ] Implemented
  - [ ] Verified
- Humidity mode: humidify `humiAdd=1`, dehumidify `humiAdd=2`, `modeType=4` (`S`)
  - [ ] Implemented
  - [ ] Verified
- Weekmask (`weekmask`, 127 = daily) for all time modes (the bridge only reads it: a timer window can be changed only if the active phase has 127)
  - [ ] Implemented
  - [ ] Verified
- Mode change without data loss (inactive programs stay stored, `modeType` is missing for manual). Since Stage 4, `ble_bridge.py` switches an enabled outlet between Manual and Timer (selection `outlet_o3_mode_select`, whole outlet object in one `setConfigField`, `timePeriod` and remaining fields unchanged; to Timer only with an active phase, to Manual with the relay position from the live state as `mOnOff`; also from cycle and environment; tested offline, not tested on the device). Cycle and environment as a target are missing, hence not ticked
  - [ ] Implemented
  - [ ] Verified
- Verify all four outlets individually (O1–O3 have loads attached, test with care)
  - [ ] Implemented
  - [ ] Verified
- Second power strip/`ps10` `—`
  - [ ] Implemented
  - [ ] Verified

## 6. Light (`device.light`, `device.light2`)

- Live state `on`, `level`, `modeType`
  - [x] Implemented
  - [x] Verified
- Manual on/off light 1: `mOnOff` with `mLevel` 10 (`S` on/off level 0↔10 via dashboard; natively `N` proven on 21.12.2026: light 1 on with `{"mLevel":10,"mOnOff":1}` resulted in `getDevSta.data.light` = `{"on":1,"level":10}`, without `mOnOff` `{"level":0}`, each with code 200). Through the bridge on the same day via MQTT `set/switch/light1`: ON resulted in `light1_on=ON` and `light1_level=10`, OFF resulted in `OFF` and level 0, each after about one second and with code 200. Light output 1 was unoccupied, no light effect was observed
  - [x] Implemented
  - [x] Verified
- Manual: free level `mLevel` 10–100. `ble_bridge.py` sets `mLevel` 10–100 through `light1_manual_level` (tested offline). On 21.12.2026 saved and read back through the bridge: `light1_manual_level` 10→20→10 with the light switched off. In the live state only levels 10 and 0 are proven
  - [x] Implemented
  - [x] Verified
- Timer·dimming mode (`modeType=1`): `timePeriod[]` with `enabled`, `startTime`, `endTime`, `weekmask`, `brightness`, `fadeTime`
  - [ ] Implemented
  - [ ] Verified
- Timer·PPFD mode (`modeType=12`): `ppfdPeriod[]`, `ppfdMinBrightness`/`ppfdMaxBrightness` (10/100)
  - [ ] Implemented
  - [ ] Verified
- Overtemperature protection: `darkTemp` (dim), `offTemp` (switch off); omit = off
  - [ ] Implemented
  - [ ] Verified
- Both channels separately (`light`, `light2`) · currently unoccupied `—`
  - [ ] Implemented
  - [ ] Verified
- Supply relay of the lamp (O3) separate from the control channel
  - [ ] Implemented
  - [ ] Verified

## 7. Exhaust fan (`device.blower`)

- Live state (`on`, `level`, `modeType`)
  - [x] Implemented
  - [x] Verified
- Manual: `mOnOff`, `mLevel` 25–100 %
  - [ ] Implemented
  - [ ] Verified
- Timer mode (`modeType=1`): time window + level (`maxSpeed`) (`S`)
  - [ ] Implemented
  - [ ] Verified
- Cycle mode (`modeType=2`)
  - [ ] Implemented
  - [ ] Verified
- Environment modes: 7 temperature priority · 8 humidity priority · 13 both (`S` 7/8/13 with wind level) (`ble_bridge.py`: selection `exhaust_strategy` switches `modeType` between 7, 8 and 13 as a single-field command, only if the current `modeType` itself is 7, 8 or 13. Manual, timer and cycle are rejected. Switch 8→13→8 on 21.12.2026 set through the bridge on the device, read back and set back)
  - [x] Implemented
  - [x] Verified
- `minSpeed` (standby, omit = off), `maxSpeed` 25–100 % (`ble_bridge.py`: only `maxSpeed` as number `exhaust_wind_level`, tested offline. On 21.12.2026 set through the bridge on the device, read back and set back (25→30→25, code 200, the exhaust fan was at level 0 in humidity priority, the effect on the speed was not measured). `minSpeed` is missing, hence not ticked. On the setup the exhaust fan has constant power and supplies the bus; the bridge never switches it on or off)
  - [ ] Implemented
  - [ ] Verified
- `closeCO2` (CO₂ retention, only with CO₂ control) `—`
  - [ ] Implemented
  - [ ] Verified

## 8. Circulation fan (`device.fan`)

- Live state (`level`; 0 on the setup, physical device unconfirmed)
  - [x] Implemented
  - [x] Verified
- `mOnOff`, `mLevel` 1–10, `maxSpeed`, `minSpeed` (`ble_bridge.py`: `mLevel` as number `fan_manual_level`, tested offline and on 21.12.2026 set through the bridge on the device, read back and set back (1→2→1, code 200, effect not measured). `mOnOff` as switch `fan_enable` (option `switchable_devices`, Stage 3) is tested offline and not tested on the device; the assumption for it is unverified. `maxSpeed` and `minSpeed` are missing, hence not ticked)
  - [ ] Implemented
  - [ ] Verified
- Oscillation `shakeLevel` (omit 0°, 5 = 45°, 10 = 90°)
  - [ ] Implemented
  - [ ] Verified
- `natural` (natural wind)
  - [ ] Implemented
  - [ ] Verified
- Modes 1 timer, 2 cycle, 3 environment temperature, 4 humidity, 7, 8, 13; `timePeriod[]`
  - [ ] Implemented
  - [ ] Verified
- Clarify whether a circulation fan exists on the setup `—`
  - [ ] Implemented
  - [ ] Verified

## 9. Humidifier (`device.humidifier`) `—` data cable missing

- Detection on the bus (block appears in `getDevSta`)
  - [ ] Implemented
  - [ ] Verified
- `mOnOff`, level `level` 1–4 (omit = auto), `mLevel` (usually 1) (`ble_bridge.py`: `mLevel` 1–4 as number `humidifier_manual_level`, only with the block `device.humidifier` in the configuration, tested offline and on 21.12.2026 set through the bridge on the device, read back and set back (1→2→1, code 200, effect not measured). `mOnOff` as switch `humidifier_enable` (Stage 3) is tested offline and not tested on the device. `level` is missing, hence not ticked)
  - [ ] Implemented
  - [ ] Verified
- `modeType=4` (ambient/auto)
  - [ ] Implemented
  - [ ] Verified
- Adoption of the global humidity thresholds
  - [ ] Implemented
  - [ ] Verified

## 10. Dehumidifier (`device.dehumidifier`)

- Read: `modeType=4`, `mOnOff`, live status `level=0`
  - [x] Implemented
  - [x] Verified
- Write `mOnOff` (`ble_bridge.py`, Stage 3: switch `dehumidifier_enable`, whole object, `mOnOff: 1` or remove the field, `modeType` does not prevent it. Tested offline, not tested on the device, the assumption that `mOnOff` is the on/off switch also in environment mode is unverified)
  - [x] Implemented
  - [ ] Verified
- Level through `mLevel` (present = High, missing = Low). **Never write `level`** (value 2 corrupts the configuration) (`ble_bridge.py`, Stage 3: selection `dehumidifier_level_select` with Low and High, whole object, `level` is never added, changed or removed, tested offline, the mapping of `mLevel` to High is unverified)
  - [x] Implemented
  - [ ] Verified
- Read and display `alarm=5` (water tank full) (`ble_bridge.py`: binary sensor `dehumidifier_water_tank_full` and raw code `dehumidifier_alarm`, tested offline, never triggered on the device)
  - [x] Implemented
  - [ ] Verified
- Proof of effect (compressor running) needs a power measurement
  - [ ] Implemented
  - [ ] Verified

## 11. Soil sensors (`senConfig`) `—`

- Read list: `id`, `type` (2 = soil), `soilType`, `calibration`, `label`
  - [ ] Implemented
  - [ ] Verified
- Write/pair/rename `?`
  - [ ] Implemented
  - [ ] Verified

## 12. System and display (`configFile.system`)

- Read (contained in the block in the example)
  - [x] Implemented
  - [x] Verified
- `scroff` screen-off timer (seconds) read/write `?`
  - [ ] Implemented
  - [ ] Verified
- `alarmTone` alarm tone on/off `?`
  - [ ] Implemented
  - [ ] Verified
- `hour` 12/24-hour display `?`
  - [ ] Implemented
  - [ ] Verified
- `verUpdateNum/Time/Who` (read only, administration)
  - [ ] Implemented
  - [ ] Verified
- Set device time (`setTimeSync`), clarify time zone/daylight saving time
  - [ ] Implemented
  - [ ] Verified

## 13. Only in the app/cloud, presumably not via BLE (clarify, then deliberately drop or implement)

- Plant plan/growth phases (the app showed "no active plan"; the device presumably has only time programs)
  - [ ] Implemented
  - [ ] Verified
- Long-term history, charts min/max/average (cloud)
  - [ ] Implemented
  - [ ] Verified
- Push notifications, alarm history (cloud)
  - [ ] Implemented
  - [ ] Verified
- Device list, account, add device/activation/initial pairing (cloud, setup only)
  - [ ] Implemented
  - [ ] Verified
- Wi-Fi setup/MQTT configuration on the device (provisioning, risky)
  - [ ] Implemented
  - [ ] Verified
- Firmware update (OTA) from 3.8 to 4.4 (only deliberately, never automatically)
  - [ ] Implemented
  - [ ] Verified
- Device restart, factory reset (not evidenced in the sources)
  - [ ] Implemented
  - [ ] Verified
- iHub Pro/further accessory devices (app: "not connected") `—`
  - [ ] Implemented
  - [ ] Verified

## 14. Bridge functions around it (Home Assistant)

- Continuous service `ble_bridge.py`: one BLE session, MQTT connection, `status`, `state` (about every 6 s), `system`, `config`, `result`. One-shot run (`--execute --once`, return value 0) and systemd service with the supplied unit and its hardening (`active`, no restarts, `gatttool` ran under it), on 21.12.2026 on the Pi with a real broker (Mosquitto add-on, port 1883 without TLS)
  - [x] Implemented
  - [x] Verified
- Commands over MQTT with checking of enabling and limits: `set/number/humidity_day` (66 with `write_sent=true`, repeated `write_sent=false`, back to 65), `set/switch/light1` ON and OFF, rejection of `outlet_o3` (not enabled) and `temp_day` = 99 (outside 10 to 40) without a write command. The commands came from an MQTT test client
  - [x] Implemented
  - [x] Verified
- Entities per sensor (temp, humidity, VPD, optionally CO₂/PPFD/soil), plus levels of light, exhaust fan, circulation fan, humidifier and dehumidifier (tested offline. On 21.12.2026 Home Assistant created from the discovery the device "Mars Hydro iControl" with 25 entities, among them `sensor.mars_hydro_icontrol_temperature`. Tested are the registration and the publication of `state` at the broker, not the display of the values in the Home Assistant user interface. CO₂, PPFD and soil cannot be tested on the setup `—`)
  - [x] Implemented
  - [x] Verified
- Switch per outlet O1–O4, light entity (on/off/brightness), exhaust fan/circulation fan as fan (percent). Implemented: switch per enabled outlet and for light 1 as well as a number for the manual level (tested offline). Since Stage 3, enable switches for circulation fan, humidifier and dehumidifier are added (option `switchable_devices`, tested offline, acceptance test on the device pending). Exhaust fan and circulation fan only as a sensor, a fan is missing. Proven on the device: `switch.mars_hydro_icontrol_light_1` via MQTT command and the registration of `switch.mars_hydro_icontrol_outlet_o4`. The outlet switch was not operated through the bridge
  - [ ] Implemented
  - [ ] Verified
- Select for mode per device, number for targets/deadbands/levels, time entities for windows. Implemented: number for the six climate targets, the light manual level (proven on the device: the seven number entities are registered and `humidity_day` was set over MQTT, the other six were not written) and, tested only offline, three CO₂ numbers as well as exhaust fan wind level, circulation fan and humidifier manual levels. In addition text entities (`HH:MM`) instead of time for `day_start` and `day_end` and a selection only for the exhaust fan strategy. The Stage 2 entities were accepted on the device (Measurement report, Stage 2). Stage 3 adds, tested offline, the selection `dehumidifier_level_select` and the timer texts `outlet_o3_timer_start` and `outlet_o3_timer_end` (acceptance test on the device pending). Since Stage 4, the selection `outlet_o3_mode_select` (Manual, Timer) is added for each switchable outlet (tested offline, acceptance test on the device pending). Select for the modes of the other devices and for cycle and environment is missing, hence not ticked
  - [ ] Implemented
  - [ ] Verified
- Binary sensors: connection (BLE/Wi-Fi/MQTT), day/night, water tank full, alarm. Implemented: outlets (non-switchable) and daytime operation. Since Stage 3, tested offline: `dehumidifier_water_tank_full` (class `problem`) as well as `ethernet_connected`, `wifi_connected` and `cloud_connected` (class `connectivity`, diagnostic, from `eth`, `wifi` and `mqtt` of the system topic), plus the raw codes of the alarms as diagnostic sensors. The BLE connection of the bridge appears as availability (`<p>/status`), not as an entity of its own. Registered on 21.12.2026 were `outlet_o1` to `outlet_o3` and `day_mode` (`outlet_o4` is a switch), the new binary sensors were not tested on the device
  - [x] Implemented
  - [ ] Verified
- Diagnostics: firmware, hardware, build, IP, MAC. Implemented: firmware, IP address and exhaust fan mode as an entity, plus, tested offline, the operating mode sensors `exhaust_mode` and `outlet_o1_mode` to `outlet_o4_mode` (acceptance test on the device pending). Hardware, build and MAC are in the system topic. Registered are `firmware`, `ip` and `exhaust_mode_type`. Since Stage 3, the alarm raw codes (`exhaust_alarm`, `fan_alarm`, `humidifier_alarm`, `dehumidifier_alarm`), `letzter_alarm` and the connection indicators are added as diagnostics (tested offline)
  - [ ] Implemented
  - [ ] Verified
- Availability on connection loss, automatic rebuild, recovery after restart (`<p>/status` with Last Will, watchdog 45 s, rebuild with a wait of 5–60 s, systemd `Restart=always`; tested offline. Proven on the device: status `online` and a clean `offline` on disconnect, a BLE drop (`gatttool` terminated, status immediately `offline`, rebuild after 5 s, `online` again after 8 s, without restarting the service). Not tested: broker failure, Last Will on a hard abort, restart of the Pi and continuous operation. Open observation: after the BLE drop the bridge rebuilt the MQTT connection once (keepalive timeout), cause unexplained)
  - [x] Implemented
  - [ ] Verified
- Display names of the outlets (`outlet_names`) and hiding of devices without hardware on the bus (`hidden`), without changing `unique_id`, topics and fields (Stage 3, tested offline)
  - [x] Implemented
  - [ ] Verified
- Conflict avoidance with the app (one GATT client at a time). The bridge holds the one connection permanently. There is no automatic release; the service must be stopped for the app (documented)
  - [ ] Implemented
  - [ ] Verified

## Open measurements that limit the list

1. Native write paths: `setConfigField` per actuator. Light 1 and O4 are proven with the whole object (21.12.2026, O4 only with the measurement script, not through the bridge). Other actuators, mode changes and lists (`timePeriod`) have not been tested over BLE.
2. Humidifier on the bus, CO₂, PPFD, soil, second light channel, circulation fan: hardware missing.
3. Meaning of `alarmLast`, `psmode`, the complete `modeType` table and the value ranges for `target`/`alarm`/`calibration`.
4. Triggering behavior of alarms, day/night transitions, controller restart after power loss.
5. Responses of frame variant 2 (firmware 4.4) with `ble_command.py` on the device, so far tested only against the simulator.
6. Bridge Stage 3: timer window of an outlet (O3), enabling of the bus devices via `mOnOff`, dehumidifier level via `mLevel`, alarm and connection indicators on the device, display names and hiding in Home Assistant. Mainly unverified is that `mOnOff` is the on/off switch for humidifier, dehumidifier and circulation fan also in environment mode, and that `mLevel` distinguishes Low and High for the dehumidifier.
7. Bridge Stage 4: choosing the operating mode of an outlet. Unverified is that the firmware accepts the whole outlet object with and without `modeType` the way it does from the app, that the outlet does not switch on the change from Timer to Manual with the adopted relay position, and that the change back to Timer puts the stored program back in force.
8. Bridge: continuous operation over hours and days, broker failure, TLS, operation from the Home Assistant user interface, switch `outlet_o4` through the bridge, writing the fields `temp_day`, `temp_night`, `temp_deadband`, `humidity_night`, `humidity_deadband` and `light1_manual_level`, and the cause of the one-time MQTT reconnect after the BLE drop.
