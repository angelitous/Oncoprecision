"""CBIS-DDSM metadata audit adapter.

This adapter validates the TCIA case-description CSVs and reconstructs the
participant grouping token before any image, ROI or pathology data can be used.
It is intentionally metadata-audit-only: file-to-DICOM matching, ROI coordinate
semantics and exact lesion/specimen correspondence require a later audit.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import tempfile
from typing import Any, Mapping

from oncoprecision.governance.contracts import DatasetRecord

DATASET_ID = "cbis-ddsm"
DATASET_VERSION = "TCIA_COLLECTION_V1_2017-09-14"
DATASET_DOI = "10.7937/K9/TCIA.2016.7O02S9CY"
EXPECTED_LICENSE = "cc-by-3.0"
PARTICIPANT_ID_RE = re.compile(r"^P_(?P<participant>\d{5})$", re.IGNORECASE)
SOURCE_IMAGE_ID_RE = re.compile(
    r"^(?P<kind>Mass|Calc)-(?P<split>Training|Test)_P_"
    r"(?P<participant>\d{5})_(?P<side>LEFT|RIGHT)_(?P<view>CC|MLO)(?:_\d+)?$",
    re.IGNORECASE,
)
REQUIRED_COLUMNS = {
    "patient_id",
    "breast_density",
    "left or right breast",
    "image view",
    "abnormality id",
    "abnormality type",
    "assessment",
    "pathology",
    "subtlety",
    "image file path",
    "cropped image file path",
    "roi mask file path",
}
INPUT_KEYS = ("mass_train", "mass_test", "calc_train", "calc_test")
PROJECT_ROOT = Path(__file__).resolve().parents[3]


class CBISDDSMAuditError(ValueError):
    """Raised when the CBIS-DDSM metadata schema or participant linkage is unsafe."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_sha256(value: Any) -> str:
    raw = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _write_json_atomic(path: Path, value: dict[str, Any]) -> None:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise CBISDDSMAuditError("OUTPUT_PATH_SYMLINK_REJECTED")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _external_file(path: str | Path, *, label: str) -> Path:
    original = Path(path).expanduser().absolute()
    if original.is_symlink() or any(parent.is_symlink() for parent in original.parents):
        raise CBISDDSMAuditError(f"{label.upper()}_PATH_SYMLINK_REJECTED")
    try:
        resolved = original.resolve(strict=True)
    except OSError as exc:
        raise CBISDDSMAuditError(f"{label.upper()}_FILE_MISSING") from exc
    try:
        resolved.relative_to(PROJECT_ROOT)
    except ValueError:
        pass
    else:
        raise CBISDDSMAuditError("RESEARCH_INPUTS_MUST_REMAIN_OUTSIDE_GIT")
    if not resolved.is_file():
        raise CBISDDSMAuditError(f"{label.upper()}_PATH_NOT_FILE")
    return resolved


def _external_directory(path: str | Path, *, label: str) -> Path:
    original = Path(path).expanduser().absolute()
    if original.is_symlink() or any(parent.is_symlink() for parent in original.parents):
        raise CBISDDSMAuditError(f"{label.upper()}_PATH_SYMLINK_REJECTED")
    try:
        resolved = original.resolve(strict=True)
    except OSError as exc:
        raise CBISDDSMAuditError(f"{label.upper()}_DIRECTORY_MISSING") from exc
    try:
        resolved.relative_to(PROJECT_ROOT)
    except ValueError:
        pass
    else:
        raise CBISDDSMAuditError("RESEARCH_INPUTS_MUST_REMAIN_OUTSIDE_GIT")
    if not resolved.is_dir():
        raise CBISDDSMAuditError(f"{label.upper()}_PATH_NOT_DIRECTORY")
    return resolved


