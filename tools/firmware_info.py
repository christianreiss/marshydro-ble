"""Check an ESP32-S3 app image of the MH-CB43 locally and identify its BLE status routines."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "icontrol-ble"))
from ble_status import crc16_modbus


MARKERS = (b"getDevSta", b"getSysSta", b"dehumidifier")
REFERENCE_SHA256 = "04c1d233101b49f1610e5d552154c67509c767837b7603d54ae78b67c5814577"
CODE_SITES_44 = (
    (0x42021a7c, b"getDevSta"), (0x42021aa9, b"getSysSta"),
    (0x4202a4d9, b"getDevSta"), (0x4202a4c1, b"getSysSta"),
    (0x4202a867, b"ps4"), (0x4202a9df, b"light"), (0x4202aa0f, b"light2"),
    (0x4202aa26, b"blower"), (0x4202aa3d, b"fan"), (0x4202aa6b, b"humidifier"),
    (0x4202aa83, b"dehumidifier"), (0x4202a808, b"modeType"),
    (0x4202a81d, b"on"), (0x4202a832, b"level"), (0x4202a846, b"alarm"),
)
CALLS_44 = ((0x420219dd, 0x42033424), (0x4202aa80, 0x4202a7ec))
KEY_ADDRESS_44 = 0x3c165474
IV_ADDRESS_44 = 0x3c165485


def read_at(data, segments, address, size):
    for start, base, length in segments:
        delta = address - base
        if 0 <= delta <= length - size:
            return data[start + delta:start + delta + size]
    raise ValueError("Reference lies outside the loaded segments")


def check_reference(data, segments, pc, expected):
    instruction = read_at(data, segments, pc, 3)
    if instruction[0] & 15 != 1:
        raise ValueError("Expected Xtensa L32R instruction missing")
    # L32R loads relative to the PC rounded up to four bytes, from the literal area behind it.
    displacement = (int.from_bytes(instruction[1:], "little") - 65536) * 4
    literal = ((pc + 3) & ~3) + displacement
    target = int.from_bytes(read_at(data, segments, literal, 4), "little")
    if read_at(data, segments, target, len(expected) + 1) != expected + b"\0":
        raise ValueError("L32R points to a different string")
    return {"code": hex(pc), "literal": hex(literal), "string": expected.decode(), "target": hex(target)}


def check_call(data, segments, pc, expected):
    instruction = int.from_bytes(read_at(data, segments, pc, 3), "little")
    if instruction & 0x3f != 0x25:
        raise ValueError("Expected Xtensa CALL8 instruction missing")
    displacement = instruction >> 6
    if displacement & (1 << 17):
        displacement -= 1 << 18
    target = (pc & ~3) + 4 + displacement * 4
    if target != expected:
        raise ValueError("CALL8 points to a different function")
    return {"code": hex(pc), "target": hex(target)}


def read_segments(data):
    """Read the segment header list, XOR checksum and end offset of the image. The image is already recognised as ESP32-S3."""
    segments = []
    offset = 24
    checksum = 0xef
    for _ in range(data[1]):
        if offset + 8 > len(data):
            raise ValueError("Segment header truncated")
        address, size = struct.unpack_from("<II", data, offset)
        offset += 8
        if offset + size > len(data) or address + size > 2**32:
            raise ValueError("Segment exceeds file or address space")
        segments.append((offset, address, size))
        for value in memoryview(data)[offset:offset + size]:
            checksum ^= value
        offset += size
    return segments, checksum, offset


def inspect_image(data):
    if len(data) < 24 or data[0] != 0xe9 or not 1 <= data[1] <= 16:
        raise ValueError("Not an ESP app image with a valid segment count")
    if int.from_bytes(data[12:14], "little") != 9 or data[23] != 1:
        raise ValueError("The reader expects an ESP32-S3 with an appended SHA-256")
    segments, checksum, offset = read_segments(data)
    checksum_offset = offset | 15
    hashed_length = checksum_offset + 1
    if len(data) != hashed_length + 32:
        raise ValueError("Expected a single app image with a trailing SHA-256")
    if data[checksum_offset] != checksum:
        raise ValueError("ESP segment checksum does not match")
    if hashlib.sha256(memoryview(data)[:hashed_length]).digest() != data[hashed_length:]:
        raise ValueError("Appended SHA-256 does not match")

    first, _, first_size = segments[0]
    if first_size < 256 or struct.unpack_from("<I", data, first)[0] != 0xabcd5432:
        raise ValueError("Application description missing in the first segment")

    def field(start, length):
        return data[first + start:first + start + length].split(b"\0", 1)[0].decode("ascii")

    project = field(48, 32)
    if project != "MH-CB43":
        raise ValueError("Project name in the image is not MH-CB43")
    markers = {}
    for marker in MARKERS:
        locations = []
        for start, address, size in segments:
            pos = start
            while (pos := data.find(marker + b"\0", pos, start + size)) != -1:
                if pos == start or data[pos - 1] == 0:
                    locations.append({"file_offset": pos, "load_address": hex(address + pos - start)})
                pos += len(marker) + 1
        markers[marker.decode()] = locations
    digest = hashlib.sha256(data).hexdigest()
    references = []
    calls = []
    if digest == REFERENCE_SHA256:
        references = [check_reference(data, segments, pc, label) for pc, label in CODE_SITES_44]
        calls = [check_call(data, segments, pc, target) for pc, target in CALLS_44]
    return {
        "project": project, "version": field(16, 32), "chip": "ESP32-S3",
        "build_date": field(96, 16), "build_time": field(80, 16), "esp_idf": field(112, 32),
        "bytes": len(data), "segments": len(segments), "esp_xor": f"{checksum:02x}",
        "appended_sha256": data[hashed_length:].hex(),
        "file_sha256": digest, "file_crc16_modbus": f"{crc16_modbus(data):04x}",
        "markers": markers, "verified_code_references_4_4": references,
        "verified_function_calls_4_4": calls,
    }


def extract_key_iv(data, segments):
    """Read key and initialisation vector from the load addresses: 16 printable ASCII characters and a NUL each."""
    values = []
    for label, address in (("Key", KEY_ADDRESS_44), ("Initialisation vector", IV_ADDRESS_44)):
        raw = read_at(data, segments, address, 17)
        if raw[16] != 0 or not all(0x20 <= byte < 0x7f for byte in raw[:16]):
            raise ValueError(f"{label} at the expected address is not a string of 16 printable ASCII characters")
        values.append(raw[:16].decode("ascii"))
    return values


def write_key_file(target, data):
    """Create the key file with mode 0600. An existing file is left untouched."""
    if hashlib.sha256(data).hexdigest() != REFERENCE_SHA256:
        raise ValueError("The key extraction is only intended for the reference image with a known SHA-256")
    segments, _, _ = read_segments(data)
    key, iv = extract_key_iv(data, segments)
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ValueError("The target file for the key already exists and is not overwritten") from None
    try:
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            handle.write(f"{key}\n{iv}\n")
    except BaseException:
        os.unlink(target)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="Local, unmodified vendor .bin")
    parser.add_argument("--key-file", type=Path, metavar="TARGET",
                        help="Reference image only: write key and initialisation vector to a new file (mode 0600), "
                             "never to standard output")
    args = parser.parse_args()
    path = args.image
    try:
        if path.stat().st_size > 32 * 1024 * 1024:
            raise ValueError("File exceeds the reader limit of 32 MiB")
        data = path.read_bytes()
        report = inspect_image(data)
        if args.key_file:
            write_key_file(args.key_file, data)
            report["key_file"] = "written (mode 0600)"
        print(json.dumps(report, ensure_ascii=False, indent=2))
    except (ValueError, OSError) as exc:
        parser.exit(2, f"Firmware analysis: {exc}\n")


if __name__ == "__main__":
    main()
