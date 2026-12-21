# Offline use, tests and GitLab handover

## Which package do I need?

| File in the handover folder `dist/` | Purpose |
|---|---|
| `icontrol-source.tar.gz` | All project documents, tools, sample data, tests and bundled software in the folder `icontrol/`. An archive program is enough for reading and using it. |
| `icontrol.bundle` | Self-contained Git repository with the history of the exported commit and a preset branch `main`. Can be cloned from USB or a local drive. |
| `SHA256SUMS` | Integrity check for both files. Comparing against a separately obtained checksum or commit ID can additionally confirm the origin of a handover. |

In the directory with these three files:

```bash
sha256sum -c SHA256SUMS
tar -xzf icontrol-source.tar.gz
cd icontrol
python3 tools/demo.py
python3 tools/demo.py --system-status
python3 tools/demo.py --config
```

Alternatively, to work with Git, again from the directory containing the bundle:

```bash
git clone icontrol.bundle icontrol-git
cd icontrol-git
git branch --show-current
git log -1 --oneline
python3 -I -S tools/check.py
```

The source archive contains the ten Bluetooth programs (nine tools and the long-running service `ble_bridge.py` with its MQTT client `mqtt_lite.py`), the optional emulator start helper, the example files for the systemd service, sample data, tests and BlueZ for the verified Pi. The Git bundle additionally contains the complete version history. The optional firmware check reads your own vendor file on your machine. [Findings and checksums](FIRMWARE_ANALYSIS.md)

## Basic equipment

| Goal | What must be present on the machine | What the package brings |
|---|---|---|
| Documentation and decoder demo | Markdown viewer/text editor, for the demo Python ≥ 3.9 | All guides, synthetic telegram, Python decoder. |
| Complete software tests | Linux, Python ≥ 3.9 with standard library, Bash and GNU `stdbuf` | Simulated GATT peer, app view tree, radio advertising, status fragments and synthetic firmware test. |
| Build the handover package and clone it fresh | Additionally Git ≥ 2.28, `sh`, `tar` with gzip, GNU Coreutils including `sha256sum`, `diff` and Bubblewrap with permitted Linux user/network namespaces | Packing script, checksums and acceptance script. The freshly cloned version has only loopback for its tests. |
| Read a real device via the Pi | Already activated MH-CB43, compatible Linux with running BlueZ, BLE hardware, matching system libraries, Python, `stdbuf` | Platform-independent reader and the **original armhf BlueZ package** of the verified Raspberry Pi OS Bookworm including sources. |
| Operate Android | Pre-installed and logged-in vendor app, authorized ADB, optionally scrcpy | Tools for dashboard, climate, light and outlets as well as for the read-back on the Pi via the emulator. [First activation](GETTING_STARTED.md) · [Offline cold start in the emulator](EMULATOR.md#3-start-and-check-a-response) |

For optional emulator operation, the Android SDK, a prepared AVD, the original app as well as Bumble and its Python dependencies are added. You provide these components separately on the operator PC. [Setting up the emulator](EMULATOR.md)

On a prepared Linux machine, the demo, tests and package build run offline. For hardware operation, you bring a suitable operating system. The software tests start temporary processes and need neither Bluetooth hardware nor an app session. An already set-up app could operate the light without internet. Activating a factory-new device without internet is open.

### BlueZ offline on the matching Pi

In the test, `dpkg --print-architecture` reported **armhf** and `dpkg-query -W bluez` reported **5.66-1+rpt1+deb12u2**. On an arm64 or x86-64 system, use the BlueZ programs available there. The source archives are available for developers porting it.

If BlueZ is already running on an armhf Pi and only the tools are missing, you can first unpack them into a directory of your own. The system libraries on the target must match Raspberry Pi OS Bookworm. Unpacking does not restart any service.

```bash
(cd third_party/bluez-pi && sha256sum -c SHA256SUMS)
PI_TOOLS=$(mktemp -d)
dpkg-deb -x third_party/bluez-pi/bluez_5.66-1+rpt1+deb12u2_armhf.deb "$PI_TOOLS"
export PATH="$PI_TOOLS/usr/bin:$PATH"
command -v gatttool btmon bluetoothctl
gatttool --help
```

If the service or libraries are also missing on a freshly installed Pi, the dependencies named by the package must be available for the **same** OS version and architecture on a local drive or installation medium. `dpkg-deb -f third_party/bluez-pi/*.deb Depends` shows the list offline. A running production Pi with existing programs can skip directly to the [reproduction guide](GETTING_STARTED.md).

## What the acceptance test actually runs

From the Git project folder:

```bash
python3 -I -S tools/package.py
sh tools/acceptance.sh
```

1. The package build exports `HEAD`, even for a checked-out CI commit without a local branch name. It creates the source tree with commit timestamps and a reproducible gzip header. The bundle contains `main` and `HEAD` for this state. A complete commit history is a prerequisite.
2. The handover check verifies SHA-256, opens a new network namespace and mounts only operating system tools and the handover folder. The working copy, user profile and the operator's devices are not used as test inputs. It clones the bundle fresh, checks branch, commit and Git objects and compares the extracted archive with the new checkout.
3. In the fresh clone, `tools/check.py` checks the four BlueZ package files against SHA-256 and the relative document links. 35 preview calls cover ten Python programs, the Bash start helper as well as the variants for mixed reception, configuration request, humidity role, the native commands (read configuration, set value) and the bridge (preview and `--once`). 34 of them run each without the execution switch and with `--dry-run`. The 35th call starts the bridge with `python3 -I -S`, as the systemd unit does. Three decoder demos deliver climate, system and configuration.
4. The software tests check, among other things, device assignment, dynamic GATT handles, MTU, time limits, CRC of fragments and reassembled data, relay and accessory fields, climate targets, schedule fields as well as the acknowledgment after a light command. The MQTT client and the bridge run against a simulated broker (sockets on loopback only) and a simulated `gatttool` peer. The radio and app peers are simulated. A skipped test or an empty selection makes the acceptance test fail. After the run, the new clone must be clean.

On a machine without enabled namespaces, you can use `python3 -I -S tools/check.py` directly. This run checks the software but does not enforce network isolation. A failure in `bwrap` makes the complete handover check fail.

The acceptance test outputs the test count and result for the commit exported in each case. It checks the package contents even without hardware. Which functions were additionally measured on the real MH-CB43 with firmware 3.8 is documented with setup, feedback and open acceptance tests. The installed reader version of the hardware run can be compared with the Git bundle using its checksums. [Feature status](STATUS.md) · [Checksums of the hardware run](../icontrol-ble/RECOVERY.md#compare-and-reset-the-readers-on-the-pi)

## GitLab

The [pipeline configuration](../.gitlab-ci.yml) expects a Linux **shell runner** with the tag `icontrol-offline` and the basic equipment named above. It runs the two package/acceptance commands from this document and provides exactly the two packages and the checksums as job artifacts. The job has no package downloads, Git LFS or submodules. The runner must be able to reach its own GitLab server for checkout and artifact handover. The actual tests run in the isolated namespace.

For the first transfer, create an **empty** GitLab project and choose the desired visibility and access rights. The archive and the Git bundle contain the MIT license text for the project's own code and documentation as well as the license notices for the bundled packages. [Project license](../LICENSE) · [Third-party packages](../third_party/README.md)

```bash
git remote -v
git remote add gitlab 'HIER_DIE_KLON_URL_DES_EIGENEN_PROJEKTS'
git push -u gitlab main
```

A checkout cloned from the bundle may already have `origin` pointing to the local bundle as a path. The separate remote name `gitlab` works in both cases.
