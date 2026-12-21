# iControl BLE: local control for the Mars Hydro iControl

**Run your Mars Hydro iControl grow controller from Home Assistant, over Bluetooth, with no cloud and no vendor app.**

[![Tests](https://github.com/christianreiss/marshydro-ble/actions/workflows/tests.yml/badge.svg)](.github/workflows/tests.yml)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)
![Dependencies: none](https://img.shields.io/badge/dependencies-stdlib%20only-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

> **Unofficial project.** It is not affiliated with, endorsed by or reviewed by Mars Hydro. "Mars Hydro" and "iControl" are trademarks of their respective owners and are used here only to name the device this client talks to. Use at your own risk. See [Legal](#legal).

A Raspberry Pi sits next to the controller and holds the Bluetooth LE connection. It reads climate, outlets and bus devices, and sends encrypted commands that change setpoints, timers and outlets. Every value it writes is read back from the controller before it reports success. The bridge publishes everything to MQTT, and Home Assistant picks it up automatically through MQTT discovery.

<p align="center">
  <img src="docs/images/ha-dashboard.png" alt="Home Assistant dashboard showing a grow tent with live temperature, humidity, VPD, lamp, exhaust fan, humidifier and dehumidifier" width="900">
  <br><sub>An example dashboard a user built on the bridge's entities, with the user's own German labels. The dashboard itself is not part of this repository.</sub>
</p>

## Features

| | |
|---|---|
| 🌡️ **Live climate** | Temperature, humidity and VPD from the controller's own probe, plus outlet states, exhaust fan level, lights and bus devices. Updates every ~6 s. |
| 🎛️ **Setpoints from Home Assistant** | Day/night temperature, humidity and CO₂ targets with deadbands, day start and end, exhaust fan strategy and wind level, manual levels. |
| 🔌 **Outlets (iHub-4AC)** | Switch outlets, choose Manual or Timer mode, and edit timer windows. Only outlets you explicitly allow are switchable. |
| ✅ **Read-after-write** | Every command is a single `setConfigField`, followed by a fresh read of the stored configuration. Commands are never retried blindly. |
| 🚨 **Alarms and diagnostics** | Alarm codes, last alarm, water tank full, firmware, and Ethernet, Wi-Fi and cloud connection state. |
| 🪶 **Tiny footprint** | Pure Python standard library plus BlueZ `gatttool`. One process, no threads, its own ~300-line MQTT client. Runs on a Pi 3. |
| 🔒 **Hardened service** | A systemd unit with a restricted sandbox. The key and password files are refused if group or others can read them. |
| 🧪 **Tested** | 267 offline tests against a simulated GATT peer and MQTT broker, plus documented acceptance tests on real hardware. |

<p align="center">
  <img src="docs/images/ha-entities.png" alt="Home Assistant device page for Mars Hydro iControl with controls, sensors and diagnostic entities" width="600">
  <br><sub>The device page in Home Assistant: around 50 entities depending on your configuration, all created automatically.</sub>
</p>

## How it works

```mermaid
flowchart LR
    C["iControl MH-CB43<br/>(firmware 3.8)"] <-- "Bluetooth LE<br/>GATT ff01 / ff02" --> P["Raspberry Pi<br/>ble_bridge.py"]
    P <-- "MQTT" --> B[("MQTT broker")]
    B <-- "MQTT discovery" --> H["Home Assistant"]
```

- **Reading** needs nothing secret. The controller pushes `getDevSta` (state, every ~6 s) and `getSysSta` (system, every ~10 s) as framed JSON notifications with CRCs.
- **Writing** uses JSON commands encrypted with AES-128-CBC. The key and IV are fixed values in the vendor firmware. They are **not** in this repository. You extract them from your own copy of the firmware with `tools/firmware_info.py`.
- The controller accepts **one** BLE connection at a time. While the bridge runs, the vendor app cannot connect. Stop the service to use the app.

The details are in the [protocol specification](icontrol-ble/PROTOCOL.md) and the [firmware analysis](docs/FIRMWARE_ANALYSIS.md).

## Quick start

### 1. Try it without hardware (2 minutes)

```bash
git clone https://github.com/christianreiss/marshydro-ble.git
cd marshydro-ble
python3 tools/demo.py                    # decoded live state from sample frames
python3 tools/demo.py --system-status    # hardware, firmware, connections
python3 tools/demo.py --config           # stored configuration
python3 -I -S tools/check.py           # full offline test suite
```

### 2. Read your own controller

On a Linux box with Bluetooth LE (tested: Raspberry Pi 3B+, Raspberry Pi OS Bookworm, BlueZ 5.66) within range of the controller:

```bash
python3 icontrol-ble/ble.py --name MH-CB43 --execute          # find the BLE address
python3 icontrol-ble/ble_status.py --address AA:BB:CC:DD:EE:FF \
    --device-id YOUR_DEVICE_ID --count 2 --execute                 # two live readings as JSON
```

Every live tool runs as a dry-run preview unless you pass `--execute`. [Step-by-step guide](docs/GETTING_STARTED.md)

### 3. Get the key and IV from your own firmware image

```bash
python3 -I -S tools/firmware_info.py /path/to/your/MH-CB43.bin --key-file ble.key
```

This works with the reference firmware image 4.4 (SHA-256 is listed in the [firmware analysis](docs/FIRMWARE_ANALYSIS.md)). The tool writes a new file with mode 0600 and never prints the values. The same key was accepted by firmware 3.8.

### 4. Run the Home Assistant bridge

```bash
sudo install -d -m 755 /opt/icontrol
sudo install -m 644 icontrol-ble/{ble_status,aes128,ble_command,mqtt_lite,ble_bridge}.py /opt/icontrol/
sudo install -d -m 700 /etc/icontrol
sudo install -m 600 tools/icontrol-bridge.conf.example /etc/icontrol/bridge.conf
sudo install -m 600 ble.key /etc/icontrol/ble.key
sudo editor /etc/icontrol/bridge.conf     # address, device ID, broker, allowed outlets

sudo python3 -I -S -B /opt/icontrol/ble_bridge.py --config /etc/icontrol/bridge.conf --dry-run
sudo install -m 644 tools/icontrol-bridge.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now icontrol-bridge
```

The device "Mars Hydro iControl" then appears in Home Assistant under **Settings → Devices → MQTT**. [Full Home Assistant guide](docs/HOMEASSISTANT.md) · [Example config](tools/icontrol-bridge.conf.example)

## Hardware support

| Device | Status |
|---|---|
| Mars Hydro iControl **MH-CB43**, firmware **3.8** (hw V54) | ✅ Read, write and bridge acceptance-tested on real hardware |
| Firmware 4.4 | 🟡 Analysed offline. The encrypted response path has only been tested against the simulator |
| iHub-4AC outlets, exhaust fan, humidifier and dehumidifier on the RJ12 bus | ✅ / 🟡 See the [feature status per device](docs/STATUS.md) |
| Direct LAN / vendor cloud MQTT | ❌ Out of scope. This project is Bluetooth only ([archive note](docs/LAN.md)) |

Exactly what is implemented and what has been verified is in the [feature list](docs/FEATURES.md).

## Documentation

| Document | Content |
|---|---|
| [Home Assistant bridge](docs/HOMEASSISTANT.md) | Installation, configuration, entities, MQTT topics, troubleshooting |
| [Getting started](docs/GETTING_STARTED.md) | From zero to the first live reading |
| [Command-line tools](icontrol-ble/README.md) | Scanner, status reader, command sender, HCI monitor |
| [Protocol specification](icontrol-ble/PROTOCOL.md) and [technical specification](docs/TECHNICAL.md) | GATT service, framing, CRC, field names, encryption |
| [Firmware analysis](docs/FIRMWARE_ANALYSIS.md) and [sources](docs/SOURCES.md) | Where each fact comes from |
| [Measurement report](icontrol-ble/MEASUREMENTS.md) | Every hardware test with date, setup and result |
| [Feature status](docs/STATUS.md) and [port roles](docs/PORT_ROLES.md) | What works per device and output |
| [Recovery](icontrol-ble/RECOVERY.md) | Freeing the adapter, checking unconfirmed commands |
| [Emulator setup](docs/EMULATOR.md) | Watching the vendor app's traffic through the Pi's adapter |
| [Offline package](docs/OFFLINE.md) | Reproducible offline build and acceptance run |

## Legal

The protocol was analysed to achieve interoperability with a device I own. This repository contains no vendor firmware, no vendor app, no decompiled vendor code and no keys. Each user extracts the key and IV from their own firmware file. [Firmware analysis](docs/FIRMWARE_ANALYSIS.md) · [Sources](docs/SOURCES.md)

The project's own code and documentation are released under the [MIT License](LICENSE). Bundled third-party packages (BlueZ for the Raspberry Pi, with full sources) keep their own licenses. [Third-party packages](third_party/README.md)
