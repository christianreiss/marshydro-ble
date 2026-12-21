"""AES-128 in CBC mode with PKCS#7 in pure Python (FIPS 197, NIST SP 800-38A).

The module is meant for the short BLE requests of the MH-CB43 and is not designed for speed
or side-channel resistance.
"""


def _build_sbox():
    """Compute the S-box from the multiplicative inverse in GF(2^8) and the affine transformation."""
    sbox = [0] * 256
    p = q = 1
    while True:
        p ^= (p << 1) & 0xff ^ (0x1b if p & 0x80 else 0)  # p *= 3
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xff
        if q & 0x80:
            q ^= 0x09  # q /= 3
        rotated = q
        value = q
        for _ in range(4):
            rotated = ((rotated << 1) | (rotated >> 7)) & 0xff
            value ^= rotated
        sbox[p] = value ^ 0x63
        if p == 1:
            break
    sbox[0] = 0x63
    return sbox


def _multiply(a, b):
    result = 0
    while b:
        if b & 1:
            result ^= a
        a = ((a << 1) ^ 0x11b) if a & 0x80 else a << 1
        b >>= 1
    return result


SBOX = _build_sbox()
INVERSE_SBOX = [0] * 256
for _index, _value in enumerate(SBOX):
    INVERSE_SBOX[_value] = _index
MUL = {factor: [_multiply(value, factor) for value in range(256)] for factor in (2, 3, 9, 11, 13, 14)}
BLOCK = 16
# Row-wise reordering of the column-major state (index = row + 4 * column).
SHIFT_ROWS = [row + 4 * ((column + row) % 4) for column in range(4) for row in range(4)]
INVERSE_SHIFT_ROWS = [row + 4 * ((column - row) % 4) for column in range(4) for row in range(4)]


def expand_key(key):
    """Derive eleven round keys of 16 bytes each from a 16-byte key."""
    if len(key) != BLOCK:
        raise ValueError("AES-128 needs a key of exactly 16 bytes")
    words = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    rcon = 1
    for i in range(4, 44):
        word = list(words[i - 1])
        if i % 4 == 0:
            word = [SBOX[b] for b in word[1:] + word[:1]]
            word[0] ^= rcon
            rcon = _multiply(rcon, 2)
        words.append([a ^ b for a, b in zip(words[i - 4], word)])
    return [[b for word in words[4 * r:4 * r + 4] for b in word] for r in range(11)]


def _mix(state, inverse):
    factors = (14, 11, 13, 9) if inverse else (2, 3, 1, 1)
    out = []
    for column in range(0, 16, 4):
        a = state[column:column + 4]
        for row in range(4):
            value = 0
            for i in range(4):
                factor = factors[(i - row) % 4]
                value ^= a[i] if factor == 1 else MUL[factor][a[i]]
            out.append(value)
    return out


def encrypt_block(round_keys, block):
    state = [a ^ b for a, b in zip(block, round_keys[0])]
    for number in range(1, 11):
        state = [SBOX[state[i]] for i in SHIFT_ROWS]
        if number < 10:
            state = _mix(state, False)
        state = [a ^ b for a, b in zip(state, round_keys[number])]
    return bytes(state)


def decrypt_block(round_keys, block):
    state = list(block)
    for number in range(10, 0, -1):
        state = [a ^ b for a, b in zip(state, round_keys[number])]
        if number < 10:
            state = _mix(state, True)
        state = [INVERSE_SBOX[state[i]] for i in INVERSE_SHIFT_ROWS]
    return bytes(a ^ b for a, b in zip(state, round_keys[0]))


def _check(key, iv, data):
    if len(iv) != BLOCK:
        raise ValueError("The initialization vector needs exactly 16 bytes")
    if len(data) % BLOCK:
        raise ValueError("The length is not a multiple of 16 bytes")
    return expand_key(key)


def cbc_encrypt_blocks(key, iv, data):
    """CBC without padding. The length must be a multiple of 16."""
    round_keys = _check(key, iv, data)
    previous = bytes(iv)
    out = bytearray()
    for start in range(0, len(data), BLOCK):
        block = bytes(a ^ b for a, b in zip(data[start:start + BLOCK], previous))
        previous = encrypt_block(round_keys, block)
        out += previous
    return bytes(out)


def cbc_decrypt_blocks(key, iv, data):
    """CBC without removing the padding."""
    round_keys = _check(key, iv, data)
    previous = bytes(iv)
    out = bytearray()
    for start in range(0, len(data), BLOCK):
        block = bytes(data[start:start + BLOCK])
        out += bytes(a ^ b for a, b in zip(decrypt_block(round_keys, block), previous))
        previous = block
    return bytes(out)


def pad(data):
    """PKCS#7. A full last block is followed by a whole padding block."""
    count = BLOCK - len(data) % BLOCK
    return bytes(data) + bytes((count,)) * count


def unpad(data):
    if not data or len(data) % BLOCK:
        raise ValueError("Invalid length of the decrypted text")
    count = data[-1]
    if not 1 <= count <= BLOCK or data[-count:] != bytes((count,)) * count:
        raise ValueError("Invalid PKCS#7 padding")
    return bytes(data[:-count])


def encrypt_cbc(key, iv, plaintext):
    return cbc_encrypt_blocks(key, iv, pad(plaintext))


def decrypt_cbc(key, iv, ciphertext):
    return unpad(cbc_decrypt_blocks(key, iv, ciphertext))
