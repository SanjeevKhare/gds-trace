"""GDSII fixtures synthesized directly from records, with no layout dependencies."""

import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from layouttrace_gds import GDSReadError, iter_records, read_layout


def record(kind, data_type=0, payload=b""):
    return struct.pack(">HBB", len(payload) + 4, kind, data_type) + payload


def int16(kind, *values):
    return record(kind, 2, struct.pack(f">{len(values)}h", *values))


def int32(kind, *values):
    return record(kind, 3, struct.pack(f">{len(values)}i", *values))


def ascii_record(kind, value):
    payload = value.encode("ascii")
    return record(kind, 6, payload + b"\0" * (len(payload) % 2))


TIMESTAMPS = (2026, 1, 2, 3, 4, 5) * 2
HEADER = int16(0x00, 600)
LIB_PREFIX = (
    HEADER
    + int16(0x01, *TIMESTAMPS)
    + ascii_record(0x02, "SYNTHETIC")
    # Calma reals with exact values 1/4 user unit and 2**-32 meters per DBU.
    + record(0x03, 5, bytes.fromhex("4040000000000000 3910000000000000"))
)
END_LIBRARY = record(0x04)
END_ELEMENT = record(0x11)
RECTANGLE = (
    record(0x08)
    + int16(0x0D, 7)
    + int16(0x0E, 3)
    + int32(0x10, -5, -2, 8, -2, 8, 6, -5, 6, -5, -2)
    + int16(0x2B, 12)
    + ascii_record(0x2C, "odd")
    + int16(0x2B, 12)
    + ascii_record(0x2C, "even")
    + END_ELEMENT
)
PATH = (
    record(0x09)
    + int16(0x0D, 9)
    + int16(0x0E, 2)
    + int16(0x21, 4)
    + int32(0x0F, -12)
    + int32(0x30, 1)
    + int32(0x31, 7)
    + int32(0x10, 0, 0, 6, 10, 20, 10)
    + END_ELEMENT
)
ARRAY = (
    record(0x0B)
    + ascii_record(0x12, "tile")
    + record(0x1A, 1, bytes.fromhex("8006"))
    + record(0x1B, 5, bytes.fromhex("4120000000000000"))  # Magnification 2.
    + record(0x1C, 5, bytes.fromhex("c25a000000000000"))  # Angle −90°.
    + int16(0x13, 3, 2)
    + int32(0x10, 100, 200, 100, 170, 80, 200)
    + END_ELEMENT
)
LABEL = (
    record(0x0C)
    + int16(0x0D, 14)
    + int16(0x16, 2)
    + int32(0x10, 13, -14)
    + ascii_record(0x19, "mark")
    + END_ELEMENT
)
BOX = (
    record(0x2D)
    + int16(0x0D, 14)
    + int16(0x2E, 5)
    + int32(0x10, 0, 0, 7, 0, 7, 3, 0, 3, 0, 0)
    + END_ELEMENT
)


def cell(name, *elements):
    return (
        int16(0x05, *TIMESTAMPS)
        + ascii_record(0x06, name)
        + b"".join(elements)
        + record(0x07)
    )


def reference(target):
    return (
        record(0x0A)
        + ascii_record(0x12, target)
        + int32(0x10, 17, -5)
        + END_ELEMENT
    )


def library(*cells):
    return LIB_PREFIX + b"".join(cells) + END_LIBRARY


SAMPLE = library(cell("top", ARRAY, reference("tile")), cell("tile", RECTANGLE, PATH, LABEL, BOX))


