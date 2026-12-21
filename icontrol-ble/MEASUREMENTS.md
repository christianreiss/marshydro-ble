# Measurement report of 22 November 2026

*Note: On 21 December 2026 the tools, flags, topics and entity names were renamed from German to English. Commands and names in this document are shown in the current English form. The measurements were made with the earlier German-named version, and commands quoted from them are rewritten to the current syntax.*

All measurement times are given in UTC. Local time on the day of the test was one hour later (CET). The subject was an MH-CB43 on original firmware, supplied with power throughout and displayed locally as V3.8. After restarting its own process, the Pi could read fresh data over Bluetooth. A vendor app loaded in advance changed the light state while the internet was blocked, and the Pi then confirmed this independently. Both light control ports were unoccupied during the test. The LED grow lamp connected later was supplied through the mains outlet O3. [Results per device](../docs/STATUS.md)

## Test setup and check of the internet path

The Pi 3 B+ stood about two meters from the controller. The operator workstation used local SSH and ADB connections over Unix sockets from a separate network namespace without an IP route. For the independent verification, the Pi process was only allowed to open Unix, Bluetooth and Netlink sockets. Opening IPv4 and IPv6 sockets was blocked there. The production Pi kept its regular network connection, and Z-Wave ran through a separate USB controller.

On the tablet, mobile data was off. Wi-Fi remained available for ADB. Inbound and outbound WAN packets, including existing connections and public fallback paths, were dropped at the gateway for a limited time. In the first window the tablet had no active VPN, no global HTTP proxy and no ADB reverse forwarding. Public IPv4/IPv6 echo targets that had been reachable before failed during the window and were reachable again after it was lifted.

| WAN block, tablet | Outbound regular | Outbound alternative paths | Inbound IPv4 / IPv6 regular | Lifting |
|---|---:|---:|---:|---|
| 10:28:13–10:40:13 | 2,612 | 28 | 22 / 25 | At kernel expiry, rule removal after the counter reading at 10:40:18. |
| 10:47:44–10:55:44 | 1,969 | 28 | 18 / 0 | Counter and removal 10:55:49, check 10:55:53. |

The counters capture all tablet traffic. The existing internet block was in effect at the controller during the measurement.

## What the Pi received over Bluetooth

| UTC on 22 Nov 2026 | Finding on the device with firmware 3.8 |
|---|---|
| 10:41:34 and 10:41:44 | Two fragmented `getSysSta` messages each yielded 664 bytes of complete JSON. The overall CRC was `699b` and `9ad6` respectively. The messages contained the bound device ID and code 200. |
| 12:43:46 and 12:43:56 | Two new system messages at MTU 500, with `ver=3.8`, `hwcode=2`, `hwver=V54` and `buildTime="Oct 28 2025 15:56:17"`. |
| 13:20:49 | Cross-check in the Android dashboard with the GATT channel open. The app showed 24.7 °C, 58.5 % RH, 1.29 kPa VPD, the exhaust fan in environment mode at OFF and the bar online/on. |
| 16:41:27 / :37 / :47 | Three further system messages with 665 / 666 / 666 payload bytes and verified overall CRC `a9dd` / `2ffb` / `a0c3`. The process ID of the Z-Wave service running in parallel stayed the same, and its restart counter was 0. |
| 16:57:36–16:58:39 | Four new `getDevSta` messages, each six seconds apart in device time. Temperature 25.1–25.2 °C, relative humidity 61.3 to 60.9 %, O1 on, O2–O4 off, exhaust fan level 0. A dehumidifier block was missing. |

Over the same GATT channel, the system messages also delivered the connection flags for Bluetooth, Ethernet, Wi-Fi and MQTT. The [protocol report](PROTOCOL.md) describes how the reader acknowledges and reassembles the BLE fragments.

## Climate values and cache cross-check

| Android reading | Temperature °C | Relative humidity % | VPD kPa |
|---|---:|---:|---:|
| 10:28:40 | 24.5 | 58.3 | 1.28 |
| 10:28:47 | 24.5 | 58.2 | 1.29 |
| 10:28:54 | 24.6 | 58.1 | 1.30 |
| 10:29:00 | 24.6 | 58.0 | 1.30 |
| 10:29:07 | 24.6 | 58.0 | 1.30 |
| 10:29:14 | 24.6 | 58.2 | 1.29 |

At 10:30:22, with the tablet's Bluetooth disabled, its GATT channel was closed. The card showed "Connection lost" and still 58.3 %. After reconnecting, the dashboard showed 58.8 % at 10:31:44. During a later cold start of the app, Android confirmed a new process at 10:33:29 (`LaunchState: COLD`). Until 10:38:24 the device card was missing despite refreshing and a normal search of the environment. After the WAN returned and the app was signed in again, the dashboard was readable again. In between, a signed-in inventory request took place. The cause of the new sign-in prompt is unknown.

## Independent light verification

In the first window the app confirmed two switches. The tablet's ambient light sensor stayed at 2 lx. At 10:33:57 the operator confirmed two unoccupied light outputs. In the second window the Pi kept the BLE connection after each command while the app was disconnected.

| Time | Device and finding |
|---|---|
| 10:49:01 | App, light 1 manually off. |
| 10:49:14 | App confirmed the new switch-on command. |
| 10:49:22 and 10:49:28 | Pi received `light={"on":1,"level":10}` twice. |
| 10:49:53 | App confirmed the reset. |
| 10:50:00 and 10:50:06 | Pi received `light={"level":0}` twice. Light 2 was at level 0 in all four messages. |
| 10:50:18 | Reconnected app, light 1 manually off. |
| 10:56:14 | IPv4 and IPv6 echo from the tablet successful again after removal, mobile data still off at this time. Afterwards the original mobile data state was restored. |
| 11:02:31 and 11:02:36 | Dashboard 24.5 °C, 58.9 %, 1.26 kPa. Subsequent target "off" confirmed, without a renewed pulse. |

This establishes a new set command and the subsequent state change in the original firmware. The electrical signal at the free light port was not measured.

## Peripherals, settings and further limits

- **Outlets and exhaust fan.** Four complete radio messages between 10:41:30 and 10:41:48 contained `ps4` with O1 on, O2–O4 off, as well as `blower.level=0` and `fan.level=0`. Two new messages from the same Pi session at 11:45:36 and 11:45:42 confirmed O1–O4 and `blower.modeType=13, level=0`. At 11:05:10 the app showed the iHub-4AC online/on, iHub-Pro "Not connected", circulation fan "Manual mode / OFF" and exhaust fan "Environment mode / OFF".
- **Dehumidifier.** The operator confirmed its physical presence. No dedicated dehumidifier status appeared in the four complete radio telegrams or in the two follow-up readings. The outlet number and control line were still unknown during the morning measurement. The confirmed evening assignment is given below. During the later inspection the Android GATT channel stayed closed even after a normal refresh and search. [Port assignment](../docs/PORT_ROLES.md)
- **Rules, schedules and alarms.** During the second block, day start 08:00, night start 20:00, temperature targets 26/22 °C and deadband 3 °C were visible. No active plant schedule. The app showed the manual and timer-controlled light mode, temperature limits 16/32 °C and humidity limits 40/90 %. In the hourly view, live values were visible, while min/max/mean showed dashes. Time transitions, triggered alarms, push, long-term history and token expiry cannot be derived from these readings.
- **Sensors and inventory.** Temperature, humidity and VPD were verified through the app and over radio. CO₂, PPFD and substrate values showed `--` in the dashboard. The vendor inventory listed the controller activated through the app with `isNetDevice=false` and `connectStatus=0`. These fields do not replace a radio measurement.
- **Power and migration.** The original firmware remained unchanged, and the controller stayed powered. Restarting the Pi reader program succeeded twice during the WAN block window. Behavior after power loss, offline first activation, device backup, restoration and the actual electrical bus assignment were not tested.

