"""Parse GDSII libraries while preserving cell hierarchy and database coordinates."""

from collections.abc import Mapping
from dataclasses import dataclass
from math import ldexp
from os import PathLike
from struct import Struct, iter_unpack, unpack
from types import MappingProxyType
from typing import BinaryIO

from .records import GDSReadError, Record, iter_records


@dataclass(frozen=True)
class Units:
    """The two GDSII scales, both expressed per database unit."""

    database_in_user_units: float
    database_in_meters: float


@dataclass(frozen=True)
class Element:
    """An element with its original XY and its element-specific type code."""

    kind: str
    offset: int
    xy: tuple[tuple[int, int], ...]
    layer: int | None = None
    datatype: int | None = None
    target: str | None = None
    columns: int | None = None
    rows: int | None = None
    width: int | None = None
    path_type: int | None = None
    begin_extension: int | None = None
    end_extension: int | None = None
    text: str | None = None
    reflection: bool = False
    absolute_magnification: bool = False
    absolute_angle: bool = False
    magnification: float | None = None
    angle: float | None = None
    properties: tuple[tuple[int, str], ...] = ()
    extra_records: tuple[Record, ...] = ()


@dataclass(frozen=True)
class Cell:
    """A cell definition with elements in source order and its BGNSTR offset."""

    name: str
    elements: tuple[Element, ...]
    offset: int
    extra_records: tuple[Record, ...] = ()


@dataclass(frozen=True)
class Layout:
    """A parsed library with cell definitions keyed by their exact names."""

    name: str
    version: int
    units: Units
    cells: Mapping[str, Cell]
    top_cells: tuple[str, ...]
    extra_records: tuple[Record, ...] = ()


_ELEMENTS = {
    0x08: "BOUNDARY",
    0x09: "PATH",
    0x0A: "SREF",
    0x0B: "AREF",
    0x0C: "TEXT",
    0x15: "NODE",
    0x2D: "BOX",
}

# Record ID, element attribute, GDSII data type, and binary representation.
_FIELDS = {
    0x0D: ("layer", 2, Struct(">H")),
    0x0E: ("datatype", 2, Struct(">H")),
    0x0F: ("width", 3, Struct(">i")),
    0x12: ("target", 6, None),
    0x13: ("array_size", 2, Struct(">2h")),
    0x16: ("datatype", 2, Struct(">H")),  # TEXTTYPE
    0x19: ("text", 6, None),
    0x1A: ("transform", 1, Struct(">H")),
    0x1B: ("magnification", 5, None),
    0x1C: ("angle", 5, None),
    0x21: ("path_type", 2, Struct(">H")),
    0x2A: ("datatype", 2, Struct(">H")),  # NODETYPE
    0x2E: ("datatype", 2, Struct(">H")),  # BOXTYPE
    0x30: ("begin_extension", 3, Struct(">i")),
    0x31: ("end_extension", 3, Struct(">i")),
}

_LAYER = {0x0D}
_SWEEP = {0x0F, 0x21}
_TRANSFORM = {0x1A, 0x1B, 0x1C}
_REQUIRED_FIELDS = {
    "BOUNDARY": _LAYER | {0x0E},
    "PATH": _LAYER | {0x0E},
    "SREF": {0x12},
    "AREF": {0x12, 0x13},
    "TEXT": _LAYER | {0x16, 0x19},
    "NODE": _LAYER | {0x2A},
    "BOX": _LAYER | {0x2E},
}
_OPTIONAL_FIELDS = {
    "PATH": _SWEEP | {0x30, 0x31},
    "SREF": _TRANSFORM,
    "AREF": _TRANSFORM,
    "TEXT": _SWEEP | _TRANSFORM,
}

_ELEMENT_RECORDS = set(_FIELDS) | {0x10, 0x17, 0x26, 0x2B, 0x2C, 0x2F}
_STRUCTURE_RECORDS = {*_ELEMENTS, 0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x11}
_FIXED_POINT_COUNTS = {"SREF": 1, "AREF": 3, "TEXT": 1, "BOX": 5}
_MIN_POINT_COUNTS = {"BOUNDARY": 4, "PATH": 2, "NODE": 1}


