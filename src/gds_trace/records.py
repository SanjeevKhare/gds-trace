"""Read binary GDSII records without interpreting layout geometry."""

from dataclasses import dataclass
from struct import Struct
from typing import BinaryIO, Iterator


_HEADER = Struct(">HBB")
_ENDLIB = 0x04


class GDSReadError(ValueError):
    """Invalid or unsupported input at a byte offset in the GDSII stream."""

    def __init__(self, offset: int, detail: str, *, cell: str | None = None):
        self.offset = offset
        self.detail = detail
        self.cell = cell
        context = f" in cell {cell!r}" if cell is not None else ""
        super().__init__(f"byte {offset}{context}: {detail}")


@dataclass(frozen=True)
class Record:
    """A complete stream record with its zero-based byte offset."""

    offset: int
    length: int
    record_type: int
    data_type: int
    payload: bytes


def _read(stream: BinaryIO, size: int) -> bytes:
    data = stream.read(size)
    if not isinstance(data, bytes):
        raise TypeError("GDSII input must be an open binary stream")
    if not data or len(data) == size:
        return data
    buffer = bytearray(data)
    while len(buffer) < size:
        part = stream.read(size - len(buffer))
        if not part:
            break
        buffer.extend(part)
    return bytes(buffer)


def iter_records(stream: BinaryIO) -> Iterator[Record]:
    """Yield complete records from a stream positioned at the beginning of a layout.

    Offsets are relative to the starting stream position. Zero padding after
    ENDLIB is accepted. The caller owns the stream.
    """
    offset = 0
    while header := _read(stream, _HEADER.size):
        if len(header) != _HEADER.size:
            raise GDSReadError(offset, "truncated record header")
        length, record_type, data_type = _HEADER.unpack(header)
        if length < _HEADER.size or length % 2:
            raise GDSReadError(offset, f"invalid record length {length}")
        payload = _read(stream, length - _HEADER.size)
        if len(payload) != length - _HEADER.size:
            raise GDSReadError(offset, f"truncated payload for record 0x{record_type:02x}")
        yield Record(offset, length, record_type, data_type, payload)
        offset += length

        if record_type == _ENDLIB:
            while padding := _read(stream, 8192):
                if padding.strip(b"\x00"):
                    index = len(padding) - len(padding.lstrip(b"\x00"))
                    raise GDSReadError(offset + index, "nonzero data after ENDLIB")
                offset += len(padding)
            return