def _safe_source_relative_path(value: Any, *, label: str) -> str:
    text = str(value or "").strip().replace("\\", "/")
    if not text or "\x00" in text:
        raise CBISDDSMAuditError(f"{label.upper()}_PATH_EMPTY_OR_INVALID")
    posix = PurePosixPath(text)
    windows = PureWindowsPath(text)
    if (
        posix.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or any(part in {"", ".", ".."} for part in posix.parts)
    ):
        raise CBISDDSMAuditError(f"{label.upper()}_PATH_TRAVERSAL_OR_ABSOLUTE")
    if posix.parts and posix.parts[0].casefold() == "cbis-ddsm":
        text = PurePosixPath(*posix.parts[1:]).as_posix()
        if not text:
            raise CBISDDSMAuditError(f"{label.upper()}_PATH_HAS_NO_SOURCE_SUFFIX")
    return text


def _participant_id(value: Any) -> str:
    """Parse the source participant token (for example P_00038)."""
    match = PARTICIPANT_ID_RE.fullmatch(str(value or "").strip())
    if match is None:
        raise CBISDDSMAuditError("PATIENT_ID_DOES_NOT_MATCH_CBI_DSDDM_PARTICIPANT_PATTERN")
    return match.group("participant")


def _source_image_identity(
    relative_path: str,
) -> tuple[str, str, str, str, str]:
    """Parse mass/calc, source split, participant, side and view from the image path prefix."""
    parts = PurePosixPath(relative_path).parts
    if not parts:
        raise CBISDDSMAuditError("SOURCE_IMAGE_PATH_HAS_NO_CASE_PREFIX")
    match = SOURCE_IMAGE_ID_RE.fullmatch(parts[0])
    if match is None:
        raise CBISDDSMAuditError("SOURCE_IMAGE_PATH_CASE_PREFIX_INVALID")
    return (
        match.group("kind").casefold(),
        match.group("split").casefold(),
        match.group("participant"),
        match.group("side").upper(),
        match.group("view").upper(),
    )