## After connecting three loads to the iHub-4AC

The operator confirmed the wiring. The dehumidifier was connected to O1 and the humidifier to O2. The dehumidifier was additionally connected to the controller's accessory bus. The humidifier had only the mains connection at O2. The operator confirmed this assignment after checking the app and correcting his first statement. The LED grow lamp was connected to O3 solely through its mains plug. The Pi subscribed to `ff01` on the same controller and checked the device ID, success code and advancing device time. The measurement process was only allowed to open Unix, Bluetooth and Netlink sockets. To verify the accessory detection, the keys from the complete JSON payloads were captured before the CLI's filtering.

| Received (UTC) | Outlet O1 / O2 / O3 / O4 | Exhaust fan | Temperature | Relative humidity | VPD |
|---|---|---|---|---|---|
| 19:12:11 | 0 / 0 / 0 / 0 | on, level 25 | 24.2 °C | 45.4 % | 1.65 kPa |
| 19:12:17 | 0 / 0 / 0 / 0 | on, level 25 | 24.2 °C | 45.5 % | 1.65 kPa |
| 19:12:23 | 0 / 0 / 0 / 0 | on, level 25 | 24.2 °C | 45.6 % | 1.64 kPa |

All three `getDevSta` messages arrived as single notifications of 442 payload bytes each at MTU 500. Under `data` there were exactly `alarmLast`, `blower`, `fan`, `light`, `light2`, `ps4` and `sensor`. `humidifier` and `dehumidifier` were thus already missing on the wire. O1 still reported `modeType=3`, the exhaust fan `modeType=13`. Both light channels and `fan` reported level 0. The two separately validated system messages at 19:14:55 and 19:15:03 confirmed 3.8/V54 and `bluetooth.isConnect=1`.

Two further complete messages at 19:31:14 and 19:31:20 UTC contained the same seven groups. They were 441 and 442 bytes long and still showed four switched-off relays and exhaust fan level 25. For this measurement the tablet released its Bluetooth connection.

The finding applies to the reported initial position of all four relays. The power consumption and supply of the two humidity devices were not measured independently. In this wiring, the lamp is observed at its assigned relay. The separate fields `light` and `light2` describe the light control ports on the controller. [Port roles and accessory bus](../docs/PORT_ROLES.md)

### Comparison after manual activation

From 19:38:45 to 19:39:03 UTC, four further messages showed all four relays off and the same seven groups. The operator then activated O1, O2 and O3 in manual mode of the vendor app. The Pi read the controller directly over BLE. The tablet had released its connection for the comparison.

| Received (UTC) | O1 / O2 / O3 / O4 | `data.dehumidifier` | `data.humidifier` |
|---|---|---|---|
| 19:39:59 | 1 / 1 / 1 / 0 | `{"modeType":4,"level":0}` | missing |
| 19:40:05 | 1 / 1 / 1 / 0 | `{"modeType":4,"level":0}` | missing |
| 19:40:11 | 1 / 1 / 1 / 0 | `{"modeType":4,"level":0}` | missing |

The three unframed messages, each 467 bytes long, differed from the initial measurement by the added dehumidifier block and the three relay positions. The operator saw the dehumidifier in his app at the same time. The dehumidifier lacked the field `on`. Level 0 and mode code 4 are the reported values. The actual compressor activity was not measured. Both light control channels kept reporting level 0, even when the relay of the LED lamp at O3 reported on. For this switching operation, the operating path from the operator's statement and the independent BLE return channel are established.

### Remote switching of outlet O3

In the target dashboard, the A11 showed the entry "Dehumidifier / Environment mode / OFF". In the iHub detail view, O1–O3 were on in manual mode and O4 was OFF. An operating process on the PC opened the card "3 - Outlet" on the A11, checked the vendor app's open GATT channel to the target, and pressed "Switch" once per desired change.

| Action (UTC) | App acknowledgment | Independent Pi measurement O1 / O2 / O3 / O4 |
|---|---|---|
| 19:46:09, switch O3 off | 19:46:17, O3 OFF | 19:46:40 and 19:46:46, `1 / 1 / 0 / 0` |
| 19:48:10, switch O3 on | 19:48:18, O3 On | 19:49:16 and 19:49:22, `1 / 1 / 1 / 0` |

The Pi received fresh messages after the A11 released the Bluetooth connection. The first reading after switching back on yielded no usable line, the repetition yielded two. For the dehumidifier and exhaust fan, the controller reported the same values as before the switching. Wi-Fi and mobile data of the A11 were switched on during these two app actions. The test establishes both the operability of O3 and the BLE return channel. The light output itself is not contained in the telegrams.

### Central humidity targets and environment mode

In the evening the climate menu showed a day target of 65 %, a night target of 50 % and a deadband of 10 percentage points. Day start was 08:00, night start 20:00 according to the app. In the card of the bus dehumidifier there were environment mode, level "Low", 75 % to switch on and 65 % to switch off during the day, 60 % and 50 % at night. In timer mode this device card showed start time, end time and level. In cycle mode it showed start time, run time, pause duration, loop count and level. For the verification the compressor stayed in its previous control operation.

