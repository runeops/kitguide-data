"""Minimal CBOR decoder/encoder (RFC 8949) for Auctionator's price database.

Stdlib only: the PC zip cannot depend on a third-party CBOR package.
Supports the definite-length types Auctionator and C_EncodingUtil emit
(unsigned/negative ints, bytes, text, arrays, maps, tags unwrapped,
bools, null, half/float/double). Indefinite arrays and maps are accepted.
Raises CborError on anything else, so a bad blob becomes a note, not a crash.
"""
from __future__ import annotations

import struct


class CborError(ValueError):
    """Bytes are not a CBOR value this decoder accepts."""


def decode(data) -> object:
    if not isinstance(data, (bytes, bytearray)):
        raise CborError("CBOR input is not bytes")
    value, rest = _read(bytes(data), 0)
    if rest != len(data):
        raise CborError(f"trailing {len(data) - rest} bytes after a CBOR value")
    return value


def encode(value) -> bytes:
    return _write(value)


def _read(buf: bytes, i: int):
    if i >= len(buf):
        raise CborError("truncated CBOR")
    b = buf[i]
    major, addl = b >> 5, b & 0x1F
    i += 1
    if major == 6:
        _, i = _length(buf, i, addl)  # tag value ignored
        return _read(buf, i)
    if major == 7:
        return _simple(buf, i, addl)
    n, i = _length(buf, i, addl)
    if major == 0:
        return n, i
    if major == 1:
        return -1 - n, i
    if major == 2:
        if i + n > len(buf):
            raise CborError("truncated CBOR bytes")
        return buf[i:i + n], i + n
    if major == 3:
        if i + n > len(buf):
            raise CborError("truncated CBOR text")
        try:
            return buf[i:i + n].decode("utf-8"), i + n
        except UnicodeDecodeError as exc:
            raise CborError("CBOR text is not UTF-8") from exc
    if major == 4:
        return _array(buf, i, n)
    if major == 5:
        return _map(buf, i, n)
    raise CborError(f"unsupported CBOR major type {major}")


def _length(buf, i, addl):
    if addl < 24:
        return addl, i
    if addl == 24:
        if i >= len(buf):
            raise CborError("truncated CBOR")
        return buf[i], i + 1
    if addl == 25:
        if i + 2 > len(buf):
            raise CborError("truncated CBOR")
        return struct.unpack(">H", buf[i:i + 2])[0], i + 2
    if addl == 26:
        if i + 4 > len(buf):
            raise CborError("truncated CBOR")
        return struct.unpack(">I", buf[i:i + 4])[0], i + 4
    if addl == 27:
        if i + 8 > len(buf):
            raise CborError("truncated CBOR")
        return struct.unpack(">Q", buf[i:i + 8])[0], i + 8
    if addl == 31:
        return None, i  # indefinite
    raise CborError(f"bad CBOR additional info {addl}")


def _simple(buf, i, addl):
    if addl == 20:
        return False, i
    if addl == 21:
        return True, i
    if addl in (22, 23):
        return None, i
    if addl == 25:
        if i + 2 > len(buf):
            raise CborError("truncated CBOR")
        return _half(struct.unpack(">H", buf[i:i + 2])[0]), i + 2
    if addl == 26:
        if i + 4 > len(buf):
            raise CborError("truncated CBOR")
        return struct.unpack(">f", buf[i:i + 4])[0], i + 4
    if addl == 27:
        if i + 8 > len(buf):
            raise CborError("truncated CBOR")
        return struct.unpack(">d", buf[i:i + 8])[0], i + 8
    raise CborError(f"unsupported CBOR simple {addl}")


def _half(u):
    sign, exp, frac = u >> 15, (u >> 10) & 0x1F, u & 0x3FF
    if exp == 0:
        val = (frac / 1024.0) * (2 ** -14)
    elif exp == 0x1F:
        val = float("inf") if frac == 0 else float("nan")
    else:
        val = (1 + frac / 1024.0) * (2 ** (exp - 15))
    return -val if sign else val


def _array(buf, i, n):
    out = []
    if n is None:
        while True:
            if i >= len(buf):
                raise CborError("unterminated CBOR array")
            if buf[i] == 0xFF:
                return out, i + 1
            v, i = _read(buf, i)
            out.append(v)
    for _ in range(n):
        v, i = _read(buf, i)
        out.append(v)
    return out, i


def _map(buf, i, n):
    out = {}
    count = 0
    while True:
        if n is None:
            if i >= len(buf):
                raise CborError("unterminated CBOR map")
            if buf[i] == 0xFF:
                return out, i + 1
        elif count >= n:
            return out, i
        k, i = _read(buf, i)
        v, i = _read(buf, i)
        out[k] = v
        count += 1


def _head(major, n):
    if n < 24:
        return bytes([(major << 5) | n])
    if n < 256:
        return bytes([(major << 5) | 24, n])
    if n < 65536:
        return bytes([(major << 5) | 25]) + struct.pack(">H", n)
    if n < 2 ** 32:
        return bytes([(major << 5) | 26]) + struct.pack(">I", n)
    return bytes([(major << 5) | 27]) + struct.pack(">Q", n)


def _write(value) -> bytes:
    if value is None:
        return b"\xf6"
    if value is False:
        return b"\xf4"
    if value is True:
        return b"\xf5"
    if isinstance(value, bool):  # noqa: already handled
        return b"\xf5" if value else b"\xf4"
    if isinstance(value, int) and not isinstance(value, bool):
        if 0 <= value:
            return _head(0, value)
        return _head(1, -1 - value)
    if isinstance(value, bytes):
        return _head(2, len(value)) + value
    if isinstance(value, str):
        raw = value.encode("utf-8")
        return _head(3, len(raw)) + raw
    if isinstance(value, float):
        return b"\xfb" + struct.pack(">d", value)
    if isinstance(value, (list, tuple)):
        out = [_head(4, len(value))]
        out.extend(_write(v) for v in value)
        return b"".join(out)
    if isinstance(value, dict):
        out = [_head(5, len(value))]
        for k, v in value.items():
            out.append(_write(k))
            out.append(_write(v))
        return b"".join(out)
    raise CborError(f"cannot encode {type(value).__name__}")