def _strict_csv_rows(
    path: Path,
    *,
    expected_kind: str,
    expected_split: str,
    identity_key: bytes,
    inspect_annotations: bool,
) -> tuple[list[dict[str, Any]], int, str]:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            fieldnames = reader.fieldnames or []
            normalized_headers = [str(value or "").strip().casefold() for value in fieldnames]
            if len(normalized_headers) != len(set(normalized_headers)):
                raise CBISDDSMAuditError("DESCRIPTION_CSV_DUPLICATE_COLUMNS")
            if not REQUIRED_COLUMNS.issubset(set(normalized_headers)):
                missing = sorted(REQUIRED_COLUMNS - set(normalized_headers))
                raise CBISDDSMAuditError(f"DESCRIPTION_CSV_MISSING_COLUMNS:{','.join(missing)}")
            # Use source-preserving normalized header names. Only the participant
            # key is accessed for source-test files; no test annotations/labels
            # or source image paths are interpreted by this audit.
            reader.fieldnames = normalized_headers
            records: list[dict[str, Any]] = []
            participant_hmacs: set[str] = set()
            row_count = 0
            for raw in reader:
                row_count += 1
                if None in raw:
                    raise CBISDDSMAuditError("DESCRIPTION_CSV_ROW_HAS_EXTRA_FIELDS")
                if not inspect_annotations:
                    participant_token = _participant_id(raw.get("patient_id"))
                    participant_hmacs.add(
                        hmac.new(
                            identity_key,
                            f"cbis-ddsm-participant\x00{participant_token}".encode("utf-8"),
                            hashlib.sha256,
                        ).hexdigest()
                    )
                    continue

                participant_token = _participant_id(raw.get("patient_id"))
                image_path = _safe_source_relative_path(
                    raw.get("image file path"),
                    label="image_file",
                )
                source_kind, source_split, source_participant, side, view = (
                    _source_image_identity(image_path)
                )
                if source_kind != expected_kind.casefold():
                    raise CBISDDSMAuditError("SOURCE_IMAGE_KIND_DOES_NOT_MATCH_DESCRIPTION_FILE")
                if source_split != expected_split.casefold():
                    raise CBISDDSMAuditError("SOURCE_IMAGE_SPLIT_DOES_NOT_MATCH_DESCRIPTION_FILE")
                if source_participant != participant_token:
                    raise CBISDDSMAuditError("SOURCE_IMAGE_PARTICIPANT_DOES_NOT_MATCH_PATIENT_ID")
                row_side = str(raw.get("left or right breast") or "").strip().upper()
                row_view = str(raw.get("image view") or "").strip().upper()
                if row_side not in {"LEFT", "RIGHT"} or row_side != side:
                    raise CBISDDSMAuditError("DESCRIPTION_CSV_LATERALITY_DOES_NOT_MATCH_SOURCE_PATH")
                if row_view not in {"CC", "MLO"} or row_view != view:
                    raise CBISDDSMAuditError("DESCRIPTION_CSV_VIEW_DOES_NOT_MATCH_SOURCE_PATH")
                abnormality_id = str(raw.get("abnormality id") or "").strip()
                if not abnormality_id.isdigit():
                    raise CBISDDSMAuditError("DESCRIPTION_CSV_ABNORMALITY_ID_INVALID")
                abnormality_type = str(raw.get("abnormality type") or "").strip().casefold()
                expected_abnormality = "mass" if expected_kind.casefold() == "mass" else "calcification"
                if abnormality_type not in {expected_abnormality, expected_kind.casefold()}:
                    raise CBISDDSMAuditError("DESCRIPTION_CSV_ABNORMALITY_TYPE_MISMATCH")
                crop_path_raw = str(raw.get("cropped image file path") or "").strip()
                mask_path_raw = str(raw.get("roi mask file path") or "").strip()
                crop_path = (
                    _safe_source_relative_path(crop_path_raw, label="cropped_image")
                    if crop_path_raw else None
                )
                mask_path = (
                    _safe_source_relative_path(mask_path_raw, label="roi_mask")
                    if mask_path_raw else None
                )
                identity = hmac.new(
                    identity_key,
                    f"cbis-ddsm-participant\x00{participant_token}".encode("utf-8"),
                    hashlib.sha256,
                ).hexdigest()
                participant_hmacs.add(identity)
                records.append({
                    "participant_group_hmac_sha256": identity,
                    "source_participant_token_sha256": hashlib.sha256(
                        str(raw["patient_id"]).encode("utf-8")
                    ).hexdigest(),
                    "laterality": "L" if side == "LEFT" else "R",
                    "view_position": view,
                    "abnormality_type": expected_abnormality,
                    "abnormality_id": int(abnormality_id),
                    "image_file_path": image_path,
                    "cropped_image_file_path": crop_path,
                    "roi_mask_file_path": mask_path,
                    "pathology_candidate": str(raw.get("pathology") or "").strip().upper() or "UNKNOWN",
                    "assessment_candidate": str(raw.get("assessment") or "").strip(),
                    "density_candidate": str(raw.get("breast_density") or "").strip(),
                    "subtlety_candidate": str(raw.get("subtlety") or "").strip(),
                })
            return records, row_count, _canonical_sha256(sorted(participant_hmacs))
    except CBISDDSMAuditError:
        raise
    except (OSError, UnicodeError, csv.Error) as exc:
        raise CBISDDSMAuditError("DESCRIPTION_CSV_UNREADABLE") from exc


def _validate_dataset_record(path: Path) -> DatasetRecord:
    try:
        record = DatasetRecord.from_dict(
            json.loads(path.read_text(encoding="utf-8"))
        )
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise CBISDDSMAuditError("AIME_DATASET_RECORD_INVALID") from exc
    if (
        record.dataset_id != DATASET_ID
        or record.version != DATASET_VERSION
        or record.admission_status.value != "ACCEPTED"
        or str(record.license_id).casefold() != EXPECTED_LICENSE
    ):
        raise CBISDDSMAuditError("AIME_OR_TCIA_LICENSE_SCOPE_NOT_ACCEPTED")
    return record


