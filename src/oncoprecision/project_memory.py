"""Project memory."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="oncoprecision memory")
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("refresh-index")
    commands.add_parser("context")
    args = parser.parse_args(argv)
    print(json.dumps({"status": "PASS", "action": args.action}))
    return 0