class RecordTests(unittest.TestCase):
    def test_record_headers_and_offsets(self):
        records = list(iter_records(io.BytesIO(SAMPLE)))
        header = records[0]
        self.assertEqual(
            (header.offset, header.length, header.record_type, header.data_type, header.payload),
            (0, 6, 0x00, 2, b"\x02\x58"),
        )
        units = records[3]
        self.assertEqual(units.record_type, 0x03)
        self.assertEqual(units.payload, bytes.fromhex("4040000000000000 3910000000000000"))
        self.assertEqual(records[-1].record_type, 0x04)
        self.assertEqual(records[-1].offset, len(SAMPLE) - 4)

    def test_rejects_malformed_framing_at_record_offset(self):
        tails = (
            b"\x00\x04\x03",                # Truncated record header.
            b"\x00\x02\x03\x00",           # Size smaller than its header.
            b"\x00\x05\x03\x06\x00",      # Odd record length.
            b"\x00\x08\x03\x05\x00\x00",  # Truncated record payload.
        )
        for tail in tails:
            with self.subTest(tail=tail), self.assertRaises(GDSReadError) as exc:
                list(iter_records(io.BytesIO(HEADER + tail)))
            self.assertEqual(exc.exception.offset, len(HEADER))

    def test_reads_complete_records_from_a_stream_with_short_reads(self):
        class ShortReadStream(io.BytesIO):
            def read(self, size=-1):
                return super().read(min(size, 3) if size >= 0 else 3)

        ordinary = list(iter_records(io.BytesIO(SAMPLE)))
        self.assertEqual(list(iter_records(ShortReadStream(SAMPLE))), ordinary)


class LayoutTests(unittest.TestCase):
    def test_reads_library_header_units_top_cell_and_references(self):
        with io.BytesIO(SAMPLE) as stream:
            layout = read_layout(stream)
            self.assertFalse(stream.closed)
        self.assertEqual(layout.name, "SYNTHETIC")
        self.assertEqual(layout.version, 600)
        self.assertEqual(layout.units.database_in_user_units, 0.25)
        self.assertEqual(layout.units.database_in_meters, 2.0 ** -32)
        self.assertEqual(set(layout.cells), {"top", "tile"})
        self.assertEqual(layout.top_cells, ("top",))
        array, single = layout.cells["top"].elements
        self.assertEqual((array.kind, array.target, array.columns, array.rows), ("AREF", "tile", 3, 2))
        self.assertEqual(array.xy, ((100, 200), (100, 170), (80, 200)))
        self.assertTrue(array.reflection)
        self.assertTrue(array.absolute_magnification)
        self.assertTrue(array.absolute_angle)
        self.assertEqual((array.magnification, array.angle), (2.0, -90.0))
        self.assertEqual((single.kind, single.target, single.xy), ("SREF", "tile", ((17, -5),)))

    def test_retains_exact_integer_vertices_paths_and_properties(self):
        layout = read_layout(io.BytesIO(SAMPLE))
        rectangle, path, label, box = layout.cells["tile"].elements
        self.assertEqual((rectangle.kind, rectangle.layer, rectangle.datatype), ("BOUNDARY", 7, 3))
        self.assertEqual(rectangle.xy, ((-5, -2), (8, -2), (8, 6), (-5, 6), (-5, -2)))
        self.assertEqual(rectangle.properties, ((12, "odd"), (12, "even")))
        self.assertEqual(rectangle.offset, SAMPLE.index(RECTANGLE))
        self.assertEqual((path.kind, path.width, path.path_type), ("PATH", -12, 4))
        self.assertEqual((path.begin_extension, path.end_extension), (1, 7))
        self.assertEqual(path.xy, ((0, 0), (6, 10), (20, 10)))
        self.assertEqual((label.kind, label.text, label.xy), ("TEXT", "mark", ((13, -14),)))
        self.assertEqual((box.kind, box.layer, box.datatype), ("BOX", 14, 5))

    def test_finds_multiple_independent_top_cells(self):
        layout = read_layout(io.BytesIO(library(cell("first"), cell("second"))))
        self.assertEqual(set(layout.top_cells), {"first", "second"})

    def test_retains_node_and_unmodeled_flags(self):
        flags = record(0x26, 1, b"\x80\x00")
        node = (
            record(0x15)
            + flags
            + int16(0x0D, 20)
            + int16(0x2A, 6)
            + int32(0x10, 3, 5, 8, 13)
            + END_ELEMENT
        )
        fixture = library(cell("tile", node))
        layout = read_layout(io.BytesIO(fixture))
        (element,) = layout.cells["tile"].elements
        self.assertEqual((element.kind, element.layer, element.datatype), ("NODE", 20, 6))
        self.assertEqual(element.xy, ((3, 5), (8, 13)))
        (flag,) = element.extra_records
        self.assertEqual((flag.record_type, flag.data_type, flag.payload), (0x26, 1, b"\x80\x00"))
        self.assertEqual(flag.offset, fixture.index(flags))

    def test_reports_cell_and_byte_offset_for_malformed_xy(self):
        bad_xy = int32(0x10, 123)
        boundary = record(0x08) + int16(0x0D, 7) + int16(0x0E, 3) + bad_xy + END_ELEMENT
        fixture = library(cell("tile", boundary))
        with self.assertRaises(GDSReadError) as exc:
            read_layout(io.BytesIO(fixture))
        self.assertEqual(exc.exception.cell, "tile")
        self.assertEqual(exc.exception.offset, fixture.index(bad_xy))
        self.assertIn("XY", str(exc.exception))

    def test_accepts_deep_acyclic_cell_hierarchy(self):
        depth = 1100
        chain = [cell(f"cell_{i}", reference(f"cell_{i + 1}")) for i in range(depth)]
        chain.append(cell(f"cell_{depth}"))
        layout = read_layout(io.BytesIO(library(*chain)))
        self.assertEqual(layout.top_cells, ("cell_0",))
        self.assertEqual(len(layout.cells), depth + 1)

    def test_reports_duplicate_unresolved_and_cyclic_references(self):
        invalid = (
            library(cell("same"), cell("same")),
            library(cell("first", reference("unknown"))),
            library(cell("first", reference("second")), cell("second", reference("first"))),
        )
        for fixture in invalid:
            with self.subTest(fixture=fixture), self.assertRaises(GDSReadError):
                read_layout(io.BytesIO(fixture))

    def test_rejects_bad_record_order_and_missing_end_library(self):
        invalid = (
            LIB_PREFIX + RECTANGLE + END_LIBRARY,
            LIB_PREFIX + cell("tile", RECTANGLE),
        )
        for fixture in invalid:
            with self.subTest(fixture=fixture), self.assertRaises(GDSReadError):
                read_layout(io.BytesIO(fixture))

    def test_accepts_zero_padding_and_rejects_nonzero_trailing_bytes(self):
        padding = b"\0" * 12
        self.assertEqual(read_layout(io.BytesIO(SAMPLE + padding)).top_cells, ("top",))
        with self.assertRaises(GDSReadError) as exc:
            read_layout(io.BytesIO(SAMPLE + padding + b"\x01"))
        self.assertEqual(exc.exception.offset, len(SAMPLE + padding))


