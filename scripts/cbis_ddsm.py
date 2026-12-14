#!/usr/bin/env python3
"""Run the CBIS-DDSM metadata-only participant and source-split audit."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import stat
import sys

from oncoprecision.datasets.cbis_ddsm import (
    CBISDDSMAuditError,
    audit_cbis_ddsm_metadata,
)


def _read_identity_key(path: Path, *, repository_root: Path, data_root: Path) -> bytes:
    original = path.expanduser().absolute()
    if original.is_symlink() or any(parent.is_symlink() for parent in original.parents):
        raise CBISDDSMAuditError("IDENTITY_KEY_PATH_SYMLINK_REJECTED")
    try:
        resolved = original.resolve(strict=True)
    except OSError as exc:
        raise CBISDDSMAuditError("IDENTITY_KEY_FILE_MISSING") from exc
    try:
        resolved.relative_to(repository_root)
    except ValueError:
        pass
    else:
        raise CBISDDSMAuditError("IDENTITY_KEY_MUST_REMAIN_OUTSIDE_GIT")
    try:
        resolved.relative_to(data_root)
    except ValueError:
        pass
    else:
        raise CBISDDSMAuditError("IDENTITY_KEY_MUST_REMAIN_OUTSIDE_DATA_ROOT")
    if not resolved.is_file():
        raise CBISDDSMAuditError("IDENTITY_KEY_PATH_NOT_FILE")
    if os.name == "posix" and stat.S_IMODE(resolved.stat().st_mode) & 0o077:
        raise CBISDDSMAuditError("IDENTITY_KEY_FILE_PERMISSIONS_TOO_OPEN")
    secret = resolved.read_bytes()
    if len(secret) < 32:
        raise CBISDDSMAuditError("IDENTITY_KEY_MISSING_OR_TOO_SHORT")
    return secret


def main(argv: list[str] | None = None) -> int:
    repository_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description=(
            "Audit the four CBIS-DDSM TCIA case-description tables. This command "
            "does not open DICOM, ROI mask or cropped image bytes; it reconstructs "
            "participant HMACs and checks the source mass/calc train/test split."
        )
    )
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--dataset-record", type=Path, required=True)
    parser.add_argument("--mass-train-csv", type=Path, required=True)
    parser.add_argument("--mass-test-csv", type=Path, required=True)
    parser.add_argument("--calc-train-csv", type=Path, required=True)
    parser.add_argument("--calc-test-csv", type=Path, required=True)
    parser.add_argument(
        "--identity-key-file",
        type=Path,
        required=True,
        help="Local secret file with at least 32 random bytes; never commit it to Git.",
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, default=repository_root)
    args = parser.parse_args(argv)

    try:
        data_root = args.data_root.expanduser().resolve(strict=True)
        repo_root = args.repo_root.expanduser().resolve(strict=True)
        identity_key = _read_identity_key(
            args.identity_key_file,
            repository_root=repo_root,
            data_root=data_root,
        )
        report = audit_cbis_ddsm_metadata(
            data_root=data_root,
            dataset_record_path=args.dataset_record,
            description_csvs={
                "mass_train": args.mass_train_csv,
                "mass_test": args.mass_test_csv,
                "calc_train": args.calc_train_csv,
                "calc_test": args.calc_test_csv,
            },
            output_dir=args.output_dir,
            identity_key=identity_key,
        )
    except (CBISDDSMAuditError, OSError, ValueError, TypeError) as exc:
        print(json.dumps({
            "status": "BLOCKED",
            "reason_code": (
                str(exc) if isinstance(exc, CBISDDSMAuditError)
                else type(exc).__name__
            ),
            "message": "CBIS-DDSM metadata audit did not pass its source and participant checks.",
        }, indent=2), file=sys.stderr)
        return 2

    print(json.dumps({
        "status": report["status"],
        "dataset_id": report["dataset_id"],
        "adapter_status": report["adapter_status"],
        "training_eligible": report["training_eligible"],
        "source_train_test_patient_disjoint": report["source_train_test_patient_disjoint"],
        "source_train_test_participant_overlap_count": (
            report["source_train_test_participant_overlap_count"]
        ),
        "training_description_row_count": report["training_description_row_count"],
        "training_unique_source_image_path_count": (
            report["training_unique_source_image_path_count"]
        ),
        "audit_sha256": report["audit_sha256"],
        "blocker_count": len(report["blockers"]),
        "report": str(
            Path(args.output_dir).expanduser().absolute()
            / "cbis_ddsm_metadata_audit.json"
        ),
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
