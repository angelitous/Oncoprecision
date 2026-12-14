"""Command line for dataset discovery and fail-closed task eligibility."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from oncoprecision.datasets.catalog import (
    DataCatalogError,
    DEFAULT_COMPATIBILITY_REGISTRY,
    DEFAULT_SOURCE_PROFILES,
    DEFAULT_SOURCE_AUDIT_REGISTRY,
    evaluate_data_eligibility,
    load_data_catalog,
)


def _load_evidence(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DataCatalogError("EVIDENCE_JSON_UNREADABLE_OR_INVALID") from exc
    if not isinstance(value, dict):
        raise DataCatalogError("EVIDENCE_JSON_ROOT_NOT_OBJECT")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oncoprecision-data",
        description="Discover datasets and evaluate fail-closed task eligibility.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    catalog = commands.add_parser("catalog", help="List source profiles and compatible tasks.")
    catalog.add_argument(
        "--compatibility-registry",
        type=Path,
        default=DEFAULT_COMPATIBILITY_REGISTRY,
    )
    catalog.add_argument("--source-profiles", type=Path, default=DEFAULT_SOURCE_PROFILES)
    catalog.add_argument("--source-audit-registry", type=Path, default=DEFAULT_SOURCE_AUDIT_REGISTRY)

    eligibility = commands.add_parser(
        "eligibility",
        help="Evaluate one task/dataset pair plus AIME admission and source evidence.",
    )
    eligibility.add_argument("--task", required=True)
    eligibility.add_argument("--dataset", required=True)
    eligibility.add_argument("--dataset-record", type=Path)
    eligibility.add_argument("--evidence-json", type=Path)
    eligibility.add_argument(
        "--compatibility-registry",
        type=Path,
        default=DEFAULT_COMPATIBILITY_REGISTRY,
    )
    eligibility.add_argument("--source-profiles", type=Path, default=DEFAULT_SOURCE_PROFILES)
    eligibility.add_argument("--source-audit-registry", type=Path, default=DEFAULT_SOURCE_AUDIT_REGISTRY)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "catalog":
            payload = load_data_catalog(
                compatibility_registry_path=args.compatibility_registry,
                source_profiles_path=args.source_profiles,
                source_audit_registry_path=args.source_audit_registry,
            )
            exit_code = 0
        else:
            payload = evaluate_data_eligibility(
                task_id=args.task,
                dataset_id=args.dataset,
                evidence=_load_evidence(args.evidence_json),
                dataset_record_path=args.dataset_record,
                compatibility_registry_path=args.compatibility_registry,
                source_profiles_path=args.source_profiles,
                source_audit_registry_path=args.source_audit_registry,
            )
            exit_code = (
                0
                if payload["decision"] in {"READY_FOR_TASK_ADAPTER", "EXPLORATORY_ONLY"}
                else 2
            )
    except DataCatalogError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2

    print(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