class CommandTests(unittest.TestCase):
    def invoke(self, command, content):
        with tempfile.TemporaryDirectory() as workspace:
            path = Path(workspace, "synthetic.gds")
            path.write_bytes(content)
            return subprocess.run(
                [sys.executable, "-m", "layouttrace_gds", command, str(path)],
                capture_output=True,
                text=True,
                check=False,
            )

    def test_inspect_reports_layout_and_cell_contents(self):
        result = self.invoke("inspect", SAMPLE)
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["name"], "SYNTHETIC")
        self.assertEqual(summary["version"], 600)
        self.assertEqual(summary["top_cells"], ["top"])
        self.assertEqual(summary["units"]["database_in_meters"], 2.0 ** -32)
        self.assertEqual(summary["cells"]["top"]["element_types"], {"AREF": 1, "SREF": 1})

    def test_validate_diagnoses_an_unresolved_reference(self):
        valid = self.invoke("validate", SAMPLE)
        self.assertEqual(valid.returncode, 0, valid.stderr)
        invalid = self.invoke("validate", library(cell("top", reference("missing_tile"))))
        self.assertEqual(invalid.returncode, 1, invalid.stderr)
        self.assertIn("missing_tile", invalid.stderr)


if __name__ == "__main__":
    unittest.main()
