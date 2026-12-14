"""CLI for source catalog inspection and read-only connectivity probes."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from oncoprecision.datasets.connectivity import (
    DATASET_IDS,
    ConnectivityProbeError,
    build_probe_report,
    load_connectivity_registry,
    probe_dataset,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oncoprecision-connectivity",
        description="Inspect dataset connectors or run metadata-only provider access probes.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("catalog", help="List registered datasets and connector requirements.")
    probe = commands.add_parser(
        "probe",
        help="Probe provider metadata/access only; never downloads or decodes medical data.",
    )
    probe.add_argument("--dataset", choices=(*DATASET_IDS, "all"), default="all")
    probe.add_argument("--timeout", type=float, default=15.0)
    probe.add_argument("--output-json", type=Path)
    return parser


def _write_report(report: dict[str, Any], output: Path | None) -> None:
    if output is None:
        return
    resolved = output.expanduser().resolve()
    repository_root = Path(__file__).resolve().parents[3]
    if resolved == repository_root or repository_root in resolved.parents:
        raise ConnectivityProbeError("REPORT_MUST_BE_OUTSIDE_GIT_CHECKOUT")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    temporary = resolved.with_name(resolved.name + ".tmp")
    temporary.write_text(payload, encoding="utf-8")
    temporary.replace(resolved)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "catalog":
            payload = load_connectivity_registry()
            print(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False))
            return 0
        if args.timeout <= 0:
            raise ConnectivityProbeError("TIMEOUT_MUST_BE_POSITIVE")
        dataset_ids = DATASET_IDS if args.dataset == "all" else (args.dataset,)
        probes = [probe_dataset(dataset_id, timeout=args.timeout) for dataset_id in dataset_ids]
        report = build_probe_report(probes)
        _write_report(report, args.output_json)
        print(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False))
        return 0 if all(item.status == "CONNECTIVITY_VERIFIED" for item in probes) else 2
    except (ConnectivityProbeError, OSError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
