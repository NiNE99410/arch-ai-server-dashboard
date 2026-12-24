"""Small dependency-free crypto helpers for the dashboard.

Implements AES-256-GCM (NIST FIPS 197 + SP 800-38D) and PBKDF2-HMAC-SHA256
using only the Python standard library.  The dashboard keeps its own API key
tokens encrypted at rest and uses the same primitive for encrypted API-key
export files (PBKDF2-SHA256 + AES-256-GCM).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets


# ---------------------------------------------------------------------------
# AES (128/192/256) block encryption
# ---------------------------------------------------------------------------
def _gmul(a: int, b: int) -> int:
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return p


def _inv8(a: int) -> int:
    if a == 0:
        return 0
    # a^254 in GF(2^8)
    r = 1
    base = a
    e = 254
    while e:
        if e & 1:
            r = _gmul(r, base)
        base = _gmul(base, base)
        e >>= 1
    return r


def _rotl8(x: int, n: int) -> int:
    return ((x << n) | (x >> (8 - n))) & 0xFF


def _make_sbox():
    out = []
    for x in range(256):
        inv = _inv8(x)
        out.append(
            inv
            ^ _rotl8(inv, 1)
            ^ _rotl8(inv, 2)
            ^ _rotl8(inv, 3)
            ^ _rotl8(inv, 4)
            ^ 0x63
        )
    return out


_SBOX = _make_sbox()


def _expand_key(key: bytes):
    nk = len(key) // 4
    if nk not in (4, 6, 8):
        raise ValueError("AES key must be 16, 24 or 32 bytes")
    nr = {4: 10, 6: 12, 8: 14}[nk]
    w = [list(key[i * 4:(i + 1) * 4]) for i in range(nk)]
    rcon = 1
    for i in range(nk, 4 * (nr + 1)):
        temp = list(w[i - 1])
        if i % nk == 0:
            temp = temp[1:] + temp[:1]
            temp = [_SBOX[b] for b in temp]
            temp[0] ^= rcon
            rcon = _gmul(rcon, 2)
        elif nk > 6 and i % nk == 4:
            temp = [_SBOX[b] for b in temp]
        w.append([w[i - nk][j] ^ temp[j] for j in range(4)])
    return w, nr


def _add_round_key(state: list[int], words, rnd: int) -> None:
    for c in range(4):
        word = words[rnd * 4 + c]
        for r in range(4):
            state[c * 4 + r] ^= word[r]


def _shift_rows(state: list[int]) -> list[int]:
    return [
        state[0], state[5], state[10], state[15],
        state[4], state[9], state[14], state[3],
        state[8], state[13], state[2], state[7],
        state[12], state[1], state[6], state[11],
    ]


def _mix_columns(state: list[int]) -> None:
    for c in range(4):
        i = c * 4
        a0, a1, a2, a3 = state[i:i + 4]
        state[i] = _gmul(a0, 2) ^ _gmul(a1, 3) ^ a2 ^ a3
        state[i + 1] = a0 ^ _gmul(a1, 2) ^ _gmul(a2, 3) ^ a3
        state[i + 2] = a0 ^ a1 ^ _gmul(a2, 2) ^ _gmul(a3, 3)
        state[i + 3] = _gmul(a0, 3) ^ a1 ^ a2 ^ _gmul(a3, 2)


def aes_encrypt_block(key: bytes, block: bytes) -> bytes:
    if len(block) != 16:
        raise ValueError("AES block must be 16 bytes")
    words, nr = _expand_key(key)
    state = list(block)
    _add_round_key(state, words, 0)
    for rnd in range(1, nr):
        state = [_SBOX[b] for b in state]
        state = _shift_rows(state)
        _mix_columns(state)
        _add_round_key(state, words, rnd)
    state = [_SBOX[b] for b in state]
    state = _shift_rows(state)
    _add_round_key(state, words, nr)
    return bytes(state)


# ---------------------------------------------------------------------------
# GCM (Galois/Counter Mode) with 12-byte nonces (and generic nonce fallback)
# ---------------------------------------------------------------------------
def _gf128_mul(x: int, y: int) -> int:
    z = 0
    v = y
    for i in range(128):
        if (x >> (127 - i)) & 1:
            z ^= v
        if v & 1:
            v = (v >> 1) ^ 0xE1000000000000000000000000000000
        else:
            v >>= 1
    return z


def _ghash(h: int, aad: bytes, ciphertext: bytes) -> int:
    data = bytearray()
    for chunk in (aad, ciphertext):
        if chunk:
            data.extend(chunk)
            if len(chunk) % 16:
                data.extend(b"\x00" * (16 - (len(chunk) % 16)))
    data.extend((len(aad) * 8).to_bytes(8, "big"))
    data.extend((len(ciphertext) * 8).to_bytes(8, "big"))
    y = 0
    for i in range(0, len(data), 16):
        block = int.from_bytes(data[i:i + 16], "big")
        y = _gf128_mul(y ^ block, h)
    return y


def _inc32(counter: bytes) -> bytes:
    n = (int.from_bytes(counter[12:], "big") + 1) & 0xFFFFFFFF
    return counter[:12] + n.to_bytes(4, "big")


def _gcm_j0(h: int, nonce: bytes) -> bytes:
    if len(nonce) == 12:
        return nonce + b"\x00\x00\x00\x01"
    pad = b"\x00" * ((16 - (len(nonce) % 16)) % 16)
    y = _ghash(h, b"", nonce + pad)
    # _ghash appends length(ciphertext)=0 already; we need length(nonce)
    # Recompute directly as GHASH(H, nonce || pad || 0^64 || len(nonce)_64).
    data = nonce + pad + b"\x00" * 8 + (len(nonce) * 8).to_bytes(8, "big")
    y = 0
    for i in range(0, len(data), 16):
        block = int.from_bytes(data[i:i + 16], "big")
        y = _gf128_mul(y ^ block, h)
    return y.to_bytes(16, "big")


def aes_gcm_encrypt(key: bytes, nonce: bytes, plaintext: bytes, aad: bytes = b"") -> bytes:
    """Return ciphertext || 16-byte GCM tag."""
    if len(nonce) < 1:
        raise ValueError("GCM nonce must not be empty")
    h = int.from_bytes(aes_encrypt_block(key, b"\x00" * 16), "big")
    j0 = _gcm_j0(h, nonce)
    out = bytearray()
    counter = j0
    for i in range(0, len(plaintext), 16):
        counter = _inc32(counter)
        ks = aes_encrypt_block(key, counter)
        chunk = plaintext[i:i + 16]
        out.extend(bytes(a ^ b for a, b in zip(chunk, ks[:len(chunk)])))
    ct = bytes(out)
    s = _ghash(h, aad or b"", ct)
    tag = bytes(a ^ b for a, b in zip(aes_encrypt_block(key, j0), s.to_bytes(16, "big")))
    return ct + tag


def aes_gcm_decrypt(key: bytes, nonce: bytes, data: bytes, aad: bytes = b"") -> bytes:
    """Verify tag and return plaintext. Raises ValueError on any failure."""
    if len(data) < 16:
        raise ValueError("ciphertext too short")
    ct, tag = data[:-16], data[-16:]
    h = int.from_bytes(aes_encrypt_block(key, b"\x00" * 16), "big")
    j0 = _gcm_j0(h, nonce)
    s = _ghash(h, aad or b"", ct)
    want = bytes(a ^ b for a, b in zip(aes_encrypt_block(key, j0), s.to_bytes(16, "big")))
    if not hmac.compare_digest(tag, want):
        raise ValueError("authentication failed")
    out = bytearray()
    counter = j0
    for i in range(0, len(ct), 16):
        counter = _inc32(counter)
        ks = aes_encrypt_block(key, counter)
        chunk = ct[i:i + 16]
        out.extend(bytes(a ^ b for a, b in zip(chunk, ks[:len(chunk)])))
    return bytes(out)


# ---------------------------------------------------------------------------
# KDF + encoding helpers
# ---------------------------------------------------------------------------
def pbkdf2_key(password: str, salt: bytes, iterations: int = 210_000, dklen: int = 32) -> bytes:
    return hashlib.pbkdf2_hmac(
        "sha256", str(password).encode("utf-8"), salt, max(1, int(iterations)), dklen=dklen
    )


def b64e(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def b64d(text: str) -> bytes:
    return base64.b64decode(str(text).encode("ascii"), validate=True)


def random_bytes(n: int) -> bytes:
    return secrets.token_bytes(n)
