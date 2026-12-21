# Bluetooth in the device and in the firmware image

Two findings can be verified independently. The activated MH-CB43 was running **firmware 3.8** when the Pi received status messages on the GATT characteristic `ff01`. For the same device ID, the vendor supplied a separate **update 4.4**. The addresses in this report belong to the update. It was examined offline on a PC. [Protocol on the wire](../icontrol-ble/PROTOCOL.md) · [Hardware measurements](../icontrol-ble/MEASUREMENTS.md)

## Telegrams on firmware 3.8

At ATT MTU 500, the Pi received four individual JSON notifications of 434 bytes each with `method=getDevSta`. They contained climate, light, exhaust fan, circulation fan and the four relays. The device time rose by about six seconds each time. Two `getSysSta` messages arrived in two notifications each, of 422 and 286 bytes. After the frames were stripped, 400 + 264 bytes each yielded one 664-byte JSON object. The reader checks the CRC of every fragment and the CRC of the complete payload before evaluating it. Further system messages confirmed the interval of about ten seconds. [Frame structure and test vector](../icontrol-ble/PROTOCOL.md) · [Offline sample fragments](../icontrol-ble/tests/data/system_status.hex)

### Tracing requests from Android to the controller

The Android app 2.2.0 contains `bledata.proto` from the Android plugin `com.signify.hue.flutterreactiveble`. `WriteCharacteristicRequest` passes a target characteristic and a byte field `value` to this plugin. On the Pi, the bytes appear as ATT writes from the Android stack. The schema describes the handover to the plugin. The content of `value` is the MH-CB43 frame, which has to be examined separately. [GATT characteristics and frame format](../icontrol-ble/PROTOCOL.md#5-configuration-and-write-channel)

The HCI measurements on the radio adapter show, in four sessions, four 86-byte requests each to `ff02`. The configuration on `ff01` follows the fourth. The outer frame checksums and the checksums over the 64 transmitted payload bytes match. In both comparisons, the payload bytes of the first frame differ. The other three match within a comparison. In the second measurement series, `setTimeSync` follows the first frame. The payload is encrypted JSON. The configuration request requires no further request. [Encryption of the BLE channel](#encryption-of-the-ble-channel-in-image-44) [Measurement setup and times](../icontrol-ble/MEASUREMENTS.md#configuration-retrieval-in-the-hci-capture-on-23-november-2026)

### Command structure in the app and decryption in the reference image

In the ARM64 Dart snapshot of app 2.2.0, the function at `0xae1668` builds a command with `method=getConfigFile` and `params.pid` from the device ID. The function at `0xb0ceec` loads `method`, `setConfigField`, `params` and `pid` from the Dart object pool. The calls at `0xae175c` and `0xb0d0ac` pass the respective command to the same dispatch routine at `0xac69dc`. The targeted configuration request and the examined setting command therefore share the command dispatch in the app.

Another function uses `writeCharacteristicWithResponse` for the handover to Android. The generation of the binary payload between the dispatch routine and this call was not traced in the app code. `libapp.so` contains the same two 16-character values as the firmware image. Among the 64 Android and iOS API paths found as literals in the image, none had a recognizable function for issuing BLE access for a single device. The search covers static paths. Dynamically constructed addresses and the origin of locally stored inputs therefore remain open.

Firmware image 4.4 passes received binary BLE payloads into a decryption routine before any further processing. The routine receives two 16-byte blocks from the immutable part of the image. This code path uses no inputs negotiated over BLE for this. Generating a command therefore requires these two values in addition to the frame and CRC.

The hardware capture shows the same frame variant for firmware 3.8. On 21.12.2026, the device running 3.8 accepted a command that was encrypted with the values from image 4.4. The values therefore apply to both versions. A path intended by the vendor for granting a custom client BLE write access is not documented in the sources examined. [Vendor FAQ](https://www.mars-hydro.com/info/post/faqs-about-the-mars-hydro-app-and-smart-grow-system) · [Protocol on the device](../icontrol-ble/PROTOCOL.md#5-configuration-and-write-channel)

## Findings in the separate update 4.4

| Characteristic | Value |
|---|---|
| Application and target chip | `MH-CB43`, version `4.4`, ESP32-S3, Xtensa little endian |
| Application build data | `Jun  3 2026`, `11:09:07`, ESP-IDF `v5.3.2-dirty`. Time zone unknown. |
| Format | ESP app image with five segments, entry point `0x403756ac` |
| Complete file | 2,270,832 bytes, SHA-256 `04c1d233101b49f1610e5d552154c67509c767837b7603d54ae78b67c5814577` |
| Integrity checks | Segment XOR `10`, appended SHA-256 valid. CRC-16/MODBUS of the entire file `186d` matches the 6253 decimal in the catalog. |

For decompilation, the five unmodified segments were placed at the load addresses stored in the image. An example for the disassembler is the executable segment from file offset `0xc0020` at address `0x42000020`. Ghidra 12.2 used `Xtensa:LE:32:default`. Xtensa instructions, literal words and data addresses were then checked directly in the image. The function names in the table describe their observed purpose. [Ghidra](https://github.com/NationalSecurityAgency/ghidra) · [ESP application description](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-reference/system/app_image_format.html)

| Code in the reference image | Meaning |
|---|---|
| Loop around `0x4202199c` | Checks state bits and separate time thresholds of 6000 for `getDevSta` and 10000 for `getSysSta`. Early transmissions are possible depending on state. |
| Call `0x420219dd` → `0x42033424` | Passes the payload to the radio transmitter. Its fragment path limits a section to 400 payload bytes. The individual messages on 3.8 and the fragmented system message are listed above with their actual lengths. |
| Status construction around `0x4202a854` | Contains the groups `ps4`, `ps10`, `light`, `light2`, `blower`, `fan`, `humidifier` and `dehumidifier`. Four and ten slots respectively are passed to the respective power strip routines. The field name alone does not prove connected hardware. |

For the two humidity devices, two different strings can be traced directly from the code to the data object. The instruction at `0x4202aa6b` refers to `humidifier` at `0x3c15a887`, the one at `0x4202aa83` to `dehumidifier` at `0x3c160ea0`. The offline checker verifies both references against the reference image. Which values a connected accessory delivers on 3.8 is a separate hardware measurement. [Comparison per accessory](PORT_ROLES.md)

## Encryption of the BLE channel in image 4.4

The routines were decompiled from the reference image with Ghidra 12.2 on 21.12.2026. They use the AES functions of the bundled crypto library with a 128-bit key length in CBC mode.

| Code in the reference image | Meaning |
|---|---|
| `0x42033010` | Encrypt. Sets the 128-bit key, pads according to PKCS#7 and calls CBC in encryption mode. The return value is the padded length. |
| `0x42033068` | Decrypt. Reads the padding length from the last byte and rejects values above 16. |
| `0x42033424` | BLE send path. Copies key and IV, encrypts the payload and sends it as variant 2 in blocks of 400 bytes. |
| `0x42033d10` | GATT write event. Reassembles fragments, checks the content CRC and accepts only variant 2. Other variants end with the message `only recv encrypt text`. The routine then decrypts and passes the result to command processing. |
| `0x42020b48` | Processing of `setConfigField`. Follows `keyPath` key by key through the configuration and creates missing intermediate objects. At the last key, it replaces the entry with a copy of the same-named value from `params`. Optionally it reads `del` and `arrayKey`. The path depth is not limited. |
| String at `0x3c165474` | Key, 16 ASCII characters. Loaded via the literals at `0x42003890`. |
| String at `0x3c165485` | IV, 16 ASCII characters. Loaded via the literals at `0x42003894`. |

The send and receive paths both copy the two strings anew from the immutable data segment on every call. The IV is therefore the same for every message. Identical commands produce identical ciphertexts. This explains the byte-identical app frames in the HCI comparison. Both strings occur once each in the image and once in `libapp.so` of app 2.2.0.

The values themselves are not in this package. Anyone who has the reference image reads 16 bytes each at the two addresses. [Frames and sequence on the wire](../icontrol-ble/PROTOCOL.md#54-encryption-of-the-commands)

## When a dehumidifier field appears

In 4.4, `getDevSta` calls the same status construction for the dehumidifier at `0x4202aa80` as for light, exhaust fan and circulation fan. The routine `0x4202a7ec` checks the second 32-bit word of its respective accessory record. If it is zero, it immediately returns a null pointer. The calling routine then does not insert the key `dehumidifier` into the JSON. Which electrical detection or setting sets this word is open.

If the record is present, the routine writes `level` even at level 0. For `modeType`, `on` and `alarm`, the number helper at `0x42030768` skips the entry if its value is zero. The call that compares with 0 leads to the ROM function `__eqdf2`. The separate outlet routine, by contrast, can explicitly output `"on":0`, as measured on O2 to O4 in 3.8. A missing dehumidifier block therefore indicates neither an outlet number nor the running state of a compressor supplied through the outlet. [ESP32-S3 ROM symbols in the SDK](https://github.com/espressif/esp-idf/blob/v5.3.2/components/esp_rom/esp32s3/ld/esp32s3.rom.libgcc.ld) · [GCC comparison functions](https://gcc.gnu.org/onlinedocs/gccint/Soft-float-library-routines.html) · [Port roles on the device](PORT_ROLES.md)

## Verifying against your own image

If you have your own unmodified vendor file, this command reads it on your machine. Checking writes nothing to the controller.

```bash
python3 -I -S tools/firmware_info.py /pfad/zur/eigenen/MH-CB43.bin
```

The tool checks segment boundaries, the XOR checksum and the appended SHA-256. It outputs version data, the file hash and the locations of the status and accessory names. For exactly the SHA-256 given above, it additionally checks 15 string references and two direct function calls against the Xtensa instructions. The remaining firmware findings come from the original decompilation. With `--key-file TARGET`, the tool writes the key and IV of the reference image to a new file with mode 0600 and does not overwrite an existing file. The values never appear on standard output. The public test suite checks the reading logic against a synthetic image. Vendor firmware and the Android app are not part of the handover package. [Checking tool](../tools/firmware_info.py) · [Tests](../icontrol-ble/tests/test_firmware.py)
