"""Check AES-128 against the official vectors and, if available, against openssl."""
import os
import shutil
import subprocess
import unittest

import aes128


NIST_KEY = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")
NIST_IV = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
NIST_PLAIN = bytes.fromhex("6bc1bee22e409f96e93d7e117393172a" "ae2d8a571e03ac9c9eb76fac45af8e51"
                           "30c81c46a35ce411e5fbc1191a0a52ef" "f69f2445df4f9b17ad2b417be66c3710")
NIST_CIPHER = bytes.fromhex("7649abac8119b246cee98e9b12e9197d" "5086cb9b507219ee95db113a917678b2"
                            "73bed6b8e3c1743b7116e69e22229516" "3ff1caa1681fac09120eca307586e1a7")


class AesTest(unittest.TestCase):
    def test_fips_197_appendix_c1(self):
        keys = aes128.expand_key(bytes(range(16)))
        plain = bytes.fromhex("00112233445566778899aabbccddeeff")
        cipher = bytes.fromhex("69c4e0d86a7b0430d8cdb78070b4c55a")
        self.assertEqual(aes128.encrypt_block(keys, plain), cipher)
        self.assertEqual(aes128.decrypt_block(keys, cipher), plain)

    def test_fips_197_appendix_b(self):
        keys = aes128.expand_key(bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c"))
        plain = bytes.fromhex("3243f6a8885a308d313198a2e0370734")
        cipher = bytes.fromhex("3925841d02dc09fbdc118597196a0b32")
        self.assertEqual(aes128.encrypt_block(keys, plain), cipher)
        self.assertEqual(aes128.decrypt_block(keys, cipher), plain)

    def test_sbox_corner_values(self):
        self.assertEqual((aes128.SBOX[0], aes128.SBOX[1], aes128.SBOX[0x53], aes128.SBOX[0xff]),
                         (0x63, 0x7c, 0xed, 0x16))

    def test_nist_sp800_38a_cbc_aes128_all_four_blocks(self):
        self.assertEqual(aes128.cbc_encrypt_blocks(NIST_KEY, NIST_IV, NIST_PLAIN), NIST_CIPHER)
        self.assertEqual(aes128.cbc_decrypt_blocks(NIST_KEY, NIST_IV, NIST_CIPHER), NIST_PLAIN)

    def test_pkcs7_padding(self):
        for size in (0, 1, 15, 16, 17, 57, 64):
            data = bytes(i % 251 for i in range(size))
            padded = aes128.pad(data)
            self.assertEqual(len(padded) % 16, 0)
            self.assertGreater(len(padded), len(data))
            self.assertEqual(aes128.unpad(padded), data)
        self.assertEqual(aes128.pad(b"x" * 16)[16:], b"\x10" * 16)
        self.assertEqual(len(aes128.encrypt_cbc(NIST_KEY, NIST_IV, b"x" * 57)), 64)

    def test_cbc_with_padding_round_trip(self):
        for size in (0, 1, 16, 57, 400, 401):
            plain = bytes(i % 251 for i in range(size))
            cipher = aes128.encrypt_cbc(NIST_KEY, NIST_IV, plain)
            self.assertEqual(aes128.decrypt_cbc(NIST_KEY, NIST_IV, cipher), plain)

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            aes128.expand_key(bytes(15))
        with self.assertRaises(ValueError):
            aes128.encrypt_cbc(NIST_KEY, bytes(8), b"x")
        with self.assertRaises(ValueError):
            aes128.decrypt_cbc(NIST_KEY, NIST_IV, bytes(17))
        with self.assertRaises(ValueError):
            aes128.decrypt_cbc(NIST_KEY, NIST_IV, b"")
        broken = bytearray(aes128.encrypt_cbc(NIST_KEY, NIST_IV, b"hello"))
        broken[-1] ^= 1
        with self.assertRaises(ValueError):
            aes128.decrypt_cbc(NIST_KEY, NIST_IV, bytes(broken))
        for tail in (b"\x00" * 16, b"\x11" * 16, b"a" * 14 + b"\x01\x02", b"a" * 14 + b"\x03\x03"):
            with self.assertRaises(ValueError):
                aes128.unpad(tail)

    def test_comparison_with_openssl_if_available(self):
        openssl = shutil.which("openssl")
        if not openssl:
            return
        key, iv = b"TestKeyNumber001", b"TestVector000001"
        for size in (0, 15, 16, 57, 1000):
            plain = bytes((i * 7) % 256 for i in range(size))
            command = [openssl, "enc", "-aes-128-cbc", "-K", key.hex(), "-iv", iv.hex()]
            try:
                reference = subprocess.run(command, input=plain, capture_output=True, timeout=20,
                                           env=dict(os.environ, OPENSSL_CONF="/dev/null"))
            except (OSError, subprocess.SubprocessError):
                return
            if reference.returncode != 0:
                return
            self.assertEqual(aes128.encrypt_cbc(key, iv, plain), reference.stdout)
            back = subprocess.run(command + ["-d"], input=reference.stdout, capture_output=True, timeout=20,
                                  env=dict(os.environ, OPENSSL_CONF="/dev/null"))
            if back.returncode == 0:
                self.assertEqual(aes128.decrypt_cbc(key, iv, reference.stdout), back.stdout)
