import contextlib
import hashlib
import io
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import firmware_info
from firmware_info import check_call, check_reference, extract_key_iv, inspect_image, write_key_file

# Invented values. They sit at the same load addresses as in the reference image.
TEST_KEY = "TestKeyNumber001"
TEST_IV = "TestVector000001"


def example_image():
    return build_image(b"getSysSta\0", 0x3c150020)


def build_image(tail, base):
    header = bytearray(24)
    header[0:2] = bytes((0xe9, 1))
    header[12] = 9
    header[23] = 1
    segment = bytearray(256)
    struct.pack_into("<I", segment, 0, 0xabcd5432)
    segment[16:20] = b"demo"
    segment[48:55] = b"MH-CB43"
    segment += tail
    image = header + struct.pack("<II", base, len(segment)) + segment
    checksum = 0xef
    for value in segment:
        checksum ^= value
    image += bytes((15 - len(image)) % 16) + bytes((checksum,))
    return bytes(image) + hashlib.sha256(image).digest()


class FirmwareTest(unittest.TestCase):
    def test_xtensa_function_call_forward_and_backward(self):
        segments = [(0, 0x1000, 4)]
        for distance in (3, -3):
            encoded = ((distance & 0x3ffff) << 6) | 0x25
            image = b"\0" + encoded.to_bytes(3, "little")
            target = 0x1004 + 4 * distance
            self.assertEqual(check_call(image, segments, 0x1001, target)["target"], hex(target))
            with self.assertRaisesRegex(ValueError, "different function"):
                check_call(image, segments, 0x1001, target + 4)
        with self.assertRaisesRegex(ValueError, "CALL8 instruction"):
            check_call(bytes(4), segments, 0x1001, 0x1004)

    def test_xtensa_reference_across_two_segments(self):
        # L32R at 0x1005 reaches back two words from the rounded-up PC 0x1008.
        image = struct.pack("<I", 0x3020) + b"\0\x21\xfe\xff" + b"getSysSta\0"
        segments = [(0, 0x1000, 8), (8, 0x3020, 10)]
        row = check_reference(image, segments, 0x1005, b"getSysSta")
        self.assertEqual((row["literal"], row["target"]), ("0x1000", "0x3020"))
        with self.assertRaisesRegex(ValueError, "different string"):
            check_reference(image, segments, 0x1005, b"getDevSta")

    def test_segment_address_and_description(self):
        row = inspect_image(example_image())
        self.assertEqual((row["project"], row["version"], row["segments"]), ("MH-CB43", "demo", 1))
        self.assertEqual(row["markers"]["getSysSta"], [{"file_offset": 288, "load_address": "0x3c150120"}])
        self.assertEqual(row["markers"]["getDevSta"], [])

    def test_segment_bounds_and_trailer(self):
        image = bytearray(example_image())
        with self.assertRaisesRegex(ValueError, "trailing SHA-256"):
            inspect_image(image[:-1])
        struct.pack_into("<I", image, 28, 0xffffffff)
        with self.assertRaisesRegex(ValueError, "Segment exceeds"):
            inspect_image(image)

    def test_independent_xor_and_digest_checks(self):
        image = bytearray(example_image())
        image[-1] ^= 1
        with self.assertRaisesRegex(ValueError, "Appended SHA-256"):
            inspect_image(image)
        image[32 + 16] ^= 1
        image[-32:] = hashlib.sha256(image[:-32]).digest()
        with self.assertRaisesRegex(ValueError, "segment checksum"):
            inspect_image(image)


def key_image(key=TEST_KEY.encode(), iv=TEST_IV.encode(), terminator=b"\0"):
    """Image with key and initialisation vector at the load addresses of the reference image."""
    base = firmware_info.KEY_ADDRESS_44 - 256 - 0x40
    tail = bytearray(0x40 + 0x40)
    start = firmware_info.IV_ADDRESS_44 - firmware_info.KEY_ADDRESS_44 + 0x40
    for position, value in ((0x40, key), (start, iv)):
        tail[position:position + 16] = value
        tail[position + 16:position + 17] = terminator
    return build_image(bytes(tail), base)


