"""Run with python3.14 -B -m physical_oracle from tools/repository-pack-lab."""

import argparse
import json
from pathlib import Path
import sys

from . import Plan, verify


def main():
    parser = argparse.ArgumentParser(description="Check completed repo-physical fixtures read-only.")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("verify")
    check.add_argument("report", type=Path)
    check.add_argument("fixture", type=Path)
    check.add_argument("--report-sha256")
    plan = commands.add_parser("plan")
    plan.add_argument("distinct", type=int)
    plan.add_argument("capacity", type=int)
    args = parser.parse_args()
    try:
        if args.command == "plan":
            result = Plan(args.distinct, args.capacity).bounds()
        else:
            result = verify(args.report, args.fixture, args.report_sha256)
            if sys.platform.startswith("linux"):
                import resource
                result["peakKiB"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    except (OSError, ValueError, KeyError, TypeError, IndexError, RecursionError) as error:
        parser.exit(1, f"physical_oracle: {error}\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
