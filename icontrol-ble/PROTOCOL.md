# Protocol specification for the MH-CB43

The radio measurements come from an MH-CB43 running **V3.8**. The [comparison with vendor update 4.4](../docs/FIRMWARE_ANALYSIS.md) lists the findings that were confirmed separately in the firmware image. The examples use `EXAMPLE` as the device ID. A complete synthetic telegram is included in the repository. [Example file](tests/data/radio_status.json) · [Executable offline demo](../tools/demo.py)

## 1. Roles, attributes and negotiation

The receiver is the BLE central and the GATT client. The controller provides the GATT server. All short UUIDs in the table expand to `0000XXXX-0000-1000-8000-00805f9b34fb`. Handles are 16-bit addresses within a specific GATT database. A custom reader should resolve the UUIDs for each connection.

| Attribute | Handles reported during the test | Function |
|---|---|---|
| Service `1801`, Generic Attribute | `0001–0005` | Standard service, seen during discovery. |
| Service `1800`, Generic Access | `0014–001c` | Standard service, seen during discovery. |
| Service `00ff` | `0028–ffff` as the reported search range | Vendor-specific service. |
| Characteristic `ff01` | Declaration `0029`, value `002a`, properties `0x10` | Notify. The controller sends status data here. |
| Client Characteristic Configuration Descriptor `2902` | `002b` | Two bytes `01 00` enable notifications for the connected client. |
| Characteristic `ff02` | Declaration `002c`, value `002d`, properties `0x08` | ATT Write Request from the app. Six frames of variant 2 were measured on the own target. The passive reader subscribes to the CCCD only. |

