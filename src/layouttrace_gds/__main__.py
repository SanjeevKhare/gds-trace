"""Command line inspection and validation of GDSII layout files."""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence

from . import GDSReadError, read_layout


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="layouttrace-gds")
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="print a layout summary as JSON")
    inspect.add_argument("file", help="path to the GDSII file")
    validate = commands.add_parser("validate", help="check layout records and references")
    validate.add_argument("file", help="path to the GDSII file")
    args = parser.parse_args(argv)

    try:
        layout = read_layout(args.file)
    except (GDSReadError, OSError) as error:
        print(f"layouttrace-gds: {error}", file=sys.stderr)
        return 1

    if args.command == "validate":
        print(f"Valid GDSII: {layout.name} ({len(layout.cells)} cells)")
        return 0

    summary = {
        "name": layout.name,
        "version": layout.version,
        "units": {
            "database_in_user_units": layout.units.database_in_user_units,
            "database_in_meters": layout.units.database_in_meters,
        },
        "top_cells": layout.top_cells,
        "cells": {
            name: {
                "offset": cell.offset,
                "element_count": len(cell.elements),
                "element_types": dict(Counter(element.kind for element in cell.elements)),
            }
            for name, cell in layout.cells.items()
        },
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
