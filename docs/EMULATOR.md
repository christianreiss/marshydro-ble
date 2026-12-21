# Reference measurements with the vendor app and the Pi's Bluetooth adapter

The emulator is used for protocol analysis. The Pi stays next to the MH-CB43 and provides the physical Bluetooth adapter. On the PC, the unmodified Android app in its own Android virtual device (AVD) triggers the observed requests and setting commands. The native target operation runs on the Pi. [Project goal](../README.md) · [Direct Linux reader](GETTING_STARTED.md)

```text
Mars Hydro in the Android emulator on the PC
  ↕ Android Bluetooth / PacketStreamer on 127.0.0.1
Bumble on the PC
  ↕ Unix socket in a private directory / SSH
BlueZ btproxy on the Pi / built-in adapter hci0
  ↕ Bluetooth LE
MH-CB43 → accessory bus → iHub and bus devices
```

On 22.11.2026, this setup controlled the free outlet O4. After login and loading the device card, with the Android guest's Wi-Fi and mobile data switched off, the manual position, a timer phase and a cycle could be set. Responses from a new BLE connection confirmed the stored programs. The vendor app generated the commands. [Time series and read-back](../icontrol-ble/MEASUREMENTS.md#android-emulator-with-the-pis-radio-adapter)

## 1. Prepare once on the Pi

In the test, Raspberry Pi OS Bookworm (armhf), systemd 252 and BlueZ 5.66 were running. The Pi needs its own free, powered-on Bluetooth adapter `hci0`, OpenSSH with Unix socket forwarding and administrative rights for the following steps. A BLE application running over the same adapter must release its connection first. A separate USB Z-Wave stick kept running during the test.

The start helper uses `/opt/icontrol/btproxy`. If it is missing there, you can build the program on the Pi from the bundled original source. For this you need a C compiler, system headers and `tar` with xz on the Pi. These commands start in the top-level project folder, use a new working directory and leave it in place for inspection.

```bash
(cd third_party/bluez-pi && sha256sum -c SHA256SUMS)
BAU=$(mktemp -d "$PWD/bluez-bau.XXXXXXXX")
tar -xJf third_party/bluez-pi/bluez_5.66.orig.tar.xz -C "$BAU" \
  bluez-5.66/tools/btproxy.c bluez-5.66/src/shared bluez-5.66/monitor/bt.h
(
  cd "$BAU/bluez-5.66"
  cc -I. -O2 '-DVERSION="5.66"' tools/btproxy.c \
    src/shared/{mainloop,mainloop-notify,io-mainloop,timeout-mainloop,queue,util,ecc}.c \
    -o "$BAU/btproxy"
)
"$BAU/btproxy" --version
sudo install -D -m 0750 "$BAU/btproxy" /opt/icontrol/btproxy
```

