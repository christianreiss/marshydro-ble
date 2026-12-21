# Port roles and connected devices

The MH-CB43 reports the states of its ports over Bluetooth. `O1` denotes the first switchable outlet on the iHub. `ff01` is the GATT characteristic through which the messages reach the receiver.

## Loads on the controller

| Port or accessory | Path in the radio telegram → output | Observation on 22.11.2026 | Meaning on site |
|---|---|---|---|
| Light output 1 | `data.light` → `lights.light` | Off `{"level":0}`. After manual switch-on `{"on":1,"level":10}` | The independent Pi confirmed the controller position after the app command. The output was unassigned. |
| Light output 2 | `data.light2` → `lights.light2` | Level 0 in all cross-checks | The output was unassigned. A setting attempt on output 2 is still pending. |
| iHub-4AC, four switched outlets | `data.ps4.O1` … `O4` → `outlets.O1` … `O4` | In the morning O1 on, O2–O4 off. At 19:12 UTC all four were off. From 19:39:59 UTC, O1–O3 reported on after manual activation, O4 off. | Each number belongs to a single relay. Load type, current, power and an actually running compressor remain open. |
| Exhaust fan | `data.blower` → `exhaust` | In the morning `modeType=13, level=0`. At 19:12 UTC `modeType=13, on=1, level=25`. | Connected exhaust fan confirmed by the operator. The value pair describes its reported control state. Speed was not measured. |
| Circulation fan | `data.fan` → `fan` | `level=0`. App "Manual mode / OFF" | The block exists in the telegram. This does not confirm in inventory a second physical fan. |
| Dehumidifier | Supply via `ps4.O1.on`, own bus status under `data.dehumidifier` | The operator confirmed O1 and the connection to the accessory bus. With O1 off, the bus status was missing. With O1 on, the controller reported `{"modeType":4,"level":0}` in three consecutive messages. | Relay position, reported device state and actual compressor run can be observed separately. |
| Humidifier | Supply via `ps4.O2.on`, accessory name `humidifier` in vendor image 4.4 | The operator confirmed the pure mains connection on O2. The own bus status was missing both with O2 off and with O2 on. | A test of humidifier detection additionally requires the data cable to the controller. |
| LED grow lamp on O3 | `data.ps4.O3.on` → `outlets.O3.on` | The operator assigned the lamp to O3 and confirmed the pure mains connection. | The control chain runs from the controller via the accessory bus to the strip and there to relay O3. The light output can be checked on site. |
| iHub-Pro | App card | "Not connected" | No measurement run is available for this accessory as a connected device. |