def _check(record: Record, data_type: int, size: int | None = None) -> None:
    if record.data_type != data_type:
        raise GDSReadError(record.offset, f"wrong data type for record 0x{record.record_type:02x}")
    if size is not None and len(record.payload) != size:
        raise GDSReadError(record.offset, f"wrong payload size for record 0x{record.record_type:02x}")


def _string(record: Record, *, nonempty: bool = False) -> str:
    _check(record, 6)
    payload = record.payload.removesuffix(b"\x00")
    if b"\x00" in payload or (nonempty and not payload):
        raise GDSReadError(record.offset, "invalid GDSII string")
    try:
        return payload.decode("ascii")
    except UnicodeDecodeError as error:
        raise GDSReadError(record.offset, "non-ASCII GDSII string") from error


def _real8(data: bytes) -> float:
    # GDSII uses a base-16 exponent biased by 64 and a 56-bit fraction.
    exponent = 4 * ((data[0] & 0x7F) - 64) - 56
    fraction = int.from_bytes(data[1:], "big")
    return ldexp(-fraction if data[0] & 0x80 else fraction, exponent)


def _decode_field(record: Record) -> tuple[str, str | float | int | tuple[int, int]]:
    attribute, data_type, fmt = _FIELDS[record.record_type]
    if data_type == 6:
        return attribute, _string(record, nonempty=attribute == "target")
    if data_type == 5:
        _check(record, 5, 8)
        return attribute, _real8(record.payload)

    assert fmt is not None
    _check(record, data_type, fmt.size)
    values = fmt.unpack(record.payload)
    return attribute, values if attribute == "array_size" else values[0]


class _LayoutParser:
    def __init__(self, stream: BinaryIO):
        self.records = iter_records(stream)
        self.offset = 0

    def _next(self, expected: int | None = None) -> Record:
        record = next(self.records, None)
        if record is None:
            raise GDSReadError(self.offset, "unexpected end of stream")
        if expected is not None and record.record_type != expected:
            raise GDSReadError(record.offset, f"expected record 0x{expected:02x}")
        self.offset = record.offset + record.length
        return record

    def parse(self) -> Layout:
        header = self._next(0x00)
        _check(header, 2, 2)
        version, = unpack(">H", header.payload)
        begin = self._next(0x01)
        _check(begin, 2, 24)
        extras = [begin]
        name = None
        units = None
        cells: dict[str, Cell] = {}

        while (record := self._next()).record_type != 0x04:
            tag = record.record_type
            if tag == 0x02 and name is None:
                name = _string(record, nonempty=True)
            elif tag == 0x03 and name is not None and units is None:
                _check(record, 5, 16)
                units = Units(_real8(record.payload[:8]), _real8(record.payload[8:]))
                if units.database_in_user_units <= 0 or units.database_in_meters <= 0:
                    raise GDSReadError(record.offset, "both UNITS values must be positive")
            elif tag == 0x05 and units is not None:
                cell = self._cell(record)
                if cell.name in cells:
                    raise GDSReadError(cell.offset, f"duplicate cell name {cell.name!r}")
                cells[cell.name] = cell
            elif tag in _STRUCTURE_RECORDS or tag in _ELEMENT_RECORDS:
                raise GDSReadError(record.offset, f"unexpected library record 0x{tag:02x}")
            else:
                extras.append(record)

        _check(record, 0, 0)
        if name is None or units is None:
            raise GDSReadError(record.offset, "library requires LIBNAME and UNITS")
        next(self.records, None)  # Validate any post-ENDLIB padding.
        return Layout(name, version, units, MappingProxyType(cells), _top_cells(cells), tuple(extras))

    def _cell(self, begin: Record) -> Cell:
        _check(begin, 2, 24)
        name = _string(self._next(0x06), nonempty=True)
        elements = []
        extras = [begin]
        try:
            while (record := self._next()).record_type != 0x07:
                tag = record.record_type
                if tag in _ELEMENTS:
                    elements.append(self._element(record))
                elif tag in _STRUCTURE_RECORDS or tag in _ELEMENT_RECORDS:
                    raise GDSReadError(record.offset, f"unexpected cell record 0x{tag:02x}")
                else:
                    extras.append(record)
            _check(record, 0, 0)
        except GDSReadError as error:
            raise GDSReadError(error.offset, error.detail, cell=name) from error
        return Cell(name, tuple(elements), begin.offset, tuple(extras))

    def _element(self, begin: Record) -> Element:
        _check(begin, 0, 0)
        kind = _ELEMENTS[begin.record_type]
        required = _REQUIRED_FIELDS[kind]
        allowed = required | _OPTIONAL_FIELDS.get(kind, set())
        fields = {}
        seen = set()
        properties = []
        extras = []
        xy = None

        while (record := self._next()).record_type != 0x11:
            tag = record.record_type
            if tag in _FIELDS:
                if tag not in allowed or tag in seen:
                    raise GDSReadError(record.offset, f"unexpected or repeated {kind} field 0x{tag:02x}")
                attribute, value = _decode_field(record)
                fields[attribute] = value
                seen.add(tag)
            elif tag == 0x10:
                _check(record, 3)
                if xy is not None or len(record.payload) % 8:
                    raise GDSReadError(record.offset, "repeated or malformed XY record")
                xy = tuple(iter_unpack(">ii", record.payload))
                _check_xy(kind, xy, record.offset)
            elif tag == 0x2B:
                _check(record, 2, 2)
                attribute, = unpack(">H", record.payload)
                properties.append((attribute, _string(self._next(0x2C))))
            elif tag in _STRUCTURE_RECORDS or tag == 0x2C:
                raise GDSReadError(record.offset, f"unexpected {kind} record 0x{tag:02x}")
            else:
                extras.append(record)

        _check(record, 0, 0)
        if xy is None or not required <= seen:
            raise GDSReadError(begin.offset, f"{kind} is missing XY or another required field")
        if "array_size" in fields:
            columns, rows = fields.pop("array_size")
            if min(columns, rows) < 1:
                raise GDSReadError(begin.offset, "AREF columns and rows must be positive")
            fields.update(columns=columns, rows=rows)
        transform = fields.pop("transform", 0)
        return Element(
            kind, begin.offset, xy,
            reflection=bool(transform & 0x8000),
            absolute_magnification=bool(transform & 0x0004),
            absolute_angle=bool(transform & 0x0002),
            properties=tuple(properties), extra_records=tuple(extras), **fields,
        )


