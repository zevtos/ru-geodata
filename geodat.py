"""Reading and writing Xray geo protobuf files (geosite.dat and geoip.dat)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Iterator, Sequence

DOMAIN_TYPES = {0: "keyword", 1: "regexp", 2: "domain", 3: "full"}

_LENGTH_DELIMITED = 2
_VARINT = 0


class GeoFileError(ValueError):
    """The bytes are not a geo file this module can read."""


@dataclass(frozen=True)
class Entry:
    tag: str
    records: tuple[bytes, ...]
    extra: bytes = b""


def _read_varint(buf: memoryview, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if pos >= len(buf) or shift > 63:
            raise GeoFileError("truncated varint")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _fields(buf: memoryview) -> Iterator[tuple[int, int, memoryview | int, memoryview]]:
    pos = 0
    while pos < len(buf):
        start = pos
        key, pos = _read_varint(buf, pos)
        number, wire = key >> 3, key & 7
        if wire == _VARINT:
            value, pos = _read_varint(buf, pos)
        elif wire == _LENGTH_DELIMITED:
            length, pos = _read_varint(buf, pos)
            if pos + length > len(buf):
                raise GeoFileError("truncated field")
            value = buf[pos : pos + length]
            pos += length
        else:
            raise GeoFileError(f"unexpected wire type {wire}")
        yield number, wire, value, buf[start:pos]


def _length_delimited(number: int, payload: bytes) -> bytes:
    return _encode_varint(number << 3 | _LENGTH_DELIMITED) + _encode_varint(len(payload)) + payload


def read_entries(data: bytes, tags: Iterable[str]) -> dict[str, Entry]:
    wanted = {tag.lower() for tag in tags}
    found: dict[str, Entry] = {}
    for number, wire, entry, _ in _fields(memoryview(data)):
        if number != 1 or wire != _LENGTH_DELIMITED:
            continue
        tag = None
        records: list[bytes] = []
        extra = bytearray()
        for field, field_wire, value, encoded in _fields(entry):
            if field == 1 and field_wire == _LENGTH_DELIMITED:
                tag = bytes(value).decode("utf-8", "replace").lower()
                if tag not in wanted:
                    break
            elif field == 2 and field_wire == _LENGTH_DELIMITED:
                records.append(bytes(value))
            else:
                extra += encoded
        if tag in wanted:
            found[tag] = Entry(tag=tag, records=tuple(records), extra=bytes(extra))
    return found


def domain(record: bytes) -> tuple[str, str]:
    kind, value = 0, ""
    for field, wire, payload, _ in _fields(memoryview(record)):
        if field == 1 and wire == _VARINT:
            kind = payload
        elif field == 2 and wire == _LENGTH_DELIMITED:
            value = bytes(payload).decode("utf-8", "replace")
    return DOMAIN_TYPES.get(kind, str(kind)), value


def domain_record(kind: str, value: str) -> bytes:
    code = {name: number for number, name in DOMAIN_TYPES.items()}[kind]
    head = _encode_varint(1 << 3 | _VARINT) + _encode_varint(code) if code else b""
    return head + _length_delimited(2, value.encode("utf-8"))


def write(entries: Iterable[tuple[str, Sequence[bytes], bytes]]) -> bytes:
    out = bytearray()
    for tag, records, extra in entries:
        body = bytearray(_length_delimited(1, tag.upper().encode("utf-8")))
        for record in records:
            body += _length_delimited(2, record)
        body += extra
        out += _length_delimited(1, bytes(body))
    return bytes(out)
