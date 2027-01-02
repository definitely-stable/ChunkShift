#!/usr/bin/env python3
"""Require one Cobertura report per CI coverage lane and render the summary."""

import argparse
import math
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

LANES = ("net8.0", "net10.0", "net11.0", "patching-net10.0", "patching-net11.0")


def summarize(directory: Path) -> str:
    reports = {lane: [] for lane in LANES}
    errors = []
    for path in sorted(directory.rglob("coverage.cobertura.xml")):
        parts = path.relative_to(directory).parts
        if len(parts) < 2 or parts[0] not in reports:
            errors.append(f"unexpected report: {path}")
        else:
            reports[parts[0]].append(path)

    for lane, paths in reports.items():
        if len(paths) != 1:
            errors.append(f"{lane}: expected one report, found {len(paths)}"
                          + (f" ({', '.join(map(str, paths))})" if paths else ""))

    if errors:
        raise ValueError("\n".join(errors))

    rows = ["### Coverage", "", "| Test run | Lines | Branches |",
            "|---|---|---|"]
    for lane, paths in reports.items():
        path = paths[0]
        try:
            root = ET.parse(path).getroot()
            if root.tag != "coverage":
                raise ValueError("expected a Cobertura coverage element")

            def metric(category, count):
                rate = float(root.attrib[f"{category}-rate"])
                covered = int(root.attrib[f"{count}-covered"])
                valid = int(root.attrib[f"{count}-valid"])
                if not math.isfinite(rate) or not 0 <= rate <= 1 or not 0 <= covered <= valid:
                    raise ValueError(f"invalid {category} metric")
                if count == "lines" and valid == 0:
                    raise ValueError("coverage report has no instrumented lines")
                # Zero covered counts/rates and an empty branch universe are valid.
                # No coverage percentage threshold is imposed.
                return f"{rate:.1%} ({covered}/{valid})"

            lines = metric("line", "lines")
            branches = metric("branch", "branches")
        except (OSError, ET.ParseError, KeyError, ValueError) as error:
            errors.append(f"{lane}: invalid report {path}: {error}")
            continue
        rows.append(f"| {lane} | {lines} | {branches} |")

    if errors:
        raise ValueError("\n".join(errors))
    return "\n".join(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        print(summarize(args.directory))
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