The expected version output is `5.66`. The commands use Bash. Before installing, you can check an already existing target path with `cmp`. For the normal Pi reader, the programs from the [offline basic equipment](OFFLINE.md#basic-equipment) are sufficient. [BlueZ source for btproxy](https://github.com/bluez/bluez/blob/5.66/tools/btproxy.c)

## 2. Prepare once on the PC

In the hardware test, Android Emulator **37.1.11** ran on Linux x86-64 with KVM, a Google APIs image for Android 16 (API 36, x86-64) and Mars Hydro **2.2.0**, build 22. The image reported the ARM64 translation `libndk_translation.so`. It is needed for the verified ARM64 app set. The start helper requires Bash, `ss`, GNU `timeout`, OpenSSH, the emulator and `bumble-hci-bridge`. Login to the Pi must work with an existing key and a verified host key.

1. Create your own AVD with the Android Device Manager. Choose API 36, Google APIs and x86-64. Note the name from `emulator -list-avds`. Plan storage space for the system image and the user data.
2. Install the official app on this AVD. For a lawfully obtained, matching split APK set, the ADB call is `adb -s emulator-5584 install-multiple BASIS.apk ARM64.apk SPRACHE.apk DICHTE.apk`. With several Android devices on the PC, always use the matching ADB ID. The app set has to be obtained separately.
3. Set up a Python environment with Bumble **0.0.236**, grpcio **1.85.3** and protobuf **7.36.2**. Its `bin` folder must be in the `PATH`. For an offline installation, use a package directory prepared beforehand for the same machine and the same Python version, with all dependencies.
4. Shut down the AVD before the radio start. If the emulator program is outside the `PATH`, set, for example, `export ANDROID_EMULATOR="$HOME/Android/Sdk/emulator/emulator"`. For a private AVD directory, `ANDROID_USER_HOME` and `ANDROID_AVD_HOME` stay the same during setup and operation.

Setting up the AVD and the app as well as the first login require separately prepared software and, in the verified setup, internet. The direct reader, the sample data and the software acceptance test are included entirely in the handover package. [Android emulator](https://developer.android.com/studio/run/emulator-commandline) · [Bumble and Android](https://google.github.io/bumble/platforms/android.html) · [Official app](https://play.google.com/store/apps/details?id=com.marspro.meizhi)

## 3. Start and check a response

Set `PI` to your administrative SSH access and `AVD` to the AVD name you set up. No connections are needed for the preview.

```bash
PI='root@mein-pi'
AVD='icontrol-funk'
bash tools/emulator-radio.sh --dry-run "$PI" "$AVD"
bash tools/emulator-radio.sh --execute "$PI" "$AVD"
```

If ADB is available, the start helper recognizes its AVD by name, switches on its Bluetooth and opens the already installed app. On first start, you grant the permission for nearby devices. Then you open your own device card. In the verified AVD, the offline cold start initially showed an empty device list. After switching on the virtual mobile data and restarting the app, the device appeared with the existing account session. For a repeat test, you can switch on the simulated data connection with `adb -s emulator-5584 shell svc data enable`. As soon as the target dashboard is connected, you can switch off Wi-Fi and mobile data **in the guest** during the test. ADB to the local emulator and the SSH path to the Pi keep working. A displayed number alone may come from the cache. Check the current radio connection and changed values. For a write test, a free outlet with a known initial state is suitable.

```bash
adb -s emulator-5584 shell dumpsys connectivity
adb -s emulator-5584 shell dumpsys bluetooth_manager
```

You get a device response directly on the Pi with the [configuration reader](../icontrol-ble/README.md#read-the-configuration-while-the-emulator-link-is-running). Start it before opening the device card. It detects a new connection to the target address.

For the automatic request, `app_gateway.py --config-from-pi` starts the reader over SSH, connects the original app to the controller and outputs the settings received on the Pi on the PC. The standalone Pi reader can receive climate, accessory and system status over a radio connection without the emulator using `--events`. [Invocations and prerequisites](../icontrol-ble/README.md#read-the-configuration-while-the-emulator-link-is-running)

In one test, the windowless emulator terminated with SIGSEGV between the setting command and the confirmed read-back. The controller had already stored the previously selected humidity role. The start helper released the Pi adapter again. If the AVD disappears from `adb devices`, start it again with the same start helper and load the device overview. The next call of `app_outlet.py --humidity-role` first reads the actual configuration. In the test, the repetition yielded `write_sent: false`. [Setting the humidity role of an outlet](../icontrol-ble/README.md#set-the-humidity-role-of-an-outlet)

For testing without a window, use `--execute --no-window`. The start helper connects the emulator via `-packet-streamer-endpoint 127.0.0.1:18877` to Bumble's `android-netsim` transport in controller mode. On the Pi, only the owner of the private runtime directory opens the socket. The Android app can be operated from the shell during the session. For global temperature and humidity, the climate call delivers day, night and deadband. The daytime targets were changed on the real device and confirmed on a new connection. [Climate tool](../icontrol-ble/README.md#read-and-set-climate-targets) · [Outlet tool](../icontrol-ble/README.md#switch-an-outlet-in-manual-mode)

## 4. Use the Pi directly again

Close the emulator window or press Ctrl+C in the start terminal. In windowless operation, `adb -s emulator-5584 emu kill` terminates exactly this AVD. The start helper closes its local processes and its own systemd unit on the Pi. The unit expires on the Pi after 30 minutes at the latest and switches `hci0` back on when it ends. During the test, the emulator needs this adapter exclusively.

```bash
ssh "$PI" 'bluetoothctl show'
```

With `Powered: yes`, you can start the direct reader again. A fresh `getDevSta` message confirms the position reported by the controller after the release. On the reference Pi, `/opt/icontrol/` contains the direct reader `ble_status.py`, the configuration reader `ble_sniff.py`, a local invocation with the private device ID and the optional `btproxy`. The direct reader needs no background service. The app logged in for the emulator and the AVD are on the operator PC. [Starting the direct reader](GETTING_STARTED.md#4-read-two-fresh-device-values) · [Installation state and removal](../icontrol-ble/RECOVERY.md#compare-and-reset-the-readers-on-the-pi)

To uninstall the radio forwarding, first close the emulator, check that `hci0` has returned to BlueZ and then remove the `/opt/icontrol/btproxy` installed for it. The direct reader uses the local BlueZ tools.