On 22.11.2026 the independent Pi read all six characteristic declarations of firmware 3.8 in a single GATT query. The read bit 0x02 was set on `2a00` (device name), `2a01` (Appearance) and `2aa6` (Central Address Resolution). A regular read of the device name returned `MH-CB43`. `2a05` (Service Changed) declared Indicate, `ff01` Notify and `ff02` Write. Among the six declarations there was no readable configuration characteristic. [Characteristic properties in BlueZ 5.66](https://github.com/bluez/bluez/blob/5.66/attrib/gatt.h#L12-L25)

The [reference reader](ble_status.py) uses this procedure.

1. Connect as central to the observed public address. Search the service directory for `00ff`, and within it for `ff01` with the Notify bit set. For this profile the reader expects the CCCD at the handle directly after the value. It checks the range end and the UUID `2902` before subscribing.
2. Request an ATT MTU of 517. With the default MTU of 23, notifications contained only 20 payload bytes, e.g. the truncated beginning `{"method":"getDevSta`. With a confirmed MTU of 500 there was room for up to 497 payload bytes per ordinary notification (MTU minus three bytes for opcode and handle). The reader aborts if the confirmed MTU is ≤ 23.
3. Write `01 00` to the verified CCCD with an acknowledged Write Request. Process only notifications from the resolved `ff01` value handle. The subscription was sufficient for spontaneous messages.
4. In the measurement series, four individual `getDevSta` messages of 434 bytes arrived without a frame. Their device time rose roughly every six seconds. Two further messages each contained a `getSysSta` status, split across two framed notifications of 422 and 286 bytes. The models for the two message types are described below.
5. After the requested number of valid timestamps, or when the time budget expires, close the connection. The local reader additionally limits each response step to eight seconds. A new session negotiates service, characteristics, MTU and subscription afresh.

## 2. Structure of the status telegram

The first payload byte of a JSON message accepted by the reader is `0x7b` (`{`). A complete JSON object follows. The example group below shows observed field names and states. Names, IDs and time are synthetic.

```json
{"method":"getDevSta","pid":"EXAMPLE","pcode":0,"uid":"DEMO","UTC":1001,"code":200,"msg":"ok","data":{"sensor":{"temp":24.5,"humi":58.6,"vpd":1.27},"light":{"level":0},"light2":{"level":0},"blower":{"modeType":13,"level":0},"fan":{"level":0},"ps4":{"psmode":0,"O1":{"modeType":3,"on":1},"O2":{"on":0},"O3":{"on":0},"O4":{"on":0}}}}
```

| Field | Type and meaning for the reader |
|---|---|
| `method`, `pid` | Strings with exactly `getDevSta` and the configured device ID. |
| `UTC` | Integer in Unix seconds. For a receive time `t` and a configured maximum age `A`, `−1 ≤ t − UTC ≤ A` holds. Within the same session, every emitted device time must increase strictly. Default `A=15 s`. |
| `code`, `data` | Numeric success code 200 and a JSON object. The reader requires at least one valid measurement, daytime or state field. In the accessory view, a recognized data object is also sufficient. |
| `pcode`, `uid`, `msg` | Present in real messages (integer, string, string). Dispensable for the output. |
| `data.alarmLast`, `data.ps4.psmode` | Sent along. Full meaning, temporal validity and mode table are open. |
| `data.sensor.isDayEnvTarget`, `data.sensor.isDaySensor` | Reported 0/1 flags, output under `day_status`. In the evening the Pi received 0 for the environment target and 1 for the day sensor in the same message. |

For individual notifications, the negotiated MTU minus three applies, at most 514 bytes. The reader additionally accepts contiguous, CRC-checked fragments up to a total of 4096 bytes. Fragmented device status is covered in the offline process test. On the device, the accessory messages observed here arrived as individual notifications. The decoder accepts finite measurement numbers between −10¹² and +10¹², limits included. JSON `true` and `false` are not measurement numbers. Unknown and invalid individual fields are dropped.

| Input under `data.sensor` | Unit | Additional check | On this setup |
|---|---|---|---|
| `temp` | °C | Finite number | Observed |
| `humi` | % | 0–100 | Observed |
| `vpd` | kPa | ≥ 0 | Observed |
| `co2` | ppm | ≥ 0 | Checked synthetically, no measured value on the setup |
| `ppfd` | µmol/m²/s | ≥ 0 | Supported by the decoder, no measured value on record |
| `tempSoil`, `humiSoil` | °C and % | Humidity 0–100 | Supported by the decoder, no measured value on record |
| `ECSoil` | mS/cm | ≥ 0 | Supported by the decoder, no measured value on record |

| Input under `data` | Output key | Permitted decoder fields |
|---|---|---|
| `light`, `light2` | `lights.light`, `lights.light2` | `on` 0/1, `level` 0–100, `modeType` 0–255. |
| `blower`, `fan` | `exhaust`, `fan` | Same integer fields as for the light. |
| `ps4.O1` … `ps4.O4` | `outlets.O1` … `outlets.O4` | Per relay `on` 0/1 and `modeType` 0–255. The first character in O1 is the letter O. |
| `humidifier` | `humidifier` | Optional block with `on` 0/1, `level` 0–4 and `modeType` 0–255. Checked with synthetic data. |
| `dehumidifier` | `dehumidifier` | Optional block with `on` 0/1, `level` 0/1 and `modeType` 0–255 as parser limits. On 3.8 it appeared with `modeType=4, level=0` when O1 was on. The field `on` was missing. |

With `--bus-groups`, the reader extends every valid device message by the names of the accessory data objects present under `data` from `ps4`, `ps10`, `light`, `light2`, `blower`, `fan`, `humidifier` and `dehumidifier`. The list can be empty. Even an empty object counts as a reported group. For `humidifier`, the name is confirmed in the 4.4 image. In the test, only the power cable of the humidifier was plugged into O2. In the three messages after O2 was activated, its bus field was missing. The list describes the content of a single telegram. Some groups, such as the light outputs, also appear for unassigned ports.

The value ranges are parser limits. A level means percent, speed or power only if the device in question documents that conversion separately. A missing `on` stays missing. `level: 0` is a genuinely reported field. An unknown or absent load receives no artificial zero value.

## 3. Output for your own programs

### Fragmented system status getSysSta

The `--system-status` switch evaluates the spontaneous system messages of the same notify characteristic. An application command on `ff02` was not needed for this. A notification contains one complete fragment. All integers in the observed frame are unsigned and in network byte order. The two lengths of a measurement pair add up to 400 + 264 = 664 bytes of UTF-8 JSON.

| Byte offset | Length | Meaning in the verified profile |
|---|---|---|
| 0 | 2 | Marker `aa aa`. |
| 2 | 2 | Constant `00 03`. Further types are open. |
| 4 | 2 | Length of the entire notification minus 8. Measured 414 and 278. |
| 6 | 2 | `00 01` in the readable system and configuration fragments. On the app write channel `00 02` occurred (section 5). |
| 8 | 2 | CRC-16/MODBUS over all JSON payload bytes in offset order. Both fragments carry the same value, most significant byte first. |
| 10 | 4 | Total length of the JSON in bytes, here 664. |
| 14 | 4 | Byte offset of the excerpt in the JSON, here 0 and 400. |
| 18 | 2 | Number of JSON bytes that follow, here 400 and 264. |
| 20 | variable | Unmodified bytes from the JSON. The fragment boundary can fall in the middle of a field name. |
| last 2 | 2 | CRC-16/MODBUS over all preceding bytes including `aa aa`. Initial value `ffff`, reflected polynomial `a001`, final XOR 0. On this link the high CRC byte comes first. Check vector `123456789` (ASCII) gives `4b37`. |

Per fragment, the reader checks the CRC, both individual lengths and the negotiated MTU. Starting at offset 0, it collects contiguous excerpts with the same payload CRC and total length. As soon as all bytes are present, it computes the CRC over the unmodified JSON bytes and compares it with the field at offset 8. Only then follow JSON decoding and the checks of `method=getSysSta`, `pid`, success code 200 and device time, as for the climate status. 4,096 bytes and three seconds are limits of the reader. In the synthetic example, 289 payload bytes give the CRC `8ab1`. In the two archived device messages, 664 bytes each gave `699b` and `9ad6`.

Under `data.sys` there were `ver="3.8"`, `hwcode=2`, `hwver="V54"` and `buildTime="Oct 28 2025 15:56:17"`. The connection fields are `eth.isConnect`, `wifi.isConnect`, `mqtt.isConnect` and `bluetooth.isConnect`, each 0 or 1. The output contains `system` and `network`. All fields come from the same BLE notification sequence. For an active interface, it takes over syntactically valid IP and MAC addresses. In the test, the active `eth` block contained both values. The time under `received_utc` comes from the receiver, `device_time_unix` from the envelope of the complete message. [Two synthetic fragments](tests/data/system_status.hex) · [Measurements on the Pi](MEASUREMENTS.md)

### Climate and actuators

Every successful Pi measurement yields one UTF-8 JSON line with `received_utc` (ISO 8601, milliseconds and UTC offset), `device_time_unix`, `mtu`, `sensors` and `lights`. A sensor is output as `{"value":24.5,"unit":"°C"}`. Valid additional groups appear under their names from the table. `sensors` or `lights` can be empty. The demo tool only calls the decoder and gives the data source in place of a negotiated MTU.

Climate mode discards truncated messages, system fragments, wrong IDs, and duplicate or stale device times. The bundled process test uses different handles than the real device and checks device, system and configuration responses. [Radio sequence tests](tests/test_radio_flow.py)

In `--events` mode, every line additionally carries the method name in `method`, and for `getDevSta` also the reported `bus_groups`. The last device time is tracked separately per method. Device, system and configuration reports can therefore appear with the same device time. For fragments that arrive interleaved, the reader keeps up to three sequences apart by total length and content CRC. When a new fourth sequence begins, the oldest incomplete sequence expires. Since the method is only known after reassembly, mixed mode initially applies a time window of 15 seconds and an upper limit of 60 KiB per sequence. After assignment, the reader accepts at most 4 KiB for fragmented device and system status, and up to 60 KiB for configuration. `--count` counts all valid outputs together. [Reference implementation](ble_status.py)

## 4. App dashboard and manual light command

The app gateway reads the Android view tree via ADB. Only nodes from `com.marspro.meizhi` without a password flag are permitted. It recognizes the German and English dashboard by the full display name, "Dashboard" and a unique group with temperature, humidity and VPD in the respective language. `--` means missing. The current channel line in `dumpsys bluetooth_manager` must contain `BT_TRANSPORT_LE`, `GATT_CH_OPEN`, the app package name and a unique matching BLE address. The Android result contains the reading time of the PC.

The light control opens the unique card "Light 1" or "Light 2" in "Manual mode". `OFF`, `ON` and a positive percentage are known state displays. If the target state differs, the tool checks the light view and the open radio channel again, presses "Switch" once, returns to the dashboard and checks the display. A lost radio channel or an unclear acknowledgment ends the call with an error. Reading out the dashboard repeatedly does not trigger a second switching pulse. [Measurement on the independent receiver](MEASUREMENTS.md)

## 5. Configuration and write channel

On 22.11.2026 the Android HCI diagnostics recorded the traffic from the own A11 to the MH-CB43 running firmware 3.8. An LE connection event mapped radio address and connection handle. The analysis was restricted to this connection and the two GATT value handles. The ATT transport acknowledged the six write operations. The published finding contains the data form and the verified values. A synthetic example is included for repeating the decoder test. [Android HCI diagnostics](https://source.android.com/docs/core/connect/bluetooth/verifying_debugging) · [Example response](tests/data/climate_config.json)

| Direction | Observed form | Meaning |
|---|---|---|
| App → `ff02` | Six ATT Write Requests with `aa aa`, frame type 3, variant 2 and valid fragment and content CRC. Four times 64, once 160 and once 144 bytes of binary content. | The four short requests followed connection setup. Their individual meaning is open. After the 160- and the 144-byte request, `setConfigField` with code 200 followed in each case. These were two manual operations of the free outlet O4. |
| `ff01` → App | One 1,175-byte fully reassembled JSON response, frame type 3, variant 1, `method=getConfigFile`, `code=200`. | `data.configFile` contained `target`, `device`, `alarm` and `system`. The configuration describes stored values, the regular device status the current state. |
| `ff01` → App | Two individual JSON responses with `method=setConfigField`, `code=200`. | The application layer acknowledges the command separately. An ATT write confirmation alone proves only receipt of the attribute. |
| `ff01` → Pi alone | Ten `getDevSta`, seven `getSysSta` in 55 seconds, no configuration response. | The Pi receives live states with a notify subscription. In the observed time window, `getConfigFile` was not among the spontaneous messages. |

In the tablet capture, the four short requests were followed in order by one further successful response, `getDevSta`, `getSysSta` and `getConfigFile`. Between the fourth request and the 1,175-byte configuration there was no further application request. This describes the temporal association in this session. The live and system messages also occurred on the Pi when it was connected alone. [Longer reception and cross-check with the original app](MEASUREMENTS.md#pi-standalone-operation-and-fresh-configuration-retrieval)

On 23.11.2026 the Pi repeated the observation with four new app connections and the guest network switched off. Each received `getConfigFile` with code 200 after the fourth FF02 write frame. In the last two sessions, `setTimeSync` followed the first frame. Up to the configuration response, the HCI monitor saw no SMP packets or events indicating a change of BLE link encryption. The binary payload bytes of frame variant 2 were already present on the HCI channel. Their generation is described in [section 5.4](#54-encryption-of-the-commands). [Comparison of the write frames](MEASUREMENTS.md#configuration-retrieval-in-the-hci-capture-on-23-november-2026)

In the separately examined vendor update 4.4, the code names its processing step for send variant 2 as BLE encryption. For 3.8, the binary content and the responses on the wire are documented. The vendor does not document the write procedure. It could be derived from the image and confirmed on the device. The MQTT data model in the comparison project describes the same methods on a different transport. [Comparison of the methods and device configuration](https://github.com/iClint/MarsHydroAPIDocs/blob/main/docs/02_api-reference.md)

### Fields for climate and devices

| Path under `data.configFile` | Value in the full response | Relation to the app |
|---|---|---|
| `target.dayTime.startTime / endTime` | 28800 / 72000 seconds since midnight | 08:00 / 20:00 |
| `target.temp.targetDay / targetNight / deadband` | 26 / 22 / 3 | °C for day target, night target and switching hysteresis |
| `target.humi.targetDay / targetNight / deadband` | 65 / 50 / 10 | % relative humidity, deadband in percentage points |
| `target.co2.targetDay / targetNight / deadband` | 800 / 800 / 100 | CO₂ setpoints in ppm. The setup delivered no actual CO₂ value. |
| `device.dehumidifier` | `modeType=4, mOnOff=1` | In the device card "Environment mode". At the same time, the running status could show `level=0`. |
| `device.ps4.O4` | `modeType=3` and `heatingSoil` settings | With environment mode activated on the previously unloaded outlet. Back to manual Off in the following hardware test. |
| `device.light / fan / blower` | `mLevel=10 / 1 / 25`, for `blower` additionally `modeType=13, mOnOff=1, maxSpeed=25` | Configured level and operating mode. For the current state, `getDevSta` applies. |

`ble_status.py --config` waits passively for a response matching the own device. The output `config` contains the recognized climate targets and numeric device fields, including any existing time windows, cycle values and individual relays. Missing fields are omitted. An explicitly empty day or night target stays JSON `null`. The output is a read view. A complete configuration backup also requires the omitted fields. For configuration responses, the reader applies 60 KiB and 15 seconds per fragment sequence. The normal check of device ID, status, time and both CRCs is retained. The real decoder was verified with the unmodified payload bytes of the recorded response and the device time of that moment. The offline process test additionally covers valid responses over 4 KiB.

`getDevSta` can send the two flags `isDayEnvTarget` and `isDaySensor` under `sensor`. The reader outputs the delivered 0/1 values under `day_status`. The humidifier group `humidifier` is output as `humidifier` with the available fields for level (0–4), mode and switching state. The decoder for this accessory and for numeric sensor CO₂ is verified with synthetic messages. The hardware trial with a connected bus humidifier is still pending.

### 5.1 Time programs of an iHub-4AC outlet

The time values are in `data.configFile.device.ps4.O4`. The firmware omits some inactive fields or fields set to zero. In manual operation, `getDevSta` reported only `on`. With an active timer it additionally reported `modeType=1`, for the cycle `2`, and for the verified environment role "Temp increase" `3`. The same codes may have a different meaning for other device classes.

| Field | Mapping observed on the device |
|---|---|
| `timePeriod[]` | Five phases in app order. An enabled phase 08:00–20:00 daily contained `enabled=1, startTime=28800, endTime=72000, weekmask=127`. The start and end times are seconds since the start of the day. In the four remaining phases, `enabled` was missing. |
| `cycleTime` | Run and pause duration in `openDur` and `closeDur`, loop count in `times`. In the second trial, a configured run time of 18 s was in `openDur=18`, a 12 s pause in `closeDur=12`, the repetition count in `times=1` and the start time 22:13 in `startTime=79980`. The first trial had no start time field for midnight. Daily repetition gave `weekmask=127`. |
| Inactive programs | After returning to manual Off, `modeType` was missing in O4. The controller continued to deliver the previously programmed time and cycle values in the configuration. For the currently active mode, the existence of `timePeriod` or `cycleTime` alone is insufficient. |

A response on saving confirms acceptance of the change command. The relay state comes from a separate device message, the stored program from `getConfigFile` on a new BLE connection. [Measured times and state changes](MEASUREMENTS.md#android-emulator-with-the-pis-radio-adapter)

### 5.2 Humidity roles of an iHub-4AC outlet

Both all-day humidity roles reported `ps4.O4.modeType=4` in the live status. On a new connection, `getConfigFile` delivered two distinguishable combinations under `device.ps4.O4`.

| Outlet role | `modeType` | `humiAdd` |
|---|---:|---:|
| Humidify | 4 | 1 |
| Dehumidify | 4 | 2 |

After returning to manual Off, the mode field was missing from the configuration. The most recently selected humidity role remained stored as `humiAdd=2`. An application therefore checks the active outlet mode first. It reads the reported relay state from `getDevSta.data.ps4.O4.on`. The test took place on the free outlet with firmware 3.8. The mode codes for a standalone accessory bus device need their own mapping. [Role change with read-back](MEASUREMENTS.md#humidity-roles-on-the-free-o4)

### 5.3 BLE mode change on the iHub-4AC

On 23.11.2026 the original app 2.2.0 wrote to `ff02` via the Pi adapter. Dehumidify, timer, cycle and manual On each produced two acknowledged ATT Write Requests with **422 and 166 bytes of attribute data** in frame variant 2. On a fresh connection setup, four further write frames of 86 bytes each followed. The frame lengths of the four setting operations were identical. The assignment to the mode follows from the triggered app operation and the fresh `getConfigFile` response. In the separate timer trial, `setConfigField` with code 200 confirmed acceptance by the firmware. [HCI measurement series](MEASUREMENTS.md#mode-switching-on-23-november-2026)

| Verified CLI call for O4 | Read-back from `data.configFile.device.ps4.O4` |
|---|---|
| `--humidity-role dehumidify` | `modeType=4`, `humiAdd=2` |
| `--mode timer` | `modeType=1`, stored `timePeriod` |
| `--mode cycle` | `modeType=2`, stored `cycleTime` |
| `--mode manual-on` | `modeType` missing, `mOnOff=1`. The CLI outputs `modeType=0` for manual. |

The CLI reads the device state before the set command. If the desired mode is already active, it returns `write_sent: false`. For a change, it compares the visible values of a daily time program with the stored configuration before activating. Afterwards it checks the active mode and the stored programs on a new connection. The current relay state comes from `getDevSta`. The capture documents transport and responses. [CLI and prerequisites](README.md#change-the-operating-mode-of-an-outlet)

### 5.4 Encryption of the commands

A command to `ff02` is a JSON object that is encrypted before sending. On 21.12.2026 the Pi generated such a command itself. The controller running firmware 3.8 answered it with `getConfigFile`, code 200. [Measurement](MEASUREMENTS.md#native-configuration-retrieval-on-21-december-2026)

| Step | Specification |
|---|---|
| Plaintext | UTF-8 JSON without spaces. For the verified request `{"method":"getConfigFile","params":{"pid":"EXAMPLE"}}` with the own device ID. |
| Encryption | AES-128 in CBC mode. Key and IV are 16 ASCII characters each and identical for all connections. No negotiation or BLE pairing takes place. |
| Padding | PKCS#7. A plaintext consisting of full 16-byte blocks is followed by an entire padding block. |
| Frame | As in [section 3](#fragmented-system-status-getsyssta), with `00 02` at offset 6. The content CRC and the lengths refer to the ciphertext. A frame carries at most 400 bytes of ciphertext. |
| Sending | One ATT Write Request to the value of `ff02` per frame. |

The verified request with a twelve-character ID yields 58 bytes of plaintext, 64 bytes of ciphertext and 86 bytes of attribute data. These lengths match the four short app frames at connection setup. A single command directly after the subscription was sufficient for the request. `setTimeSync` or status requests were not needed beforehand.

Firmware 3.8 answered unencrypted in frame variant 1. In the 4.4 image, the send path also encrypts its payload with the same values and marks it as variant 2. A reader for 4.4 would therefore have to decrypt responses. This is not verified on the device.

Key and IV are stored as strings in the vendor image and in the Android app. This package does not contain the values. The tool [`ble_command.py`](README.md#send-native-commands) sends the commands and reads the values from your own key file. The locations in the 4.4 image are given in the [firmware analysis](../docs/FIRMWARE_ANALYSIS.md#encryption-of-the-ble-channel-in-image-44).

### 5.5 Write command setConfigField

`setConfigField` replaces exactly one entry of the stored configuration. `params.keyPath` is a list of keys starting at the root of `configFile`. The new value is in `params` under the name of the last key. The value can be a number or an entire object.

```json
{"method":"setConfigField","params":{"pid":"EXAMPLE","keyPath":["device","ps4","O4","cycleTime","closeDur"],"closeDur":13}}
```

On 21.12.2026 the controller running firmware 3.8 answered this command with `setConfigField`, code 200 and `msg="ok"`. The response contains no `data`. `getConfigFile` then returned the new value, also on a new connection. The command yielded 166 bytes of attribute data. With `keyPath` `["target","humi","targetDay"]` and `"targetDay":66`, the same command changed the humidity day target on the same day. [Measurement](MEASUREMENTS.md#native-write-command-on-21-december-2026)

A path down to the individual field leaves the device's other fields untouched. For MQTT, the comparison project describes the shorter path `["device","<device>"]` with the complete device object. In that case a missing field counts as the off or default state, for example `modeType` for manual mode. On 21.12.2026 the Pi switched light 1 natively this way (`keyPath` `["device","light"]`, `"light":{"mLevel":10,"mOnOff":1}`) and the outlet O4 (`["device","ps4","O4"]` with the whole object, with and without `mOnOff`). Each command yielded code 200 ([measurement](MEASUREMENTS.md#native-switching-on-21-december-2026)) and in the live state `getDevSta` `light` = `{"on":1,"level":10}` or `{"level":0}`, and `ps4.O4.on` 1 or 0. Manual On means `mOnOff: 1`, manual Off means the field is missing. The command carries all previous fields of the object along unchanged. A `getConfigFile` on the same connection showed the new value immediately. Mode changes and lists are not verified natively. Firmware 4.4 knows the additional parameters `del` and `arrayKey` for this. [Comparison project](https://github.com/iClint/MarsHydroAPIDocs/blob/main/docs/02_api-reference.md) · [Routine in the image](../docs/FIRMWARE_ANALYSIS.md#encryption-of-the-ble-channel-in-image-44)
