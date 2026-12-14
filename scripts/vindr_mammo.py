#!/usr/bin/env python3
"""Audit credentialed VinDr-Mammo annotations; this command does not train a detector."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from oncoprecision.datasets.vindr_mammo import (
    VinDrMammoAuditError,
    audit_vindr_mammo,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Audit training-split VinDr-Mammo spatial annotations and DICOM headers. "
            "Requires accepted AIME governance, credentialed PhysioNet DUA evidence and "
            "ONCOPRECISION_VINDR_IDENTITY_KEY. This is not a detector trainer."
        )
    )
    commands = parser.add_subparsers(dest="command", required=True)
    audit = commands.add_parser(
        "audit",
        help="Reconcile reader boxes, train-split DICOM headers and annotation semantics.",
    )
    audit.add_argument("--data-root", type=Path, required=True)
    audit.add_argument(
        "--dataset-record",
        type=Path,
        help="Accepted AIME DatasetRecord; defaults to DATA_ROOT/dataset_record.local.json.",
    )
    audit.add_argument(
        "--dua-attestation",
        type=Path,
        help="Local evidence record for completed PhysioNet credential and DUA steps.",
    )
    audit.add_argument("--output-dir", type=Path, required=True)
    audit.add_argument("--identity-key-env", default="ONCOPRECISION_VINDR_IDENTITY_KEY")

    args = parser.parse_args(argv)
    record_path = args.dataset_record or args.data_root / "dataset_record.local.json"
    dua_path = args.dua_attestation or args.data_root / "dua_attestation.local.json"
    secret = os.environ.get(args.identity_key_env)
    if secret is None or len(secret.encode("utf-8")) < 32:
        print(json.dumps({
            "status": "BLOCKED",
            "reason_code": "IDENTITY_KEY_MISSING_OR_TOO_SHORT",
            "message": "Set the local identity key in the environment; it is not accepted as a CLI argument.",
        }, indent=2), file=sys.stderr)
        return 2
    try:
        result = audit_vindr_mammo(
            data_root=args.data_root,
            dataset_record_path=record_path,
            dua_attestation_path=dua_path,
            output_dir=args.output_dir,
            identity_key=secret.encode("utf-8"),
        )
    except (VinDrMammoAuditError, OSError, ValueError, TypeError) as exc:
        print(json.dumps({
            "status": "BLOCKED",
            "reason_code": str(exc) if isinstance(exc, VinDrMammoAuditError)
            else type(exc).__name__,
            "message": (
                "VinDr-Mammo spatial audit did not complete. Identifiers, local paths "
                "and annotation contents are not logged."
            ),
        }, indent=2), file=sys.stderr)
        return 2

    print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True))
    return 0 if result.get("status") == "SPATIAL_ANNOTATION_AUDIT_COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
