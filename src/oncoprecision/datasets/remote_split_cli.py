"""Create a deterministic patient-only split for an audited remote Mammo-MX FCM cohort.

The command reads only the completed remote audit's pseudonymous manifest/report/receipt.
It never opens DICOM files or reads density/BI-RADS values, and it never accesses TEST
pixels. Its output is an immutable split contract consumed by remote BCQE preregistration.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import re
from typing import Any, Mapping, Sequence

from oncoprecision.experiments.bundle import build_split_audit


DATASET_ID = "mammo-mx-17740027"
DATASET_VERSION = "1.0.0"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_PATIENT_ID = re.compile(r"^p_[0-9a-f]{32}$")
_SPLIT_FIELDS = {
    "schema_version",
    "split_id",
    "dataset_manifest_sha256",
    "data_scope",
    "split_unit",
    "split_strategy",
    "sealed_test_policy",
    "groups",
}


class RemoteSplitError(ValueError):
    """Safe, reason-coded remote patient-split generation error."""


def _canonical_sha256(value: Mapping[str, Any]) -> str:
    try:
        payload = json.dumps(
            dict(value),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise RemoteSplitError("REMOTE_SPLIT_CANONICAL_JSON_INVALID") from exc
    return hashlib.sha256(payload).hexdigest()


def _read_json(path: Path, code: str) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise RemoteSplitError("REMOTE_SPLIT_DUPLICATE_JSON_KEY")
            result[key] = value
        return result

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                RemoteSplitError("REMOTE_SPLIT_NONFINITE_JSON_VALUE")
            ),
        )
    except RemoteSplitError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RemoteSplitError(code) from exc
    if not isinstance(value, dict):
        raise RemoteSplitError(code)
    return value


def _external_file(value: str | Path, repository: Path, code: str) -> Path:
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate
    if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
        raise RemoteSplitError(code + "_SYMLINK_REJECTED")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(repository)
    except ValueError as exc:
        raise RemoteSplitError(code + "_MUST_BE_OUTSIDE_REPOSITORY") from exc
    except OSError as exc:
        raise RemoteSplitError(code + "_NOT_FOUND") from exc
    if not resolved.is_file():
        raise RemoteSplitError(code + "_NOT_A_FILE")
    return resolved


def _validate_remote_audit(
    manifest: Mapping[str, Any],
    report: Mapping[str, Any],
    receipt: Mapping[str, Any],
) -> tuple[str, list[str]]:
    declared = manifest.get("manifest_sha256")
    calculated = _canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    if (
        not isinstance(declared, str)
        or not _SHA256.fullmatch(declared)
        or declared != calculated
        or manifest.get("dataset_id") != DATASET_ID
        or manifest.get("source_version") != DATASET_VERSION
        or manifest.get("admission_status") != "ACCEPTED"
        or manifest.get("full_cohort_archive_coverage") is not True
        or not isinstance(manifest.get("entries"), list)
        or not manifest["entries"]
    ):
        raise RemoteSplitError("REMOTE_SPLIT_DATASET_MANIFEST_NOT_ELIGIBLE")

    if (
        report.get("dataset_id") != DATASET_ID
        or report.get("source_version") != DATASET_VERSION
        or report.get("status") not in {"AUDITED", "CLASS_COVERAGE_INCOMPLETE"}
        or report.get("full_cohort_archive_coverage") is not True
        or report.get("remote_fcm_eligible") is not True
        or report.get("manifest_sha256") != declared
        or report.get("admission_status") != "ACCEPTED"
    ):
        raise RemoteSplitError("REMOTE_SPLIT_AUDIT_REPORT_NOT_FCM_ELIGIBLE")

    if (
        receipt.get("status") != "COMPLETED"
        or not isinstance(receipt.get("run_id"), str)
        or not receipt.get("run_id")
        or receipt.get("manifest_sha256") != declared
        or receipt.get("remote_fcm_eligible") is not True
        or receipt.get("full_cohort_archive_coverage") is not True
        or receipt.get("source_mode") != "REMOTE_HTTP_RANGE_MEMBER"
        or receipt.get("whole_archive_md5_verified") is not False
        or receipt.get("audit_report_sha256") != _canonical_sha256(report)
        or receipt.get("audit_implementation_manifest_sha256")
        != manifest.get("audit_implementation_manifest_sha256")
        or receipt.get("audit_execution_config_sha256")
        != manifest.get("audit_execution_config_sha256")
        or receipt.get("metadata_csv_sha256") != manifest.get("metadata_sha256")
        or receipt.get("acquisition_manifest_sha256")
        != manifest.get("acquisition_manifest_sha256")
    ):
        raise RemoteSplitError("REMOTE_SPLIT_AUDIT_RECEIPT_NOT_ELIGIBLE")

    if (
        report.get("decoded_image_count") != len(manifest["entries"])
        or report.get("matched_image_count") != len(manifest["entries"])
        or receipt.get("completed_image_count") != len(manifest["entries"])
    ):
        raise RemoteSplitError("REMOTE_SPLIT_AUDIT_IMAGE_COVERAGE_MISMATCH")

    patients: set[str] = set()
    image_hashes: set[str] = set()
    for item in manifest["entries"]:
        if not isinstance(item, dict):
            raise RemoteSplitError("REMOTE_SPLIT_DATASET_ENTRY_INVALID")
        patient = item.get("patient_internal_id")
        image_sha = item.get("image_sha256")
        pixel_sha = item.get("pixel_sha256")
        if (
            not isinstance(patient, str)
            or not _PATIENT_ID.fullmatch(patient)
            or not isinstance(image_sha, str)
            or not _SHA256.fullmatch(image_sha)
            or not isinstance(pixel_sha, str)
            or not _SHA256.fullmatch(pixel_sha)
            or item.get("patient_identity_source") != "IMAGE_ID_PATIENT_TOKEN_HMAC"
            or image_sha in image_hashes
        ):
            raise RemoteSplitError("REMOTE_SPLIT_DATASET_ENTRY_IDENTITY_INVALID")
        patients.add(patient)
        image_hashes.add(image_sha)

    ordered_patients = sorted(patients)
    if report.get("patient_count") != len(ordered_patients):
        raise RemoteSplitError("REMOTE_SPLIT_AUDIT_PATIENT_COUNT_MISMATCH")
    if not ordered_patients:
        raise RemoteSplitError("REMOTE_SPLIT_PATIENTS_EMPTY")
    return declared, ordered_patients


def build_remote_patient_split(
    *,
    manifest: Mapping[str, Any],
    report: Mapping[str, Any],
    receipt: Mapping[str, Any],
    split_id: str,
    seed: int,
    minimum_patients: int = 20,
) -> dict[str, Any]:
    """Build frozen 70/15/15 patient groups without reading labels or pixels."""
    if (
        not isinstance(split_id, str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}", split_id)
    ):
        raise RemoteSplitError("REMOTE_SPLIT_ID_INVALID")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise RemoteSplitError("REMOTE_SPLIT_SEED_INVALID")
    if (
        isinstance(minimum_patients, bool)
        or not isinstance(minimum_patients, int)
        or minimum_patients < 3
    ):
        raise RemoteSplitError("REMOTE_SPLIT_MINIMUM_PATIENTS_INVALID")

    manifest_sha256, patients = _validate_remote_audit(manifest, report, receipt)
    if len(patients) < minimum_patients:
        raise RemoteSplitError("REMOTE_SPLIT_INSUFFICIENT_PATIENTS")

    shuffled = list(patients)
    random.Random(seed).shuffle(shuffled)
    patient_count = len(shuffled)
    train_count = int(round(patient_count * 0.70))
    validation_count = int(round(patient_count * 0.15))
    test_count = patient_count - train_count - validation_count
    if min(train_count, validation_count, test_count) < 1:
        raise RemoteSplitError("REMOTE_SPLIT_EMPTY_PARTITION")

    assignments = (
        [("TRAIN", patient) for patient in shuffled[:train_count]]
        + [
            ("VALIDATION", patient)
            for patient in shuffled[train_count:train_count + validation_count]
        ]
        + [("TEST", patient) for patient in shuffled[train_count + validation_count:]]
    )
    groups = [
        {
            "group_sha256": hashlib.sha256(patient.encode("utf-8")).hexdigest(),
            "partition": partition,
        }
        for partition, patient in assignments
    ]
    groups.sort(key=lambda item: item["group_sha256"])

    split = {
        "schema_version": "1.0",
        "split_id": split_id,
        "dataset_manifest_sha256": manifest_sha256,
        "data_scope": "RESEARCH_COHORT",
        "split_unit": "PATIENT",
        "split_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
        "sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE",
        "groups": groups,
    }
    if set(split) != _SPLIT_FIELDS:
        raise RemoteSplitError("REMOTE_SPLIT_OUTPUT_CONTRACT_INVALID")
    return split


def _write_new_file(path: Path, value: Mapping[str, Any]) -> str:
    if path.exists() or path.is_symlink():
        raise RemoteSplitError("REMOTE_SPLIT_OUTPUT_ALREADY_EXISTS")
    if not path.parent.is_dir() or path.parent.is_symlink():
        raise RemoteSplitError("REMOTE_SPLIT_OUTPUT_PARENT_INVALID")
    raw = (
        json.dumps(
            dict(value),
            sort_keys=True,
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        ) + "\n"
    ).encode("utf-8")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise RemoteSplitError("REMOTE_SPLIT_OUTPUT_ALREADY_EXISTS") from exc
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return hashlib.sha256(raw).hexdigest()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Create a deterministic 70/15/15 patient-only split from a completed, "
            "remote-FCM-eligible Mammo-MX AIME audit. No DICOM pixels are opened."
        )
    )
    parser.add_argument("--dataset-manifest", type=Path, required=True)
    parser.add_argument("--audit-report", type=Path, required=True)
    parser.add_argument("--audit-receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--audit-output", type=Path)
    parser.add_argument("--split-id", required=True)
    parser.add_argument("--seed", type=int, default=20261214)
    parser.add_argument("--minimum-patients", type=int, default=20)
    parser.add_argument("--repository-root", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)

    try:
        repository = args.repository_root.expanduser().resolve(strict=True)
        if not (repository / "pyproject.toml").is_file():
            raise RemoteSplitError("REMOTE_SPLIT_REPOSITORY_ROOT_INVALID")
        manifest_path = _external_file(
            args.dataset_manifest, repository, "REMOTE_SPLIT_DATASET_MANIFEST"
        )
        report_path = _external_file(
            args.audit_report, repository, "REMOTE_SPLIT_AUDIT_REPORT"
        )
        receipt_path = _external_file(
            args.audit_receipt, repository, "REMOTE_SPLIT_AUDIT_RECEIPT"
        )
        output_path = args.output.expanduser()
        if not output_path.is_absolute():
            output_path = Path.cwd() / output_path
        if output_path.is_symlink() or any(
            parent.is_symlink() for parent in output_path.parents
        ):
            raise RemoteSplitError("REMOTE_SPLIT_OUTPUT_SYMLINK_REJECTED")
        output_path = output_path.absolute()
        try:
            output_path.relative_to(repository)
        except ValueError:
            pass
        else:
            raise RemoteSplitError("REMOTE_SPLIT_OUTPUT_MUST_BE_OUTSIDE_REPOSITORY")
        if output_path.exists():
            raise RemoteSplitError("REMOTE_SPLIT_OUTPUT_ALREADY_EXISTS")
        audit_output_path = args.audit_output
        if audit_output_path is None:
            audit_output_path = output_path.with_name(output_path.name + ".audit.json")
        audit_output_path = audit_output_path.expanduser()
        if not audit_output_path.is_absolute():
            audit_output_path = Path.cwd() / audit_output_path
        if audit_output_path.is_symlink() or any(
            parent.is_symlink() for parent in audit_output_path.parents
        ):
            raise RemoteSplitError("REMOTE_SPLIT_AUDIT_OUTPUT_SYMLINK_REJECTED")
        audit_output_path = audit_output_path.absolute()
        try:
            audit_output_path.relative_to(repository)
        except ValueError:
            pass
        else:
            raise RemoteSplitError("REMOTE_SPLIT_AUDIT_OUTPUT_MUST_BE_OUTSIDE_REPOSITORY")
        if audit_output_path.exists() or audit_output_path == output_path:
            raise RemoteSplitError("REMOTE_SPLIT_AUDIT_OUTPUT_ALREADY_EXISTS_OR_COLLIDES")
        manifest = _read_json(
            manifest_path, "REMOTE_SPLIT_DATASET_MANIFEST_INVALID"
        )
        report = _read_json(report_path, "REMOTE_SPLIT_AUDIT_REPORT_INVALID")
        receipt = _read_json(receipt_path, "REMOTE_SPLIT_AUDIT_RECEIPT_INVALID")
        split = build_remote_patient_split(
            manifest=manifest,
            report=report,
            receipt=receipt,
            split_id=args.split_id,
            seed=args.seed,
            minimum_patients=args.minimum_patients,
        )
        split_sha256 = _write_new_file(output_path, split)
        audit_output = build_split_audit(
            split_manifest_path=output_path,
            intake_run_dir=report_path.parent,
            source_dir=report_path.parent,
        )
        split_audit_sha256 = _write_new_file(audit_output_path, audit_output)
        partitions = {
            name: sum(item["partition"] == name for item in split["groups"])
            for name in ("TRAIN", "VALIDATION", "TEST")
        }
        summary = {
            "schema_version": "1.0",
            "status": "CREATED",
            "output_path": str(output_path),
            "split_id": args.split_id,
            "dataset_manifest_sha256": split["dataset_manifest_sha256"],
            "split_file_sha256": split_sha256,
            "split_audit_path": str(audit_output_path),
            "split_audit_sha256": split_audit_sha256,
            "split_unit": "PATIENT",
            "seed": args.seed,
            "patient_count": len(split["groups"]),
            "patient_counts_by_split": partitions,
            "dicom_pixels_opened": False,
            "density_and_birads_labels_used": False,
            "test_pixels_accessed": False,
            "clinical_validation": False,
        }
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    except (RemoteSplitError, OSError, ValueError, TypeError) as exc:
        print(json.dumps({
            "schema_version": "1.0",
            "status": "BLOCKED",
            "reason_code": str(exc)[:120] or "REMOTE_SPLIT_FAILED",
            "dicom_pixels_opened": False,
            "test_pixels_accessed": False,
            "clinical_validation": False,
        }, indent=2, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