def audit_cbis_ddsm_metadata(
    *,
    data_root: str | Path,
    dataset_record_path: str | Path,
    description_csvs: Mapping[str, str | Path],
    output_dir: str | Path,
    identity_key: bytes,
) -> dict[str, Any]:
    """Audit train annotation metadata and test participant keys without reading test labels/images.

    This is not a detector or mask source adapter. Full DICOM integrity,
    participant-to-DICOM crosswalk, ROI mask coordinate semantics and exact
    specimen linkage are intentionally separate admission gates.
    """
    root = _external_directory(data_root, label="DATA_ROOT")
    record_path = _external_file(dataset_record_path, label="AIME_RECORD")
    output = Path(output_dir).expanduser().absolute()
    if output.is_symlink() or any(parent.is_symlink() for parent in output.parents):
        raise CBISDDSMAuditError("OUTPUT_PATH_SYMLINK_REJECTED")
    try:
        output.resolve().relative_to(PROJECT_ROOT)
    except ValueError:
        pass
    else:
        raise CBISDDSMAuditError("AUDIT_OUTPUT_MUST_REMAIN_OUTSIDE_GIT")
    try:
        output.resolve().relative_to(root)
    except ValueError:
        pass
    else:
        raise CBISDDSMAuditError("AUDIT_OUTPUT_MUST_REMAIN_OUTSIDE_SOURCE_DATA")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise CBISDDSMAuditError("OUTPUT_DIRECTORY_MUST_BE_NEW_OR_EMPTY")
    if not isinstance(identity_key, bytes) or len(identity_key) < 32:
        raise CBISDDSMAuditError("IDENTITY_KEY_MISSING_OR_TOO_SHORT")
    if set(description_csvs) != set(INPUT_KEYS):
        raise CBISDDSMAuditError("ALL_FOUR_TRAIN_TEST_DESCRIPTION_CSVS_REQUIRED")

    _validate_dataset_record(record_path)
    file_reports: dict[str, Any] = {}
    training_records: list[dict[str, Any]] = []
    train_participant_sets: set[str] = set()
    test_participant_sets: set[str] = set()
    source_manifest_rows: list[dict[str, Any]] = []

    for key in INPUT_KEYS:
        split = "training" if key.endswith("train") else "test"
        kind = "mass" if key.startswith("mass") else "calc"
        csv_path = _external_file(description_csvs[key], label=f"{key}_description")
        records, row_count, participant_digest = _strict_csv_rows(
            csv_path,
            expected_kind=kind,
            expected_split=split,
            identity_key=identity_key,
            inspect_annotations=(split == "training"),
        )
        participants = {
            item["participant_group_hmac_sha256"] for item in records
        } if split == "training" else set()
        if split == "training":
            training_records.extend(records)
            train_participant_sets.update(participants)
        # Test file rows are not persisted or label-parsed. Re-read only its
        # participant-key column to build a leak-detection set.
        if split == "test":
            test_participant_sets.update(
                _read_test_participant_hmacs(
                    csv_path,
                    expected_kind=kind,
                    identity_key=identity_key,
                )
            )
        digest = _sha256_file(csv_path)
        file_reports[key] = {
            "filename": csv_path.name,
            "sha256": digest,
            "row_count": row_count,
            "participant_key_set_sha256": participant_digest,
            "split": split.upper(),
            "annotation_fields_parsed": split == "training",
        }
        source_manifest_rows.append({
            "description_key": key,
            "sha256": digest,
            "row_count": row_count,
        })

    overlap = train_participant_sets & test_participant_sets
    image_to_patient: dict[str, str] = {}
    for record in training_records:
        previous = image_to_patient.setdefault(
            record["image_file_path"],
            record["participant_group_hmac_sha256"],
        )
        if previous != record["participant_group_hmac_sha256"]:
            raise CBISDDSMAuditError("DICOM_SOURCE_PATH_LINKS_MULTIPLE_PARTICIPANTS")

    image_count = len(image_to_patient)
    mass_mask_candidates = sum(
        item["roi_mask_file_path"] is not None
        for item in training_records
        if item["abnormality_type"] == "mass"
    )
    calc_mask_candidates = sum(
        item["roi_mask_file_path"] is not None
        for item in training_records
        if item["abnormality_type"] == "calcification"
    )
    pathology_counts: dict[str, int] = {}
    for item in training_records:
        label = item["pathology_candidate"]
        pathology_counts[label] = pathology_counts.get(label, 0) + 1

    blockers = [
        "DICOM file-to-description path mapping and byte/pixel integrity have not been verified.",
        "The source contains multiple DICOM PatientIDs per participant; the participant-to-DICOM PatientID crosswalk is not yet verified.",
        "Full-field acquisition domain is digitized screen-film converted to DICOM; it must be stratified and reported separately from native FFDM.",
        "Original ROI localization is a general lesion location, not a precise universal contour reference.",
        "Mass-only level-set refinement is algorithmic ROI refinement, not dual-reader expert contour truth; calcification masks are not an equivalent reference.",
        "Pathology labels are row/case-level candidates; exact lesion-image-participant-specimen linkage is not established by this metadata audit.",
        "TCIA CC BY 3.0 attribution and local authorization/allowed-purpose review remain independently required.",
    ]
    if overlap:
        blockers.append("Participant identifiers appear in both the source training and test descriptions.")
    report = {
        "schema_version": "1.0",
        "dataset_id": DATASET_ID,
        "dataset_version": DATASET_VERSION,
        "source_reference": "https://www.cancerimagingarchive.net/collection/cbis-ddsm/",
        "source_identifier": DATASET_DOI,
        "source_license": EXPECTED_LICENSE,
        "status": "METADATA_AUDIT_COMPLETE",
        "adapter_status": "IMPLEMENTED_METADATA_AUDIT_ONLY",
        "training_eligible": False,
        "source_train_test_patient_disjoint": not bool(overlap),
        "source_train_test_participant_overlap_count": len(overlap),
        "source_train_test_participant_counts": {
            "training": len(train_participant_sets),
            "test": len(test_participant_sets),
        },
        "training_description_row_count": len(training_records),
        "training_unique_source_image_path_count": image_count,
        "mass_roi_mask_candidate_count": mass_mask_candidates,
        "calcification_roi_mask_candidate_count": calc_mask_candidates,
        "training_pathology_candidate_counts": pathology_counts,
        "description_files": file_reports,
        "source_description_manifest_sha256": _canonical_sha256(source_manifest_rows),
        "patient_identifiers_persisted": False,
        "image_or_mask_bytes_opened": False,
        "test_annotation_fields_parsed": False,
        "blockers": blockers,
        "limitations": [
            "This is a metadata-only audit; no DICOM or ROI mask file is opened or hashed.",
            "The built-in TCIA source split is not accepted as patient-disjoint until participant overlap is checked.",
            "Case-level pathology is not promoted to lesion malignancy ground truth.",
            "ROI masks are candidate artifacts only and are not automatically ingested into the canonical mask manifest.",
        ],
        "created_utc": datetime.now(timezone.utc).isoformat(),
    }
    report["audit_sha256"] = _canonical_sha256(report)
    output.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(output / "cbis_ddsm_metadata_audit.json", report)
    return report


def _read_test_participant_hmacs(
    path: Path,
    *,
    expected_kind: str,
    identity_key: bytes,
) -> set[str]:
    result: set[str] = set()
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            for raw in reader:
                participant_token = _participant_id(raw.get("patient_id"))
                result.add(hmac.new(
                    identity_key,
                    f"cbis-ddsm-participant\x00{participant_token}".encode("utf-8"),
                    hashlib.sha256,
                ).hexdigest())
    except (OSError, UnicodeError, csv.Error) as exc:
        raise CBISDDSMAuditError("TEST_PARTICIPANT_KEY_SCAN_FAILED") from exc
    return result
        raise CBISDDSMAuditError("TEST_PARTICIPANT_KEY_SCAN_FAILED") from exc
    return result
