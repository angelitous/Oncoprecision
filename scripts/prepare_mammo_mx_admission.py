#!/usr/bin/env python3
"""Prepare a local, fail-closed AIME DatasetRecord from a verified Mammo-MX metadata receipt.

This writes only local governance metadata. It does not admit the dataset, inspect DICOM,
resolve patient linkage, approve rights/privacy/ethics, or enable pixel processing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RECORD_ID = 17740027
RECORD_DOI = "10.5281/zenodo.17740027"
EXPECTED_VERSION = "1.0.0"
EXPECTED_LICENSE = "cc-by-4.0"
EXPECTED_METADATA_MD5 = "aad9a12b988a684df831ec1338ed616f"
LICENSE_REFERENCE = "https://creativecommons.org/licenses/by/4.0/"
SOURCE_REFERENCE = "https://zenodo.org/records/17740027"


class AdmissionPreparationError(ValueError):
    """Raised when local source receipt does not satisfy metadata-only contract."""


def _ensure_outside_repository(path: Path) -> None:
    resolved = path.expanduser().resolve()
    try:
        resolved.relative_to(PROJECT_ROOT)
    except ValueError:
        return
    raise AdmissionPreparationError("LOCAL_DATA_ROOT_MUST_BE_OUTSIDE_GIT_REPOSITORY")


def _file_digests(path: Path) -> tuple[str, str, int]:
    md5 = hashlib.md5(usedforsecurity=False)  # publisher's legacy checksum only
    sha256 = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(chunk)
            md5.update(chunk)
            sha256.update(chunk)
    return md5.hexdigest(), sha256.hexdigest(), size


def _sha256(path: Path) -> str:
    return _file_digests(path)[1]


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def prepare_admission(data_root: Path) -> dict[str, Any]:
    root = data_root.expanduser().resolve()
    _ensure_outside_repository(root)
    manifest_path = root / "mammo_mx_acquisition_manifest.json"
    metadata_path = root / "Metadata.csv"
    record_path = root / "dataset_record.local.json"
    receipt_path = root / "metadata_source_receipt.json"

    if record_path.exists() or receipt_path.exists():
        raise AdmissionPreparationError(
            "LOCAL_ADMISSION_ARTIFACT_EXISTS; refusing to overwrite a reviewed record or receipt."
        )
    if not manifest_path.is_file() or not metadata_path.is_file():
        raise AdmissionPreparationError("METADATA_ONLY_ACQUISITION_ARTIFACTS_MISSING")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (
        manifest.get("dataset") != "Mammo-MX"
        or int(manifest.get("record_id", -1)) != RECORD_ID
        or str(manifest.get("doi", "")).lower() != RECORD_DOI
        or str(manifest.get("version", "")) != EXPECTED_VERSION
        or str(manifest.get("license", "")).lower() != EXPECTED_LICENSE
        or manifest.get("acquisition_mode") != "METADATA_ONLY"
        or manifest.get("selected_cohorts") != []
        or manifest.get("dicom_payload_acquired") is not False
        or manifest.get("training_executed") is not False
        or manifest.get("data_stored_in_git") is not False
        or manifest.get("scope") != ["Metadata.csv"]
    ):
        raise AdmissionPreparationError("METADATA_ONLY_MANIFEST_CONTRACT_MISMATCH")

    files = manifest.get("files")
    if not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], dict):
        raise AdmissionPreparationError("METADATA_ONLY_FILE_MANIFEST_INVALID")
    item = files[0]
    if (
        item.get("filename") != "Metadata.csv"
        or item.get("md5") != EXPECTED_METADATA_MD5
        or not isinstance(item.get("size_bytes"), int)
        or item["size_bytes"] <= 0
    ):
        raise AdmissionPreparationError("METADATA_SOURCE_PIN_MISMATCH")

    actual_md5, actual_sha256, actual_size = _file_digests(metadata_path)
    if actual_size != item["size_bytes"]:
        raise AdmissionPreparationError("METADATA_FILE_SIZE_MISMATCH")
    if actual_md5.lower() != EXPECTED_METADATA_MD5:
        raise AdmissionPreparationError("METADATA_FILE_PUBLISHER_MD5_MISMATCH")
    expected_sha256 = item.get("sha256")
    if (
        not isinstance(expected_sha256, str)
        or len(expected_sha256) != 64
        or actual_sha256.lower() != expected_sha256.lower()
    ):
        raise AdmissionPreparationError("METADATA_FILE_SHA256_MISMATCH")

    summary = manifest.get("metadata_summary")
    if not isinstance(summary, dict):
        raise AdmissionPreparationError("METADATA_SUMMARY_MISSING")
    rows = summary.get("rows")
    unique_ids = summary.get("unique_image_ids")
    duplicates = summary.get("duplicate_image_ids")
    if (
        not isinstance(rows, int)
        or not isinstance(unique_ids, int)
        or not isinstance(duplicates, int)
        or rows <= 0
        or rows != unique_ids
        or duplicates != 0
    ):
        raise AdmissionPreparationError("METADATA_IMAGE_ID_INTEGRITY_GATE_FAILED")

    record = DatasetRecord(
        dataset_id="mammo-mx-17740027",
        name="Mammo-MX",
        source=f"Zenodo record {RECORD_ID} (DOI {RECORD_DOI})",
        version=EXPECTED_VERSION,
        acquired_or_downloaded_at=manifest.get("acquired_utc"),
        license_id=EXPECTED_LICENSE,
        license_reference=LICENSE_REFERENCE,
        modality="MG",
        cohort_description=(
            f"Metadata-only source receipt with {rows} metadata rows; "
            "no DICOM cohort payload has been acquired or admitted."
        ),
        annotation_schema=(
            "Reader BI-RADS assessment B0-B6 and breast density D1-D4; "
            "these are distinct image-level annotation families, not pixel masks or pathology."
        ),
        documentation_reference=SOURCE_REFERENCE,
        validation_status=DatasetValidationState.PENDING,
        commercial_use=UsagePermission.UNKNOWN,
        academic_use=UsagePermission.UNKNOWN,
        rights_holder="UNKNOWN",
        permitted_use_scope="UNKNOWN",
        redistribution_conditions="UNKNOWN",
        research_restrictions="UNKNOWN",
        consent_status=GovernanceEvidenceStatus.UNKNOWN,
        ethics_status=GovernanceEvidenceStatus.UNKNOWN,
        deidentification_status=DeidentificationStatus.UNKNOWN,
        notes=(
            "Generated from a checksum-verified metadata-only source receipt. "
            "This is a local governance draft, not an AIME admission. "
            "Rights, institutional authorization, ethics/consent, privacy/de-identification, "
            "patient linkage and patient-grouped split remain unresolved. "
            "Do not process DICOM pixels or train from this record."
        ),
    )
    record.validate()
    if record.admission_status.value != "REQUIRES_REVIEW":
        raise AdmissionPreparationError("FAIL_CLOSED_ADMISSION_STATUS_UNEXPECTED")

    acquisition_manifest_sha256 = _sha256(manifest_path)
    receipt = {
        "schema_version": "1.0",
        "receipt_type": "MAMMO_MX_METADATA_ONLY_SOURCE_RECEIPT",
        "dataset_id": record.dataset_id,
        "record_id": RECORD_ID,
        "doi": RECORD_DOI,
        "version": EXPECTED_VERSION,
        "license_id": EXPECTED_LICENSE,
        "acquired_utc": manifest.get("acquired_utc"),
        "metadata_file": {
            "filename": "Metadata.csv",
            "size_bytes": item["size_bytes"],
            "publisher_md5": item["md5"],
            "local_sha256": actual_sha256,
        },
        "acquisition_manifest_sha256": acquisition_manifest_sha256,
        "metadata_summary": {
            "rows": rows,
            "unique_image_ids": unique_ids,
            "duplicate_image_ids": duplicates,
        },
        "acquisition_mode": "METADATA_ONLY",
        "selected_cohorts": [],
        "dicom_payload_acquired": False,
        "aime_admission_status": record.admission_status.value,
        "pixel_processing_allowed": False,
        "training_executed": False,
        "clinical_use": False,
    }

    _write_json_atomic(record_path, record.to_dict())
    _write_json_atomic(receipt_path, receipt)
    return {
        "dataset_id": record.dataset_id,
        "admission_status": record.admission_status.value,
        "metadata_rows": rows,
        "unique_image_ids": unique_ids,
        "metadata_sha256": actual_sha256,
        "acquisition_manifest_sha256": acquisition_manifest_sha256,
        "dataset_record": record_path.name,
        "source_receipt": receipt_path.name,
        "pixel_processing_allowed": False,
        "training_executed": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Prepare a local fail-closed AIME DatasetRecord from Mammo-MX metadata-only acquisition."
    )
    parser.add_argument(
        "--data-root",
        type=Path,
        default=Path(os.environ.get(
            "ONCOPRECISION_DATA_ROOT",
            Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
            / "OncoPrecision/datasets/mammo_mx/17740027",
        )),
        help="External local Mammo-MX metadata-only acquisition directory.",
    )
    args = parser.parse_args(argv)
    try:
        result = prepare_admission(args.data_root)
    except Exception as exc:
        print(
            f"ADMISSION_PREPARATION_BLOCKED: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 2
    print("MAMMO_MX_ADMISSION_DRAFT=PASS")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print("AIME_ADMISSION=REQUIRES_REVIEW | PIXEL_PROCESSING=BLOCKED | TRAINING=NOT_STARTED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
