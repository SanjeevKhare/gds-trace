# LayoutTrace GDS

LayoutTrace GDS reads GDSII files in Python. It preserves integer coordinates in the source database units and records the byte offset of each element, so a reader can identify the source of a geometry feature.

## Install and inspect

Use Python 3.10 or newer. From a checkout, install with `python -m pip install .`. The reader has no runtime dependencies outside the Python standard library.

Given a synthetic fixture at `synthetic.gds`, inspect its hierarchy and element counts as JSON or check its records and cell references.

```sh
layouttrace-gds inspect synthetic.gds
layouttrace-gds validate synthetic.gds
```

Both commands are also available through `python -m layouttrace_gds`. Validation reports parse and reference errors with a nonzero exit status. A successful result covers the reader's supported checks. Fabrication rules and geometry validity require their own checks.

## Python API

`read_layout` accepts a path or an open binary stream. It exposes named cells, top-level cell names, element records, and both GDSII unit values. Element `xy` values are source coordinates in integer database units. Multiply by `layout.units.database_in_meters` to convert an individual coordinate to metres.

The reader decodes `BOUNDARY`, `PATH`, `SREF`, `AREF`, `TEXT`, `BOX`, and `NODE`. It retains path parameters, reference transforms, array dimensions, and element properties. Unmodeled metadata is available as raw `extra_records` on the layout, cell, or element. References remain hierarchical, and XY values remain in their source cell's coordinates. Repeated `XY` records are rejected with a byte offset.

```python
from layouttrace_gds import read_layout

layout = read_layout("synthetic.gds")
for name in layout.top_cells:
    cell = layout.cells[name]
    for element in cell.elements:
        print(cell.name, element.kind, element.offset, element.xy)
```

For a lower-level record audit, `iter_records(stream)` yields each binary record with its offset, length, numeric record and data types, and raw payload.

```python
from layouttrace_gds import iter_records

with open("synthetic.gds", "rb") as stream:
    for record in iter_records(stream):
        print(record.offset, record.length, record.record_type)
```

## Development

Run the synthetic tests with `python -m unittest discover -s tests` after installing the package. Keep layout inputs and generated output outside tracked paths. The Git and source-distribution allowlists include the Python package, synthetic test source, and packaging files. Build distribution artifacts from a reviewed Git checkout.

This development milestone exposes the parsed hierarchy and source locations. The next milestones add hierarchical vector extraction with instance provenance, followed by direct Julia access and a versioned array export.
