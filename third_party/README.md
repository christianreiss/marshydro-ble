# BlueZ for the tested Raspberry Pi

For the radio receiver, BlueZ is included in the package together with the matching source state. The demo and the software tests use Python and bundled sample data.

| Package | Origin and verification | License |
|---|---|---|
| [BlueZ 5.66 for Raspberry Pi OS armhf](bluez-pi/bluez_5.66-1+rpt1+deb12u2_armhf.deb) | Unmodified Raspberry Pi OS Bookworm package. Package SHA-256 compared with the Pi's APT metadata. The SHA-256 of the programs `btmon`, `bluetoothctl` and `gatttool` contained in it individually matched the binaries used on the test Pi. [Package archive](https://archive.raspberrypi.org/debian/pool/main/b/bluez/) | Copyright and licenses per file in the [Debian copyright](bluez-pi/COPYRIGHT), including GPL-2.0-or-later. The complete distribution sources belonging to this version are included. |

The BlueZ source package comprises the [signed package description](bluez-pi/bluez_5.66-1+rpt1+deb12u2.dsc), the [upstream archive](bluez-pi/bluez_5.66.orig.tar.xz) and the [Debian/Raspberry Pi modifications](bluez-pi/bluez_5.66-1+rpt1+deb12u2.debian.tar.xz). Both source archives were verified against the SHA-256 entries in the package description. As a result, the corresponding source state can be unpacked with `dpkg-source -x` even offline. The GPL/LGPL texts are contained in the upstream archive. [SHA-256 of the Pi package and its sources](bluez-pi/SHA256SUMS)

```bash
(cd third_party/bluez-pi && sha256sum -c SHA256SUMS)
```

System libraries, operating system, Android, vendor app, ADB and scrcpy belong to the respective device installation. The vendor app is proprietary and is obtained through official distribution. The MIT license applies to the project's own code and documentation. [Project license](../LICENSE)