def _check_xy(kind: str, xy: tuple[tuple[int, int], ...], offset: int) -> None:
    if kind in _FIXED_POINT_COUNTS:
        valid_count = len(xy) == _FIXED_POINT_COUNTS[kind]
    else:
        valid_count = len(xy) >= _MIN_POINT_COUNTS[kind]
    if not valid_count:
        raise GDSReadError(offset, f"invalid XY point count for {kind}")
    if kind in {"BOUNDARY", "BOX"} and xy[0] != xy[-1]:
        raise GDSReadError(offset, f"{kind} XY coordinates must close")


def _top_cells(cells: dict[str, Cell]) -> tuple[str, ...]:
    references = {}
    referenced = set()
    for name, cell in cells.items():
        children = []
        for element in cell.elements:
            if element.target is None:
                continue
            if element.target not in cells:
                raise GDSReadError(element.offset, f"undefined cell {element.target!r}", cell=name)
            children.append((element.target, element.offset))
            referenced.add(element.target)
        references[name] = children

    # Iterative depth-first search keeps deeply nested layouts off Python's call stack.
    finished = set()
    for name in cells:
        if name in finished:
            continue
        active = {name}
        stack = [(name, iter(references[name]))]
        while stack:
            current, children = stack[-1]
            link = next(children, None)
            if link is None:
                finished.add(current)
                active.remove(current)
                stack.pop()
                continue
            child, offset = link
            if child in active:
                raise GDSReadError(offset, f"cell reference cycle through {child!r}", cell=current)
            if child not in finished:
                active.add(child)
                stack.append((child, iter(references[child])))
    return tuple(name for name in cells if name not in referenced)


def read_layout(source: str | PathLike[str] | BinaryIO) -> Layout:
    """Read a layout with original XY coordinates and validated cell references."""
    if isinstance(source, (str, PathLike)):
        with open(source, "rb") as stream:
            return _LayoutParser(stream).parse()
    return _LayoutParser(source).parse()
