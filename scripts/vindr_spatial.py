#!/usr/bin/env python3
"""Prepare coordinate evidence and build a governed canonical VinDr cohort."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from oncoprecision.datasets.vindr_spatial import (
    VinDrSpatialAdmissionError,
    build_canonical_manifest,
    prepare_coordinate_review,
)


def _identity_key(env_name: str) -> bytes:
    value = os.environ.get(env_name)
    if value is None or len(value.encode("utf-8")) < 32:
        raise VinDrSpatialAdmissionError("IDENTITY_KEY_MISSING_OR_TOO_SHORT")
    return value.encode("utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Prepare original-resolution annotation review or build a canonical "
            "training-split cohort. Patient grouping must use opaque source-custodian "
            "tokens; this command never attempts re-identification."
        )
    )
    commands = parser.add_subparsers(dest="command", required=True)
    review = commands.add_parser("prepare-coordinate-review")
    review.add_argument("--data-root", type=Path, required=True)
    review.add_argument("--audit-manifest", type=Path, required=True)
    review.add_argument("--output-dir", type=Path, required=True)
    review.add_argument("--max-samples", type=int, default=60)
    review.add_argument("--identity-key-env", default="ONCOPRECISION_VINDR_IDENTITY_KEY")

    build = commands.add_parser("build-manifest")
    for argument in (
        "data-root", "audit-manifest", "dataset-record", "dua-attestation",
        "patient-group-tokens", "patient-linkage-attestation", "coordinate-review-csv",
        "coordinate-semantics-attestation", "negative-policy-attestation", "output-root",
    ):
        build.add_argument("--" + argument, type=Path, required=True)
    build.add_argument("--materialize-mode", choices=("hardlink", "copy"), default="hardlink")
    build.add_argument("--identity-key-env", default="ONCOPRECISION_VINDR_IDENTITY_KEY")

    args = parser.parse_args(argv)
    try:
        key = _identity_key(args.identity_key_env)
        if args.command == "prepare-coordinate-review":
            result = prepare_coordinate_review(
                data_root=args.data_root,
                audit_manifest_path=args.audit_manifest,
                output_dir=args.output_dir,
                identity_key=key,
                max_samples=args.max_samples,
            )
        else:
            result = build_canonical_manifest(
                data_root=args.data_root,
                audit_manifest_path=args.audit_manifest,
                dataset_record_path=args.dataset_record,
                dua_attestation_path=args.dua_attestation,
                patient_group_tokens_path=args.patient_group_tokens,
                patient_linkage_attestation_path=args.patient_linkage_attestation,
                coordinate_review_csv_path=args.coordinate_review_csv,
                coordinate_semantics_attestation_path=args.coordinate_semantics_attestation,
                negative_policy_attestation_path=args.negative_policy_attestation,
                output_root=args.output_root,
                identity_key=key,
                materialize_mode=args.materialize_mode,
            )
        print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True))
        return 0
    except (VinDrSpatialAdmissionError, OSError, ValueError, TypeError) as exc:
        print(json.dumps({
            "status": "BLOCKED",
            "reason_code": str(exc) if isinstance(exc, VinDrSpatialAdmissionError) else type(exc).__name__,
            "message": (
                "Cohort admission did not complete. Restricted identifiers, local paths, "
                "patient tokens and annotation contents are not emitted."
            ),
        }, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