The individual card of the free outlet O4 offered manual, timer-controlled, cyclic and environment mode. In the timer there were five separately activatable phases with repeat selection. In cycle mode there were start time, run time, pause, loop count and repeat. The environment roles "Humidify" and "Dehumidify" showed the same limits derived from the global target as the climate menu. [Thresholds and connection variants](../docs/PORT_ROLES.md#who-controls-the-humidity)

| Test on 22 Nov 2026 (UTC) | Observation |
|---|---|
| Day target 65 → 66 with Wi-Fi and mobile data off, only "Confirm" in the number picker | The app showed 66 % in the form. After a connection change the original 65 % appeared there again. |
| 20:05:09, same attempt with "Save" below the climate chart | Before pressing, both IP radio paths were off, Android reported no active default connection and the GATT channel to the target was open. After a new BLE connection, the dehumidifier card showed day 76/66 and night 60/50 at 20:06:23. The global form showed 66/50 with deadband 10. The counter-reading on the tablet was made with the IP network available again. |
| 20:06:47, reset | The day target was set back to 65 % and applied through "Save". Night target and deadband remained at 50 and 10 %. |
| 20:07:42, activate environment mode on O4 without IP | With Wi-Fi and mobile data off, no Android default connection and the target GATT open, the existing environment role "Raise temp" was activated on the unoccupied outlet. The A11 then released Bluetooth. The independent, IP-blocked Pi read `O4={"on":0,"modeType":3}` at 20:08:01 and 20:08:07. Wi-Fi and mobile data of the A11 were only restored from 20:08:23. The app later showed "Environment mode / OFF". |
| 20:12:20 to 20:12:34, reset O4 | After switching on once, the app showed "Manual mode / On", then "Manual mode / OFF". O1–O3 continued to show "Manual mode / On". |

At the outlet, the environment role "Raise temp" reported mode 3 in this test, while the bus dehumidifier reported its environment mode as 4. At 20:05:46 and 20:05:52 the regular Pi reader with `--bus-groups` returned `ps4, light, light2, blower, fan, dehumidifier`. A humidifier was only connected for power supply at this time. A complete time-based or humidity-based switching cycle at the load was not forced in this measurement series.

### Reference app and Raspberry Pi as the only counterpart

The HCI capture of the owner's tablet contained an LE connection setup assigned to the target address, six writes to `ff02` and two application acknowledgments for `setConfigField`. The configuration response on `ff01` confirmed, after the reset, humidity targets 65/50 and deadband 10 in the firmware data as well. Level and mode of the dehumidifier, the mode of O4 and the day/night times were checked on the same original bytes with the project decoder. [Frames and configuration fields](PROTOCOL.md#5-configuration-and-write-channel)

After the app was closed, the Pi ran alone. Between 20:18:36 and 20:19:31 UTC, ten valid device messages and seven valid system messages arrived. All ten device messages delivered four relays, finally O1–O3 on, O4 off and dehumidifier mode 4 / level 0. The Pi received no configuration response in this interval. A position change triggered by the Pi and a Pi query of all stored modes remain open. On the A11, the HCI recording was ended, the original state of the radio connections was checked and a display timeout of ten minutes was set.

At 20:23:52 and 20:23:58 UTC the regular direct reader confirmed the same four relays and the dehumidifier in a new connection. The second message contained 24 °C, 53 % RH, 1.4 kPa VPD and the day flags `isDayEnvTarget=0`, `isDaySensor=1`. A separate call with `--config --count 1 --duration 21` between 20:26:35 and 20:26:58 ended with code 2 (timeout) and without a configuration line. IPv4 and IPv6 were blocked for both Pi measurement processes.

### Android emulator with the Pi's radio adapter

At 20:42:50 UTC the physical Pi adapter saw advertising from the assigned MH-CB43. At 20:43:14 the LE connection on the Pi and the open GATT channel of the original app in the emulator followed. The dashboard showed 24.0 °C, 51.7 % RH, 1.44 kPa and 25 % exhaust fan. After switching off Wi-Fi and mobile data in the Android guest, its connectivity service reported `Active default network: none`. ADB and the HCI forwarding kept running on the operator PC outside the guest. The Pi captured the **received** `ff01` responses of its own controller. O4 was unloaded, O1–O3 reported On throughout.

| UTC on 22 Nov 2026 | Operation and feedback |
|---|---|
| 20:46:35 to 20:48:45 | O4 manual On. `setConfigField`, code 200, was followed by `getDevSta` with `O4.on=1`. After a new GATT setup, the configuration at 20:48:07 contained `O4.mOnOff=1`. Off was followed by code 200 and `O4.on=0`. |
| 20:50:36 / 20:51:53 | Timer phase 1 activated, 08:00–20:00 daily. Code 200 was followed by `on=0, modeType=1`. In the fresh connection `timePeriod` contained five phases. Phase 1 had `enabled=1, startTime=28800, endTime=72000, weekmask=127`. The four others did not contain `enabled`. |
| 20:53:19 / 20:53:46 | Cycle from 00:00, one second on, one second pause, one repetition, daily. Code 200 was followed by `on=0, modeType=2`. A new connection confirmed mode, repetition and day mask. |
| 20:54:01 to 20:54:25 | Reset to manual On and then Off. The relay last reported `on=0` without `modeType`. After reconnecting, the configuration contained inactive program parameters including `cycleTime.openDur=1, closeDur=1, times=1, weekmask=127`. The humidity targets were at 65/50 %, deadband 10. |
| 20:58:26 | Emulator ended, Pi adapter back with the local BlueZ. With the IP network blocked, the installed direct reader returned 24.1 °C, 50.4 % RH, 1.49 kPa, relays 1/1/1/0 and dehumidifier mode 4, level 0. |
| 21:03:54 / 21:04:09 | Second start through the bundled launcher. `app_outlet.py` switched O4 on and off. HCI reception on the Pi confirmed both relay values with the guest IP network switched off. The preceding cold start of the app without a default network showed an empty device list. After the guest network returned and the app was restarted, the known device appeared without re-entering the password. |
| 21:07:24 / 21:08:17 | O4 programmed to a cycle. Start 22:13 local time, run 18 s, pause 12 s, one pass. After a new BLE connection the controller returned `startTime=79980, openDur=18, closeDur=12, times=1, weekmask=127`. |
| 21:13:01 / 21:13:19 | Emulator and vendor app were ended and the HCI forwarding was torn down. With the IP network blocked, the directly connected Pi received, in a series of 57 fresh messages, the transition of `O4.on` from `0` to `1` and back to `0`, in mode 2 each time. The device time was 21:13:00 and 21:13:18 UTC. O1–O3 reported On. O4 was unloaded, and the observation applies to the relay position reported by the controller. |
| 21:19:02 / 21:20:14 | The installed configuration reader on the Pi read, on a new connection setup, five timer phases and the active cycle with 18 seconds on and 12 seconds pause. After returning to manual Off, the fields `modeType` and `mOnOff` were missing at O4. The live status reported `O4.on=0`. The inactive timer and cycle draft was still stored. |
| 21:23 to 21:26 | The climate CLI operated the English original app through the Pi adapter. At 21:24:50 the Pi confirmed, from a new connection, the day targets 27 °C and 66 % RH. After the reset, a further connection at 21:26:14 confirmed 26 °C and 65 % again. Night targets 22 °C and 50 %, deadbands 3 °C and 10 percentage points. All evaluated configuration fields matched the state before the climate change. The Android guest had no default network during the write and read-back attempts. |
| 21:27:10 / 21:27:17 | In the English emulator, the light CLI operated the unoccupied light channel 1. The level sent by the controller changed from 0 to 10 and back to 0. Light 2 stayed at 0, the relay O3 for the lamp reported On. |
| 21:28:45 | Emulator and forwarding ended. With the IP network blocked, the standalone Pi reader returned 23.9 °C, 49.8 % RH and 1.49 kPa, outlets 1/1/1/0, exhaust fan level 25 in mode 13, bus dehumidifier level 0 in mode 4. The Pi adapter was switched on, the temporary radio unit was removed. The production Z-Wave service ran with the same process ID and zero restarts. |

The machine with the emulator and the signed-in app belong to the tested write path. In operation, the standalone reader on the Pi works without either. [Starting and tearing down the setup](../docs/EMULATOR.md)

### Pi standalone operation and fresh configuration retrieval

On 22 Nov 2026 at 21:45 UTC the Pi read all six characteristic declarations again. A normal GATT read of the GAP device name returned `MH-CB43`. None of the vendor-specific characteristics carried the read bit. The event reader then ran on the Pi without an emulator. Its measurement process could only open Unix, Bluetooth and Netlink sockets.

| UTC | Result |
|---|---|
| 21:48:30.872–21:53:08.422 | One BLE connection, 75 fresh messages, of which 46 `getDevSta`, 29 `getSysSta` and 0 `getConfigFile`. Five device timestamps occurred in both message types. In all 46 device messages, O1–O3 were On, O4 Off, the bus dehumidifier in mode 4/level 0 and the exhaust fan in mode 13/level 25. |
| 21:54:59.117 | Cross-check through the signed-in original app in the emulator. After loading the device overview, the guest was set offline again. Before the target card was selected there was no open app channel to the device. On the new connection the Pi read a fresh configuration with 26/22 °C, deadband 3 °C, and 65/50 % RH, deadband 10 percentage points. |
| 22:00:29.698 / 22:00:42.395 | Two consecutive calls of `app_gateway.py --config-from-pi` each received the configuration on a new BLE connection. The device times differed by 13 seconds. All configuration fields output matched the cross-check. The Android guest network was still off. |

The subsequent switch from the dashboard to the device list left the GATT channel in the emulator open for at least eight seconds. For another fresh configuration response, the Pi must already be observing the next connection setup. [Retrieving the configuration with the app](README.md#read-the-configuration-while-the-emulator-link-is-running)

### Humidity roles on the free O4

On 22 Nov 2026 the original app, through the Pi radio adapter, programmed two all-day environment roles on O4 one after the other. The Android guest had no default network connection during these tests. No load was connected to the free O4. The other three outlets reported On.

| UTC | Action and controller feedback |
|---|---|
| 22:02:54.972 / 22:03:48.148 | For humidify, `setConfigField` arrived with code 200. The live status reported O4 Off, mode 4. The new BLE connection confirmed `modeType=4, humiAdd=1` in O4. |
| 22:04:15.041 / 22:05:06.494 | For dehumidify, code 200 also arrived and mode 4 in the live status. The new connection confirmed `modeType=4, humiAdd=2`. In the remaining settings output there was no deviation from the state before the test. |
| 22:06:14.306 / 22:07:10.735 | After the reset, the live status showed O4 Off in manual mode. In the fresh configuration `modeType` and `mOnOff` were missing. The last chosen role value `humiAdd=2` remained stored as an inactive setting. |
| 22:09:03.157 / 22:09:31.457 | The published tool `app_outlet.py --humidity-role humidify` programmed O4 and received `modeType=4, humiAdd=1` on a new connection. The repetition read the active role again and returned `write_sent: false`. |
| 22:10:03 / 22:12:23.924 / 22:12:57.977 | When switching to dehumidify, the windowless QEMU process on the PC ended with SIGSEGV. The call ended without a confirmed read-back value. After restarting the emulator, the device overview was briefly loaded with the guest network. The fresh offline cross-check returned `modeType=4, humiAdd=2`. The repeated CLI call also recognized the stored role and sent no second set command. |
| 22:14:21.750 | Final configuration after reset to manual Off. Only the inactive value `humiAdd=2` at O4 differed from the settings decoded before the test. |
| 22:14:55.079–22:15:13.160 | Emulator ended. The installed direct reader received four device messages and two system messages without an IP network. Last values 23.5 °C, 50.4 % RH, 1.44 kPa, O1–O3 On, O4 Off, exhaust fan level 25 and bus dehumidifier level 0. The production Z-Wave service ran with the same process ID and zero restarts. |

At a target of 65 % during the day, the app showed a start below 55 % for humidify and a start above 75 % for dehumidify, with stop at 65 % in each case. At night with a target of 50 %, the start limits were 40 % and 60 % respectively. A measurement of the behavior at the exact limit value and of the real power consumption of a load is still outstanding. [Implications for the wiring](../docs/PORT_ROLES.md#who-controls-the-humidity)

## Software acceptance test

During the cross-check for the Git version, the Pi again returned two messages with MTU 500 at **12:08:55 and 12:09:01**. Temperature 24.7 °C, relative humidity 59.1 and 59.2 % respectively, VPD 1.27 kPa each time. O1 was on, O2–O4 were off, the exhaust fan reported mode 13 and level 0, both light outputs level 0. The measurement process was blocked for IPv4/IPv6. A display timeout of 600,000 ms was set on the tablet. An app radio connection to the target was closed before this run.

The offline tests can repeat this radio sequence with different GATT handles, fragmented messages and simulated errors. The original hardware measurements are dated above. [Test procedure for a fresh clone](../docs/OFFLINE.md)

## Mode switching on 23 November 2026

The MH-CB43 with firmware 3.8 and Mars Hydro 2.2.0 was tested in the Android emulator on `pc.example`. The Pi `raspberrypi.example` provided the radio adapter. On the cold start without a guest network, the device overview stayed empty. After a brief load with virtual mobile data, the guest network was switched off again. During the set attempts Android reported `Active default network: none`. The set attempts ran on outlet O4, which is documented as unoccupied.

At 07:18:39 UTC the controller confirmed, on the first attempt, the timer activation with `setConfigField`, code 200. The next status contained `modeType=1, on=1`. A fresh connection confirmed the stored setting at 07:18:52 UTC. The windowless emulator then ended with SIGSEGV. After the restart in window mode, O4 still reported the timer. At 07:21:50 UTC manual Off was confirmed again by a configuration response.

On the connection assigned to the own controller, the HCI monitor saw two ATT Write Requests to `ff02` with 422 and 166 bytes of attribute data in frame variant 2 each time humidify, timer and cycle were selected. The controller acknowledged each fragment at ATT level. Between the set attempts, four shorter requests with 86 bytes of attribute data each were seen on fresh connections. The commands can be distinguished by the read-back. In the capture, the three operating modes produced the same frame lengths. [Write channel and application acknowledgment](PROTOCOL.md#5-configuration-and-write-channel)

| Read-back (UTC) | CLI call for O4 | Confirmed state |
|---|---|---|
| 07:23:58.864 | `--humidity-role dehumidify` | Environment mode, `modeType=4`, `humiAdd=2`. |
| 07:24:43.938 | `--mode timer` | `modeType=1`, stored phase daily from 08:00 to 20:00. |
| 07:24:56.737 | `--mode timer` | Same stored operating mode, `write_sent: false`. The HCI monitor saw only the short requests for the connection setup. |
| 07:25:42.365 | `--mode cycle` | `modeType=2`, stored from 22:13, 18 s on, 12 s pause, one pass. |
| 07:26:27.206 | `--mode manual-on` | Manual, `mOnOff=1`. |

At 07:26:43 UTC the app confirmed the manual Off position after `--state off`. The following configuration retrieval returned the same decoded fields as before the CLI test. The switch to manual On also produced two ATT writes of 422 and 166 bytes. [Calling the mode selection](README.md#change-the-operating-mode-of-an-outlet)

## Exhaust fan timer and light outlet on 23 November 2026

On the O3 card of the Mars Hydro app 2.2.0, Manual, Timer, Cycle and Environment mode were visible. The device types in environment mode were raise or lower temperature, humidify or dehumidify, and two CO₂ roles. For the lamp connected to the mains relay, the app offered up to five run phases and a repeat selection in the timer. In this test round, O3 was only read. Over BLE, O1–O3 reported On and O4 Off. The configuration showed environment mode for the bus dehumidifier and manual On for O2. [Port roles](../docs/PORT_ROLES.md)

Before the exhaust fan test, the combined temperature/humidity environment mode was active (`blower.modeType=13`, wind level 25 %, standby off). At this time the Pi reported the exhaust fan as off. The app was connected in the Android emulator with the Pi's radio adapter. During the write attempts the Android guest had no default network connection.

| UTC | Observation |
|---|---|
| 07:53:28 | After the app command for 18:00–19:00 and 30 %, a new BLE connection confirmed `modeType=1`, `maxSpeed=30` and an active phase with `startTime=64800`, `endTime=68400`, `weekmask=127`. The schedule was in the future at this time. |
| 07:54:49 | After the reset, the controller confirmed environment mode and 25 % again. The most recently programmed time window remained stored as an inactive setting. |
| 07:57:10 | In the CLI test with 08:00–20:00 and 30 %, the BLE live status reported `modeType=1`, `on=1`, `level=30`. O1–O3 reported On and O4 Off. |
| 07:57:41 / 07:57:58 | The new connection confirmed timer, time window and 30 % in `app_exhaust.py`. The repeated call reported `write_sent: false`. |
| 07:58:45 | Back in the combined environment mode, the fresh configuration confirmed `modeType=13`, `maxSpeed=25`, `mOnOff=1` and `mLevel=25` again. The time window 08:00–20:00 remained stored as an inactive timer setting. The remaining decoded device and climate settings matched the initial state. |
| 07:59:26 / 07:59:32 | After the emulator ended, the Pi received `modeType=13`, `level=0` twice in direct operation, plus O1–O3 On and O4 Off. On `raspberrypi.example` the adapter was back with BlueZ. The Z-Wave service ran with the same process ID and zero restarts. |

The app's wind level is in the configuration under `device.blower.maxSpeed`. In the queried phase, `brightness=25` remained next to it. At an app wind level of 30 %, the running exhaust fan channel reported `level=30`. The measurement captures the actuating state reported by the controller. [Setting mode and time window via CLI](README.md#set-the-exhaust-fan-by-time-of-day-and-percentage-level)

## Exhaust fan environment strategies on 23 November 2026

On the connected exhaust fan channel `blower`, with the Android guest network switched off, the three environment strategies offered in the app menu were written. Each time the Pi confirmed strategy and `maxSpeed` on a new BLE connection.

| UTC of the read-back | Selection in Mars Hydro 2.2.0 | `modeType` | `maxSpeed` |
|---|---|---|---|
| 08:08:21 | Humidity Priority | 8 | 30 % |
| 08:09:10 | Temperature Priority | 7 | 25 % |
| 08:09:35 | Temperature & Humidity | 13 | 25 % |

After the reset to the combined environment mode at 25 %, the exhaust fan configuration matched the initial state. Climate targets and iHub configuration matched in the read-backs. The measurement confirms the stored setting. Triggering the climate thresholds was not part of this test. [CLI call for the environment mode](README.md#set-the-exhaust-fan-in-environment-mode)

The subsequent CLI run confirmed humidity priority at 30 % at 08:11:36 UTC. The repeated call at 08:11:49 UTC reported `write_sent: false`. At 08:12:53 UTC the controller confirmed temperature priority at 25 %, and at 08:13:33 UTC the combined mode at 25 % again. The next fresh read-back at 08:13:47 UTC matched the initial state in all decoded fields.

## Configuration retrieval in the HCI capture on 23 November 2026

From 08:18:33 to 08:18:53 UTC the Pi received four `getDevSta` and three `getSysSta` over `hci0` at MTU 500. Android had been ended. The measurement process ran in a transient systemd unit with `IPAddressDeny=any` and the socket families `AF_UNIX`, `AF_BLUETOOTH`, `AF_NETLINK`. The controller reported firmware 3.8.

For the HCI comparison, the Android emulator took over the Pi adapter. After the target card was loaded, Wi-Fi and mobile data were off in the guest. `btmon` ran on `hci0` before each new app connection setup. The analysis assigned the LE connection handle through the target address and reassembled ACL fragments per direction. It counted ATT Write Requests to `0x002d` and responses from `0x002a`, checked frames and CRC and compared the payload bytes of the requests in memory. It output methods, codes and frame data.

| UTC of the configuration response | Observation |
|---|---|
| 08:24:05 and 08:24:19 | Four acknowledged FF02 write frames of variant 2 each. Each has 86 attribute bytes, of which 64 are payload bytes. The fourth is followed by `getConfigFile` with code 200. The first request differs between the connections, the three following are byte-identical in each case. |
| 08:24:52 and 08:25:05 | Same frame and CRC findings. The response to the first write frame is `setTimeSync` with code 200. `getDevSta`, `getSysSta` and `getConfigFile` follow in this series after the second, third and fourth frame. |

In all four observed connections, SMP and HCI events for the change of link encryption did not occur. Spontaneous status messages can slip in between the responses. Whether `setTimeSync` or the status requests are required before `getConfigFile` is not shown by the order alone. The app test opened the target card for the configuration retrieval. It triggered no climate, relay or exhaust fan change. [Protocol finding](PROTOCOL.md#5-configuration-and-write-channel)

At 08:26:00 UTC the emulator was ended and the Pi received directly again. For the exhaust fan, the controller reported mode 13 at level 0 as well as O1–O3 On and O4 Off. The Z-Wave service on `raspberrypi.example` ran during the test with process ID 2869 and zero restarts.

## Regular BLE pairing on the Pi with firmware 3.8

On 23 Nov 2026 at 08:40:27 UTC the Pi natively read 24.7 °C, 60.1 % RH, the day flags, exhaust fan mode 13 at level 0 as well as O1–O3 On and O4 Off. The controller reported firmware 3.8. In the following LE scan, the GATT service query confirmed `1800`, `1801` and `00ff` at the public target address.

The Pi attempted a regular pairing with BlueZ 5.66 and the `DisplayYesNo` agent. The HCI capture showed an SMP Pairing Request sent by the Pi. No Pairing Response appeared in the observation window. The Pi then sent Pairing Failed itself with reason `0x08`. BlueZ then reported `Paired=no`, `Bonded=no` and `Connected=no`. The attempt produced no BLE bond and no new way for the native configuration retrieval. [BlueZ Device API](https://github.com/bluez/bluez/blob/5.66/doc/device-api.txt) · [Previous protocol analysis](../docs/FIRMWARE_ANALYSIS.md#command-structure-in-the-app-and-decryption-in-the-reference-image)

At 08:45:43 and 08:45:47 UTC the Pi again received `getDevSta` and `getSysSta` directly. The LE search had ended. The Z-Wave service ran with process ID 2869 and zero restarts.

## Native configuration retrieval on 21 December 2026

On 21 Dec 2026 the Pi `raspberrypi.example` sent a self-generated command to the controller for the first time. Android, the emulator and the vendor app were not involved. The command was the read request `getConfigFile` for its own device ID, encrypted according to the [described method](PROTOCOL.md#54-encryption-of-the-commands). It changed no setting.

A measurement script ran over SSH on the Pi and drove `gatttool` from BlueZ 5.66 on `hci0`. Nothing was installed on the Pi. The measurement process ran without the socket restriction of earlier runs. The operator PC generated the frame.

| Step | Observation |
|---|---|
| Connection | ATT MTU 500. `ff01` at value handle `0x002a`, CCCD `0x002b`, `ff02` at value handle `0x002d`. |
| Command | One ATT Write Request with 86 bytes of attribute data, of which 64 bytes ciphertext, frame variant 2. The controller acknowledged the write. |
| Response | `getConfigFile` with code 200 and `data.configFile`. 1,849 bytes of JSON in five fragments of variant 1 with 422, 422, 422, 422 and 271 bytes. Fragment and content CRC matched. |
| Afterwards | In twelve seconds, two `getDevSta` of 519 bytes each and two `getSysSta` of 670 bytes each, in two fragments each. `getSysSta` reported firmware 3.8 and the device time 07:06:56 UTC. |

No other write to `ff02` preceded the command. The responses arrived unencrypted. At 519 bytes the device message was longer than in November and therefore arrived fragmented.

After the run, no BLE connection was open on the Pi. The Z-Wave service reported `active`. A native set command was not sent in this measurement.

## Native write command on 21 December 2026

Subsequently the Pi sent the first self-generated write command with the same measurement script. It read the configuration beforehand. Outlet O4 was now On in manual mode, unlike in November. The test therefore changed a stored value without any effect at the relay: the pause duration `cycleTime.closeDur` of O4's inactive cycle program. [Command form](PROTOCOL.md#55-write-command-setconfigfield)

| UTC | Command from the Pi | Controller response |
|---|---|---|
| 07:15:20 | `setConfigField` with `closeDur=13`, 166 bytes of attribute data | `setConfigField`, code 200, `msg="ok"`. Four seconds later `getConfigFile` on the same connection returned `closeDur=13`. |
| 07:15:47 | `getConfigFile` on a new connection | `closeDur=13`, `mOnOff=1`, no `modeType`. |
| 07:16:03 | `setConfigField` with `closeDur=12` | Code 200. `getConfigFile` returned `closeDur=12` again. |
| 07:16:23 | `getConfigFile` on a new connection | The entire content of `data.configFile` was equal to the state before the test. |

All eight device messages during the test reported `O4.on=1` without `modeType`. According to the controller's messages, the relay did not switch. What is verified is therefore the changing of a stored numeric value. A native switching operation, a mode change and the removal of a field are outstanding.

On this day the configuration showed O3 in the timer from 08:00 to 20:00, the exhaust fan in mode 8 and a humidifier on the bus. After the run, no BLE connection was open on the Pi, and the Z-Wave service reported `active`.

## Native humidity target on 21 December 2026

The second native write test changed an effective setting: the daytime humidity target `target.humi.targetDay`. Beforehand, the controller returned the targets 65 % by day and 40 % at night with an 8 percentage point deadband. The controller regulated according to the day target (`isDayEnvTarget=1`). Setup and measurement script were the same as for the [first write command](#native-write-command-on-21-december-2026).

| UTC | Command from the Pi | Controller response |
|---|---|---|
| 07:21:04 | `setConfigField` with `keyPath` `["target","humi","targetDay"]` and `targetDay=66` | `setConfigField`, code 200, `msg="ok"`. Four seconds later `getConfigFile` on the same connection returned 66. |
| 07:21:24 | `getConfigFile` on a new connection | `targetDay=66`, `targetNight=40`, `deadband=8`. |
| 07:21:39 | `setConfigField` with `targetDay=65` | Code 200. `getConfigFile` returned 65 again. |
| 07:21:59 | `getConfigFile` on a new connection | The entire content of `data.configFile` was equal to the state before the test. |

The changed target applied for 35 seconds. During this time the measured humidity was 66.0 to 66.3 %. Humidifier and dehumidifier reported mode 4 with level 0 throughout, the exhaust fan mode 8 with level 0. An effect of the changed target on the control was not to be expected in this window and was not observed. Acceptance, storage and reset of the value are established.

After the run, no BLE connection was open on the Pi, and the Z-Wave service reported `active`.

## Acceptance test of ble_command.py on 21 December 2026

The package tool `ble_command.py` ran on the device for the first time. The Pi `raspberrypi.example` executed it with `aes128.py` and `ble_status.py` from a temporary directory. The key file was generated beforehand by `tools/firmware_info.py --key-file` from the reference image 4.4. After the run, the directory and the key file were removed from the Pi again. [Invocations](README.md#send-native-commands)

| UTC | Invocation | Result |
|---|---|---|
| 07:37:21 | `--config --raw` | Return value 0, MTU 500, humidity targets 65/40 with deadband 8. |
| 07:37:23 | `--set target.humi.targetDay 66` | `before=65`, `write_sent=true`, `code=200`, `after=66` from a new connection, `confirmed=true`. |
| 07:37:27 | Same call again | `before=66`, `write_sent=false`. The tool sent no write command. |
| 07:37:29 | `--set target.humi.targetDay 65` | `before=66`, `code=200`, `after=65`, `confirmed=true`. |
| afterwards | `--config --raw` | The raw `configFile` was equal to the state before the acceptance test. |

A path that the configuration does not contain ended after reading with return value 2 and without a write command. The path `device.dehumidifier.level` was rejected by the tool before the connection setup. The pause of 1.5 seconds before the read-back was sufficient for the new connection setup in both write runs.

The humidity target stood at 66 % for about six seconds. What is accepted is therefore the configuration retrieval and the setting of a single number. Responses of frame variant 2 from firmware 4.4 did not occur on the device with 3.8. After the run, no BLE connection was open on the Pi, and the Z-Wave service reported `active`.

## Native switching on 21 December 2026

The Pi `raspberrypi.example` switched by itself for the first time with the measurement script. It sent `setConfigField` with the whole actuator object, just as the vendor app does. Setup and measurement script corresponded to the [first write command](#native-write-command-on-21-december-2026). The controller was the MH-CB43 with firmware 3.8. Manual On means `mOnOff=1`, manual Off means that the field `mOnOff` is missing from the object. [Command form](PROTOCOL.md#55-write-command-setconfigfield)

| UTC | Command from the Pi | Response and observation |
|---|---|---|
| 07:42:32 | `keyPath ["device","light"]`, `light={"mLevel":10,"mOnOff":1}` | Code 200. Three device messages with `light={"on":1,"level":10}`. `getConfigFile` returned `{"mLevel":10,"mOnOff":1}`. |
| 07:42:55 | `light={"mLevel":10}` | Code 200. Three device messages with `light={"level":0}`. The configuration returned `{"mLevel":10}`. |
| 07:43:23 | `keyPath ["device","ps4","O4"]`, object of O4 without `mOnOff`, all other fields unchanged | Code 200. Four device messages with `O4={"on":0}`. The configuration contained no `mOnOff`. |
| 07:43:44 | Same object with `mOnOff=1` | Code 200. Three device messages with `O4={"on":1}`. |

Afterwards the entire `configFile` was equal to the state before the switching tests. O4 was off for about 21 seconds. The command for O4 needed two write frames because the ciphertext was more than 400 bytes long. The controller reassembled them and replied with code 200.

Light output 1 was unoccupied. What is connected to O4 was not observed. What is established is the relay position reported by the controller and the reported level of the light channel, not any effect on a load.

## Acceptance test of the bridge on 21 December 2026

The bridge `ble_bridge.py` ran on the device, against a real broker and a real Home Assistant. The controller was the MH-CB43 with firmware 3.8, and the bridge ran on the Pi `raspberrypi.example`. [Guide](../docs/HOMEASSISTANT.md)

**Installation.** On the Pi, `aes128.py`, `ble_command.py`, `mqtt_lite.py` and `ble_bridge.py` were in `/opt/icontrol/`. `ble_status.py` was already there in an identical version. In `/etc/icontrol/` (mode 700) were `bridge.conf`, `ble.key` and `mqtt.password`, each with mode 600. The unit `tools/icontrol-bridge.service` was placed unchanged in `/etc/systemd/system/`. The broker was the Mosquitto add-on of Home Assistant on another machine in the LAN, port 1883 without TLS, with its own login. The configuration set `switchable_outlets = O4`, `light_switchable = yes` and `config_interval_s = 300`.

| Run | Result |
|---|---|
| `--execute --once` as root | MQTT connected, BLE connected with MTU 500, first device status received, status `online`. The bridge then disconnected cleanly. Return value 0. |
| Service with the bundled unit including hardening (`ProtectSystem=strict` and further options) | State `active`, no restarts. `gatttool` ran under this hardening. |

**Commands over the real broker.** An MQTT test client sent the commands. The time counts from the start of the observation at 08:20:12 UTC. The device times of the results lay between 1797841218 (08:20:18 UTC) and 1797841275 (08:21:15 UTC).

| Time in s | Command | Result |
|---|---|---|
| 5.0 | `set/number/humidity_day` = 66 | After 1.1 s, `result` reported `ok`, `write_sent=true`, `before=65`, `code=200` and `after=66`. The bridge republished `config`. |
| 15.3 | Same command again | `ok`, `write_sent=false`. |
| 22.2 | `set/number/humidity_day` = 65 | `ok`, `code=200`, `after=65`. |
| 30.2 | `set/switch/light1` = ON | After 1.0 s the state showed `light1_on=ON` and `light1_level=10`. `result` reported `ok` with `code=200`. |
| 48.0 | `set/switch/light1` = OFF | After 0.9 s the state showed `light1_on=OFF` and level 0. `result` reported `ok` with `code=200`. |
| 60.1 | `set/switch/outlet_o3` = ON | Rejected with "Outlet O3 is not enabled for switching commands". The bridge sent no write command. |
| 63.1 | `set/number/temp_day` = 99 | Rejected with "Value outside 10 to 40". The bridge sent no write command. |

The state arrived about every six seconds. The switch `outlet_o4` was not operated through the bridge, only light 1. Switching O4 is only established with the measurement script ([Native switching](#native-switching-on-21-december-2026)).

**BLE disconnect.** At 08:22:36 UTC the `gatttool` process of the running bridge was terminated on the Pi. The bridge immediately reported status `offline`, rebuilt the BLE session after 5 s and was `online` again after 8 s (MTU 500). The service did not restart in the process. The disconnect has thus been tested once on the real system.

**Keepalive bug found and fixed.** At 08:22:46 UTC the bridge rebuilt the MQTT connection and reported a keepalive timeout. The cause was the custom MQTT client: it sent a PINGREQ only if it had itself sent nothing for 30 seconds. The bridge, however, publishes a state every six seconds. So no response ever came from the broker, and after 90 seconds without receiving anything the connection was considered lost. The client now schedules the PINGREQ based on the last receipt. A test covers the case. The corrected version has been running on the Pi since 08:23:57 UTC. In the first three minutes afterwards, no connection loss occurred. A run over several hours is outstanding.

**Discovery at the broker.** The bridge published 25 entries.

| Type | Entities |
|---|---|
| `binary_sensor` | `day_mode`, `outlet_o1`, `outlet_o2`, `outlet_o3` |
| `sensor` | `dehumidifier_level`, `exhaust_level`, `exhaust_mode_type`, `fan_level`, `firmware`, `humidifier_level`, `humidity`, `ip`, `light1_level`, `light2_level`, `temperature`, `vpd` |
| `switch` | `light1`, `outlet_o4` |
| `number` | `humidity_day`, `humidity_deadband`, `humidity_night`, `light1_manual_level`, `temp_day`, `temp_deadband`, `temp_night` |

**Home Assistant.** From the entries, Home Assistant created a device "Mars Hydro iControl" (manufacturer Mars Hydro, model MH-CB43, software version 3.8) with 25 entities. Examples are `sensor.mars_hydro_icontrol_temperature`, `number.mars_hydro_icontrol_humidity_day`, `switch.mars_hydro_icontrol_light_1`, `switch.mars_hydro_icontrol_outlet_o4` and `binary_sensor.mars_hydro_icontrol_outlet_o1`. What was verified was the entity and device registration of Home Assistant. No operation from the Home Assistant user interface took place; the commands came from an MQTT test client. The version of Home Assistant was not recorded.

**Not tested.** Continuous operation over hours or days, behavior during a broker outage on the real system, TLS, responses of firmware 4.4, and CO₂, PPFD and soil sensors (the hardware is missing). As long as the bridge is running, it occupies the controller's only BLE connection, and the vendor app cannot connect.

## Acceptance test of the bridge, stage 2, on 21 December 2026

The extended bridge ran as a service on the Pi from 08:40 UTC. The previous version had run for 16 minutes before that without connection loss and without a restart. An MQTT test client sent each command over the real broker, waited for the result and set the old value again. The controller ran firmware 3.8. [Entities and topics](../docs/HOMEASSISTANT.md)

| Command | Set and reset | Result |
|---|---|---|
| `number/co2_day`, `co2_night` | 800 → 810 → 800 | `ok` twice each, code 200, read-back matches. |
| `number/co2_deadband` | 100 → 110 → 100 | As above. |
| `number/exhaust_wind_level` | 25 → 30 → 25 | As above. The exhaust fan was at level 0 in humidity priority. |
| `number/fan_manual_level` | 1 → 2 → 1 | As above. |
| `number/humidifier_manual_level` | 1 → 2 → 1 | As above. |
| `number/light1_manual_level` | 10 → 20 → 10 | As above. Light 1 was off. |
| `number/temp_day`, `temp_night`, `temp_deadband` | 26 → 27 → 26, 22 → 23 → 22, 3 → 4 → 3 | As above. |
| `number/humidity_night`, `humidity_deadband` | 40 → 41 → 40, 8 → 9 → 8 | As above. |
| `text/day_start`, `day_end` | 08:00 → 08:01 → 08:00, 20:00 → 20:01 → 20:00 | As above. |
| `select/exhaust_strategy` | Humidity priority → Temperature and humidity → Humidity priority | As above, `modeType` 8 → 13 → 8. |
| `text/day_end` = `24:00` | | Rejected without a write command. |
| `select/exhaust_strategy` = `Nonsense` | | Rejected without a write command. |
| `number/co2_day` = 5 | | Rejected: outside 300 to 2000. |

All 30 write commands received code 200. Each changed value applied for a few seconds. After the run, the raw `configFile` was equal to the state before. What is established is acceptance, storage and read-back of the values. Their effect on control, fan speed or brightness was not measured.

Afterwards there were 39 discovery entries at the broker. Home Assistant listed 39 entities for the device, including `select.mars_hydro_icontrol_exhaust_strategy`, `text.mars_hydro_icontrol_day_start` and `text.mars_hydro_icontrol_day_end`. What was verified was the registration. An operation from the Home Assistant user interface is outstanding.

## Assignment of the outlets on 21 December 2026

Through the running bridge, O1 and O2 were switched off one after the other. The state arrived about every six seconds.

| Outlet off | Observation |
|---|---|
| O1, from 09:09:50 UTC | After 20 seconds the `dehumidifier` block was missing from the device message. 4 seconds after switching on, it was back. |
| O2 | After 15 seconds the `humidifier` block was missing. 7 seconds after switching on, it was back. |
| O4, already at 07:43 UTC for 21 seconds | Both blocks remained present. |

In this setup, O1 therefore supplies the dehumidifier and O2 the humidifier. Both devices are additionally connected to the controller with a data cable. According to the owner, the lamp is connected to O3, and an indoor circulation fan without a data cable to O4. The controller's `fan` block has no device in this setup. During the test, a second client sent 18 commands from Home Assistant through the same bridge. All received a result with `ok`.

## Operation from Home Assistant on 21 December 2026

Between 09:09 and 09:11 UTC, a second agent set 18 values from Home Assistant through the entities and reset them: all numbers, both day times, the exhaust fan strategy, light 1 and the switch of outlet O4. According to its report, each value came back after 1.0 to 2.5 seconds. One command fell into a restart of the bridge and was lost. The repetition succeeded. This section reproduces the report. The results in the topic `result` were visible in the parallel capture of the assignment measurement.

## Acceptance test of the bridge, stage 3, on 21 December 2026

The version with outlet timer, outlet names, hiding and alarm displays ran on the Pi from 09:28 UTC. For the acceptance test, `schedule_outlets` was set to O3 and O4, afterwards only to O3. An MQTT test client sent the commands over the real broker.

| Command | Set and reset | Result |
|---|---|---|
| `text/outlet_o4_timer_start`, `outlet_o4_timer_end` | 08:00 → 08:01 → 08:00, 20:00 → 20:01 → 20:00 | `ok` twice each, code 200, read-back matches. O4 was in manual mode, the program was inactive. |
| `text/outlet_o3_timer_start`, `outlet_o3_timer_end` | Same values | As above. O3 was in timer mode and reported On throughout. |
| `text/outlet_o3_timer_end` = `25:00` | | Rejected without a write command. |
| `text/outlet_o1_timer_start` | | Rejected: outlet not enabled. |
| `switch/dehumidifier_enable` = OFF | | Rejected: device not enabled. |
| `switch/exhaust_enable` | | Unknown command, only logged. |

Each timer command replaced the whole object of the outlet with five phases. After the run, the raw `configFile` was equal to the state before. Only the window by one minute was changed each time. A switching operation at the changed time was not awaited.

With `outlet_names` and `hidden = fan`, Home Assistant listed 47 entities. The outlets were named there "Dehumidifier (O1)", "Humidifier (O2)", "Lamp (O3)" and "Fan (O4)" (the circulation fan). The previous entity IDs stayed the same. The two entities of the circulation fan on the bus were removed. Newly created were, among others, "Dehumidifier water tank full", "Last alarm" and the three connection indicators. No alarm was triggered. The enable switches of the bus devices and the dehumidifier's level were not written to the device.

## Acceptance test of the bridge, stage 4, on 21 December 2026

The version with the operating mode selection ran on the Pi from about 10:05 UTC. All four outlets were enabled. O4 was manually On and had a stored time program from 08:00 to 20:00. O3 was in the timer with the same window and reported On. An MQTT test client sent the commands over the real broker and observed the relay positions in the state topic.

| Command | Result |
|---|---|
| `select/outlet_o4_mode_select` = `Timer` | `ok`, code 200, read-back `Timer`. |
| same command = `Manual` | `ok`, code 200, read-back `Manual`. |
| `switch/outlet_o3` = OFF in timer mode | Rejected without a write command, with a pointer to the selection. |
| `select/outlet_o3_mode_select` = `Manual` | `ok`, code 200, read-back `Manual`. |
| same command = `Timer` | `ok`, code 200, read-back `Timer`. |
| same command again = `Timer` | `ok`, `write_sent=false`. |
| same command = `Cycle` | Rejected: unknown option. |

During the whole run, O3 and O4 reported On throughout. When switching to Manual, the bridge adopted the reported relay position. After the run, the raw `configFile` was equal to the state before. The switches took place within the time window in which the timer switches the outlet on anyway. A switch outside the window and manually switching O3 in manual mode were not tested.

Home Assistant then listed 51 entities, including a switch and the "mode select" selection for each outlet.

## Switch to the English interfaces on 21 December 2026

At 13:04 UTC the running bridge on the Pi was replaced by the English version. Controller: MH-CB43 with firmware 3.8. Pi: Python 3.11. The suite `tools/check.py` passed beforehand with 268 tests under Python 3.14 and 3.11, and a dry run of the new code with the migrated `bridge.conf` passed on the Pi itself.

| Step | Result |
|---|---|
| Stop the old bridge | Service inactive, status `offline` published |
| Clear old retained topics | 53 topics emptied: 51 discovery configs, plus the old state and config topics |
| Install code, migrated `bridge.conf` and unit (`--config … --execute`) | Dry run of the installed files passed |
| Start | BLE connected with MTU 500, first valid device status, status `online` |
| Discovery | 47 retained discovery configs: 37 at start plus 10 deferred ones that appeared with the first state |
| Values | Same as before the switch: temperature 26/22/3 °C, humidity 65/40/8 %, CO₂ 800/800/100 ppm, day 08:00–20:00, O3 timer 08:00–20:00, O1/O2/O4 `Manual`, exhaust strategy `Temperature and humidity` |
| Write test | `set/number/co2_deadband` 110 and back to 100. Both with code 200, `write_sent: true` and the expected read-back |

The configuration of this installation hides the circulation fan and both lights (`hidden = fan, light1, light2`, `light_switchable = no`). Removing the old entities from the Home Assistant registry is done separately on the Home Assistant side.
