"""Optional at-rest encryption for the ZDR spool.

Pure-stdlib AES-256-CTR + HMAC-SHA256 (encrypt-then-MAC) with deterministic
nonces derived from the event context and plaintext digest. No RNG, no external
dependencies. Encryption is opt-in via ``NIURA_SPOOL_KEY_FILE``; the key file
must be 0600 and contain at least 32 bytes (64 hex chars or raw bytes).
"""
from __future__ import annotations

import hashlib
import hmac
from pathlib import Path
from typing import Tuple

MAGIC = b"NIURAENC1"
NONCE_LEN = 12
TAG_LEN = 32
MIN_KEY_BYTES = 32

SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)
RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36, 0x6C, 0xD8, 0xAB, 0x4D)


class SpoolDecryptError(ValueError):
    """Raised when an encrypted spool payload fails integrity/format checks."""


def _xtime(value: int) -> int:
    return ((value << 1) ^ 0x1B) & 0xFF if value & 0x80 else (value << 1) & 0xFF


def _expand_key(key: bytes) -> list[bytes]:
    words = [list(key[i : i + 4]) for i in range(0, 32, 4)]
    for i in range(8, 60):
        temp = list(words[i - 1])
        if i % 8 == 0:
            temp = temp[1:] + temp[:1]
            temp = [SBOX[b] for b in temp]
            temp[0] ^= RCON[i // 8 - 1]
        elif i % 8 == 4:
            temp = [SBOX[b] for b in temp]
        words.append([words[i - 8][j] ^ temp[j] for j in range(4)])
    return [bytes(sum(words[r * 4 : (r + 1) * 4], [])) for r in range(15)]


def aes256_encrypt_block(block: bytes, round_keys: list[bytes]) -> bytes:
    if len(block) != 16:
        raise ValueError("AES block must be 16 bytes")
    s = [block[i] ^ round_keys[0][i] for i in range(16)]
    for r in range(1, 15):
        s = [SBOX[b] for b in s]
        s = [
            s[0], s[5], s[10], s[15],
            s[4], s[9], s[14], s[3],
            s[8], s[13], s[2], s[7],
            s[12], s[1], s[6], s[11],
        ]
        if r != 14:
            mixed = []
            for c in range(4):
                a0, a1, a2, a3 = s[4 * c : 4 * c + 4]
                t = a0 ^ a1 ^ a2 ^ a3
                mixed.extend(
                    [
                        a0 ^ t ^ _xtime(a0 ^ a1),
                        a1 ^ t ^ _xtime(a1 ^ a2),
                        a2 ^ t ^ _xtime(a2 ^ a3),
                        a3 ^ t ^ _xtime(a3 ^ a0),
                    ]
                )
            s = mixed
        rk = round_keys[r]
        s = [s[i] ^ rk[i] for i in range(16)]
    return bytes(s)


def _ctr_xor(data: bytes, key: bytes, nonce: bytes) -> bytes:
    round_keys = _expand_key(key)
    out = bytearray(len(data))
    counter = 1
    for offset in range(0, len(data), 16):
        block = nonce + counter.to_bytes(4, "big")
        keystream = aes256_encrypt_block(block, round_keys)
        chunk = data[offset : offset + 16]
        for i, byte in enumerate(chunk):
            out[offset + i] = byte ^ keystream[i]
        counter += 1
    return bytes(out)


def load_key(path: Path) -> bytes:
    try:
        raw = Path(path).expanduser().read_bytes()
    except OSError as exc:
        raise ValueError("cannot read spool key file: %s" % type(exc).__name__)
    candidate = raw.strip()
    if len(candidate) == 64:
        try:
            return bytes.fromhex(candidate.decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    if len(raw) < MIN_KEY_BYTES:
        raise ValueError("spool key must be at least %d bytes (64 hex chars or raw)" % MIN_KEY_BYTES)
    return raw


def _derive_keys(master: bytes) -> Tuple[bytes, bytes]:
    enc_key = hmac.new(master, b"niura-spool-enc-v1", hashlib.sha256).digest()
    mac_key = hmac.new(master, b"niura-spool-mac-v1", hashlib.sha256).digest()
    return enc_key, mac_key


def _nonce_for(plaintext: bytes, context: str) -> bytes:
    digest = hashlib.sha256(plaintext).digest()
    material = b"niura-spool-nonce-v1|" + context.encode("utf-8") + b"|" + digest
    return hashlib.sha256(material).digest()[:NONCE_LEN]


def encrypt(plaintext: bytes, key: bytes, context: str) -> bytes:
    enc_key, mac_key = _derive_keys(key)
    nonce = _nonce_for(plaintext, context)
    ciphertext = _ctr_xor(plaintext, enc_key, nonce)
    header = MAGIC + nonce + ciphertext
    tag = hmac.new(mac_key, header, hashlib.sha256).digest()
    return header + tag


def decrypt(blob: bytes, key: bytes) -> bytes:
    if not blob.startswith(MAGIC):
        raise SpoolDecryptError("bad magic")
    if len(blob) < len(MAGIC) + NONCE_LEN + TAG_LEN:
        raise SpoolDecryptError("truncated payload")
    header = blob[:-TAG_LEN]
    tag = blob[-TAG_LEN:]
    enc_key, mac_key = _derive_keys(key)
    expected = hmac.new(mac_key, header, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise SpoolDecryptError("integrity check failed")
    nonce = header[len(MAGIC) : len(MAGIC) + NONCE_LEN]
    ciphertext = header[len(MAGIC) + NONCE_LEN :]
    return _ctr_xor(ciphertext, enc_key, nonce)