class KeyExtractTest(unittest.TestCase):
    def segments(self, image):
        return firmware_info.read_segments(image)[0]

    def test_reading_at_the_load_addresses(self):
        image = key_image()
        self.assertEqual(extract_key_iv(image, self.segments(image)), [TEST_KEY, TEST_IV])
        self.assertEqual(inspect_image(image)["segments"], 1)

    def test_only_printable_ascii_with_trailing_nul(self):
        good = TEST_KEY.encode()
        for label, image in (("control character", key_image(key=good[:15] + b"\x01")),
                             ("DEL", key_image(key=good[:15] + b"\x7f")),
                             ("non-ASCII", key_image(iv=TEST_IV.encode()[:15] + b"\xe4")),
                             ("without NUL", key_image(terminator=b"x"))):
            with self.subTest(case=label):
                with self.assertRaisesRegex(ValueError, "printable ASCII") as caught:
                    extract_key_iv(image, self.segments(image))
                self.assertNotIn(TEST_KEY, str(caught.exception))
        with self.assertRaisesRegex(ValueError, "outside"):
            extract_key_iv(example_image(), self.segments(example_image()))

    def test_only_the_reference_image_yields_a_file(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "key"
            with self.assertRaisesRegex(ValueError, "reference image"):
                write_key_file(target, key_image())
            self.assertFalse(target.exists())

    def test_target_file_mode_0600_and_no_overwrite(self):
        image = key_image()
        with mock.patch.object(firmware_info, "REFERENCE_SHA256", hashlib.sha256(image).hexdigest()):
            with tempfile.TemporaryDirectory() as temp:
                target = Path(temp) / "key"
                old_umask = os.umask(0)
                try:
                    write_key_file(target, image)
                finally:
                    os.umask(old_umask)
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
                self.assertEqual(target.read_text(), f"{TEST_KEY}\n{TEST_IV}\n")
                with self.assertRaisesRegex(ValueError, "already exists"):
                    write_key_file(target, image)
                self.assertEqual(target.read_text(), f"{TEST_KEY}\n{TEST_IV}\n")

    def test_tool_never_prints_the_values_to_stdout(self):
        image = key_image()
        digest = hashlib.sha256(image).hexdigest()
        with tempfile.TemporaryDirectory() as temp:
            source, target = Path(temp) / "image.bin", Path(temp) / "key"
            source.write_bytes(image)
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(firmware_info, "REFERENCE_SHA256", digest), \
                    mock.patch.object(firmware_info, "CODE_SITES_44", ()), \
                    mock.patch.object(firmware_info, "CALLS_44", ()), \
                    mock.patch.object(sys, "argv", ["firmware_info.py", str(source), "--key-file", str(target)]), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                firmware_info.main()
            self.assertEqual(target.read_text(), f"{TEST_KEY}\n{TEST_IV}\n")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertIn("key_file", out.getvalue())
            self.assertNotIn(TEST_KEY, out.getvalue() + err.getvalue())
            self.assertNotIn(TEST_IV, out.getvalue() + err.getvalue())
            # Second run: file exists, exit 2 without printing the values.
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(firmware_info, "REFERENCE_SHA256", digest), \
                    mock.patch.object(firmware_info, "CODE_SITES_44", ()), \
                    mock.patch.object(firmware_info, "CALLS_44", ()), \
                    mock.patch.object(sys, "argv", ["firmware_info.py", str(source), "--key-file", str(target)]), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as caught:
                    firmware_info.main()
            self.assertEqual(caught.exception.code, 2)
            self.assertIn("already exists", err.getvalue())
            self.assertEqual(out.getvalue(), "")
            self.assertNotIn(TEST_KEY, err.getvalue())