In vendor image 4.4, the group `ps4` has four slots. For `dehumidifier`, the status construction first checks a field in the internal accessory record. If it is zero, the entire dehumidifier block is omitted. If the record is present, even `level=0` is output. The assignment of the dehumidifier to O1 comes from the wiring confirmed on site. On firmware 3.8, `dehumidifier` appeared in the measurement series after the power supply was activated. [Firmware analysis of the accessory fields](FIRMWARE_ANALYSIS.md#when-a-dehumidifier-field-appears)

Trace the device cable to the printed outlet number and note the assignment, for example "dehumidifier → O__". For a separately routed data cable, note its two printed connector names. This can be done without a switching test on the load. A suitable adapter plug with power measurement can later distinguish between a switched-on relay and actual power consumption. The numeric mode values above come from this setup. Their complete vendor-wide code table is open. [Vendor description of strip and dehumidifier connection](https://www.mars-hydro.com/ihub-4ac-2-0-smart-power-strip)

The operator first selected manual mode in the app and switched on O1–O3. Compared with the measurement with four relays switched off, the group `dehumidifier` was added to the radio telegram. The vendor describes a dedicated RJ12 connection to the iControl for its 6-liter humidifier and compatible dehumidifier. [Measurement series at 19:12 UTC](../icontrol-ble/MEASUREMENTS.md#after-connecting-three-loads-to-the-ihub-4ac) · [Mars Hydro technical guide, sections 4–6](https://www.mars-hydro.com/intelligent-icontrol-system-technical-guide)

On the free O4, a programmed 18-second cycle ran on its own with the emulator ended. The Pi received both status changes. In manual operation, the controller reported `on` without a mode field. The timer reported `modeType=1`, the cycle `2`, the environment role "Raise temp" `3` and both humidity roles `4`. With mode 4 active, the stored outlet configuration distinguishes humidifying (`humiAdd=1`) from dehumidifying (`humiAdd=2`). This assignment applies to the iHub-4AC outlet on firmware 3.8. [Time window and cycle](../icontrol-ble/MEASUREMENTS.md#android-emulator-with-the-pis-radio-adapter) · [Measurement of both humidity roles](../icontrol-ble/MEASUREMENTS.md#humidity-roles-on-the-free-o4)

On the light outlet O3, the app showed Manual, Timer, Cycle and Environment mode on 23.11.2026. The device types in environment mode relate to temperature, humidity and CO₂. For the lamp connected to the mains relay, you set the desired switch-on and switch-off times under **Timer**. For this, the app showed five run phases and a repeat selection. [Check on the device](../icontrol-ble/MEASUREMENTS.md#exhaust-fan-timer-and-light-outlet-on-23-november-2026) · [Vendor information on the iHub-4AC](https://www.mars-hydro.com/ihub-4ac-2-0-smart-power-strip)

## Who controls the humidity

In the menu **Climate settings → Humidity**, the controller sets the day target, night target and deadband. The accessory bus and the outlets allow two different kinds of control.

- A compatible bus device receives mains voltage permanently and is set to **environment mode** in its own device card. In the setup, O1 supplies the dehumidifier. With O1 in manual mode on, its card remained reachable. The app showed "Dehumidifier / Environment mode / OFF" while the Pi read a separate dehumidifier status with level 0.
- For a load with a pure mains connection, the controller can control the assigned **relay**. Under **iHub-4AC → single outlet → Environment mode → Device type**, the app offers "Humidify" and "Dehumidify". For the humidifier on O2, the role "Humidify" comes into consideration if the device starts humidifying again on its own after mains voltage returns. This start-up behavior is open in the setup. The device type is assigned by hand in the individual card.
- With a bus device present, a second humidity control on its supply outlet is unnecessary. In the messages with four relays switched off, the dehumidifier was missing; after activation, it appeared. Four relays remained available on the iHub for feedback.

On the dehumidifier, O1 manual On and the environment mode of its **device card** were active at the same time. The card showed the level "Low". After **Save** below the climate graph, a new day target of 66 instead of 65 % shifted the day threshold displayed there from 75 to 76 %. The corresponding operation for the humidifier is a test case for the next connection with a data cable. Only once its own card appears can the operating mode and the adoption of the global thresholds also be checked for this device. [Measurement and reset](../icontrol-ble/MEASUREMENTS.md#central-humidity-targets-and-environment-mode)

On 22.11.2026, the global climate menu showed day start 08:00, night start 20:00, day target 65 %, night target 50 % and a deadband of 10 percentage points. For the environment roles of the outlet, the app showed the following limits.

| Period | Start humidifying | Start dehumidifying | Stop when target is reached |
|---|---:|---:|---:|
| Day | 55 % | 75 % | 65 % |
| Night | 40 % | 60 % | 50 % |

The global explanatory text says "reaches or falls below" and "reaches or exceeds". The individual outlet card shows `<` and `>` for the start limits. The exact comparison at equality is open at the sensor. Both displays provide a start offset on either side of the target and return to the target as the stop. With a setpoint of 60 % and a deadband of 10 percentage points, the start limits are accordingly at 50 % and 70 %. A change from 59 % to 61 % does not trigger a new start from the idle state. The values describe the displayed control logic. For a measured control cycle on the load, independent humidity values and switching transitions would have to be available together. [iHub-4AC and environment strategies](https://www.mars-hydro.com/ihub-4ac-2-0-smart-power-strip) · [Vendor guide to the accessory bus](https://www.mars-hydro.com/intelligent-icontrol-system-technical-guide)

## Assigning a humidifier or dehumidifier on the accessory bus

For normal operation, the existing devices can stay connected. If you want to examine one of the two connections and can only free up one slot, compare three states each.

1. **Before the change** – Note the time, device designation, the labels of both cable ends and which accessory occupies the slot. On the Pi, read two consecutive device messages. Record the current assignment and relay positions.
2. **With a humidity device** – Choose a time when the existing accessory is expendable. When replugging, follow the connection instructions of the respective device. Connect exactly one humidifier or dehumidifier to the designated accessory connection. Again read two fresh messages. Also note which group disappears after the existing accessory is removed.
3. **After restoring** – Restore the original assignment and again read two messages. For the second device, repeat the comparison separately. The hardware measurement needs no switching command.

For all three readings, you can use the same call from the [reproduction guide](GETTING_STARTED.md). The shell variables contain your own BLE address and device ID.

```bash
python3 icontrol-ble/ble_status.py --address "$BLE" --device-id "$DEVICE_ID" --bus-groups --count 2 --duration 45 --execute
```

Compare two messages with advancing device time. `bus_groups` lists the known accessory fields for which the controller sent a data object in this message. A dehumidifier can additionally deliver `dehumidifier` with concrete values. An empty or missing measured value allows no statement about power consumption. For the assignment to the outlet, the wiring on site counts. [Fields and output filters](../icontrol-ble/PROTOCOL.md)

## Radio and operating access

| Interface | Direction and role | Transport | When needed? |
|---|---|---|---|
| BLE advertising | MH-CB43 → receiver within radio range | LE advertising, public radio address in the test | Assignment via name and own device ID. |
| BLE status | Linux as GATT client, controller as GATT server | Local service `0x00ff`, status on `0xff01`, CCCD `0x2902` | Delivers the payload for the direct reader. |
| BLE app | Android as central → controller | Vendor app over a locally opened GATT channel | Light, global day targets for temperature and humidity and individual relay modes in an already loaded session. The app sent on `ff02` and received responses on `ff01`. |
| SSH | Operator PC → Pi | TCP 22 as the usual default, depending on installation | Optional for operating the Pi from the PC. Not needed directly on the Pi. |
| ADB | ADB client → local ADB server, then to your own tablet | Locally usually TCP 5037. Android Wi-Fi pairing and connection ports dynamic, alternatively USB | Optional for app operation, also used by scrcpy. |

The vendor mentions RJ12 connections for compatible peripherals. For the tested iControl, connector pinout, bus levels, telegrams on the accessory cable, pin numbers and board revision were not measured. For your own integration, the radio interface is described reproducibly below. [Vendor information on the iControl](https://www.mars-hydro.com/new-icontrol-smart-grow-room-controller) · [GATT protocol](../icontrol-ble/PROTOCOL.md)
