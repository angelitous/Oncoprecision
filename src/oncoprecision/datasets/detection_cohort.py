"""Fail-closed admission of source-normalized mammography detection cohorts.

The import manifest contains only source-issued pseudonymous patient tokens. Raw
identifiers are HMACed in memory and are never copied to the canonical manifest.
This module does not infer patient identity, lesion negatives, or coordinate semantics.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import secrets
import shutil
import tempfile
from typing import Any, Mapping

import numpy as np

from oncoprecision.datasets.spatial import canonical_sha256, validate_spatial_manifest_dict
from oncoprecision.dicom.reader import AcquisitionSupport, read_dicom
from oncoprecision.governance.contracts import DatasetRecord


_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_IMPORT_FIELDS = {
    "schema_version", "dataset_id", "dataset_version", "source_domain",
    "intended_use", "source_inventory_path", "intake_manifest_path", "annotation_source_path",
    "deidentification_evidence_path",
    "rights_evidence_path", "patient_linkage_evidence_path",
    "coordinate_semantics_evidence_path", "negative_policy_evidence_path",
    "source_coverage_evidence_path",
    "source_integrity_status", "full_cohort_archive_coverage",
    "development_partition_complete", "label_map", "images",
    "import_manifest_sha256",
}
_IMAGE_IMPORT_FIELDS = {
    "source_image_uid", "relative_path", "source_partition",
    "annotation_state", "boxes", "negative_evidence",
}
_BOX_IMPORT_FIELDS = {
    "category", "bbox_xyxy", "annotation_type", "annotation_source", "reader_count",
}
_NEGATIVE_IMPORT_FIELDS = {"evidence_type", "source_reference"}
_INVENTORY_FIELDS = {
    "schema_version", "dataset_id", "dataset_version", "status",
    "full_cohort_archive_coverage", "development_partition_complete",
    "files", "inventory_sha256",
}


class DetectionCohortError(ValueError):
    """Raised when a cohort cannot be admitted without inventing evidence."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DetectionCohortError("JSON_DUPLICATE_KEY")
        result[key] = value
    return result


def _read_json(path: Path, code: str) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                DetectionCohortError("JSON_NONFINITE_VALUE")
            ),
        )
    except DetectionCohortError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DetectionCohortError(code) from exc
    if not isinstance(value, dict):
        raise DetectionCohortError(code)
    return value


def _resolve_path(
    value: str | Path,
    *,
    base: Path | None = None,
    must_exist: bool = True,
    external_to_repo: bool = True,
) -> Path:
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise DetectionCohortError("COHORT_PATH_EMPTY")
    raw = Path(value).expanduser()
    if not raw.is_absolute() and base is not None:
        raw = base / raw
    raw = raw.absolute()
    if raw.is_symlink() or any(parent.is_symlink() for parent in raw.parents):
        raise DetectionCohortError("COHORT_PATH_SYMLINK_REJECTED")
    try:
        resolved = raw.resolve(strict=must_exist)
    except OSError as exc:
        raise DetectionCohortError(f"COHORT_PATH_UNRESOLVED:{raw.name}") from exc
    if external_to_repo:
        try:
            resolved.relative_to(_PROJECT_ROOT)
        except ValueError:
            pass
        else:
            raise DetectionCohortError("RESEARCH_DATA_AND_EVIDENCE_MUST_REMAIN_OUTSIDE_GIT")
    return resolved


def _safe_relative_path(value: Any) -> bool:
    if not isinstance(value, str) or not value or "\\" in value:
        return False
    posix = PurePosixPath(value)
    windows = PureWindowsPath(value)
    return not (
        "\x00" in value
        or posix.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or not posix.parts
        or any(part in {"", ".", ".."} for part in posix.parts)
    )


def _is_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(char in "0123456789abcdef" for char in value)
    )


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    if path.exists():
        raise DetectionCohortError("COHORT_OUTPUT_ALREADY_EXISTS")
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise DetectionCohortError("COHORT_OUTPUT_SYMLINK_REJECTED")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _load_evidence(
    import_payload: Mapping[str, Any],
    key: str,
    *,
    base: Path,
    dataset_id: str,
    dataset_version: str,
) -> tuple[dict[str, Any], Path, str]:
    path = _resolve_path(import_payload.get(key, ""), base=base)
    evidence = _read_json(path, f"{key.upper()}_UNREADABLE_OR_INVALID")
    if (
        evidence.get("schema_version") != "1.0"
        or evidence.get("dataset_id") != dataset_id
        or evidence.get("dataset_version") != dataset_version
    ):
        raise DetectionCohortError(f"{key.upper()}_DATASET_SCOPE_MISMATCH")
    return evidence, path, _sha256_file(path)


def _validate_intake_manifest(
    path: Path,
    *,
    dataset_id: str,
) -> tuple[dict[str, Any], str, dict[str, dict[str, Any]]]:
    """Verify AIME intake integrity and already-pseudonymized patient linkage."""
    value = _read_json(path, "AIME_INTAKE_MANIFEST_UNREADABLE_OR_INVALID")
    entries = value.get("entries")
    if (
        value.get("schema_version") != "1.0"
        or value.get("dataset_id") != dataset_id
        or not isinstance(entries, list)
        or not entries
    ):
        raise DetectionCohortError("AIME_INTAKE_MANIFEST_SCOPE_OR_ENTRIES_INVALID")
    canonical_payload = {
        key: value.get(key)
        for key in (
            "schema_version", "dataset_id", "file_count", "unique_content_count",
            "entries", "source_content_sha256",
        )
    }
    if canonical_sha256(canonical_payload) != value.get("manifest_sha256"):
        raise DetectionCohortError("AIME_INTAKE_MANIFEST_HASH_MISMATCH")
    by_hash: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise DetectionCohortError("AIME_INTAKE_ENTRY_INVALID")
        digest = entry.get("file_sha256")
        patient_token = entry.get("patient_internal_id")
        if not _is_sha256(digest) or digest in by_hash:
            raise DetectionCohortError("AIME_INTAKE_FILE_HASH_INVALID_OR_DUPLICATE")
        if (
            entry.get("status") != "VALID"
            or entry.get("acquisition_support") != "MAMMOGRAPHY_2D"
            or not isinstance(patient_token, str)
            or len(patient_token) != 34
            or not patient_token.startswith("p_")
            or any(char not in "0123456789abcdef" for char in patient_token[2:])
        ):
            raise DetectionCohortError("AIME_INTAKE_VALID_PATIENT_LINKAGE_REQUIRED")
        by_hash[digest] = entry
    if value.get("unique_content_count") != len(by_hash):
        raise DetectionCohortError("AIME_INTAKE_UNIQUE_CONTENT_COUNT_MISMATCH")
    return value, _sha256_file(path), by_hash


def _validate_review_metadata(value: Mapping[str, Any], prefix: str) -> None:
    for key in ("evidence_reference", "reviewed_by_role", "reviewed_on"):
        if not isinstance(value.get(key), str) or not value[key].strip():
            raise DetectionCohortError(f"{prefix}_{key.upper()}_MISSING")


def _validate_inventory(
    path: Path,
    *,
    data_root: Path,
    dataset_id: str,
    dataset_version: str,
) -> tuple[dict[str, Any], str]:
    inventory = _read_json(path, "SOURCE_INVENTORY_UNREADABLE_OR_INVALID")
    if set(inventory) != _INVENTORY_FIELDS:
        raise DetectionCohortError("SOURCE_INVENTORY_FIELDS_INVALID")
    declared = inventory.get("inventory_sha256")
    payload = {key: value for key, value in inventory.items() if key != "inventory_sha256"}
    if (
        inventory.get("schema_version") != "1.0"
        or inventory.get("dataset_id") != dataset_id
        or inventory.get("dataset_version") != dataset_version
        or inventory.get("status") != "VERIFIED"
        or inventory.get("full_cohort_archive_coverage") is not True
        or inventory.get("development_partition_complete") is not True
        or not _is_sha256(declared)
        or canonical_sha256(payload) != declared
    ):
        raise DetectionCohortError("SOURCE_INVENTORY_NOT_VERIFIED_OR_SCOPE_MISMATCH")

    files = inventory.get("files")
    if not isinstance(files, list) or not files:
        raise DetectionCohortError("SOURCE_INVENTORY_FILE_LIST_MISSING")
    expected: dict[str, dict[str, Any]] = {}
    for item in files:
        if (
            not isinstance(item, dict)
            or set(item) != {"relative_path", "sha256", "size_bytes"}
            or not _safe_relative_path(item.get("relative_path"))
            or not _is_sha256(item.get("sha256"))
            or not isinstance(item.get("size_bytes"), int)
            or isinstance(item.get("size_bytes"), bool)
            or item["size_bytes"] < 0
        ):
            raise DetectionCohortError("SOURCE_INVENTORY_ENTRY_INVALID")
        relative = item["relative_path"]
        if relative in expected:
            raise DetectionCohortError("SOURCE_INVENTORY_DUPLICATE_PATH")
        expected[relative] = item

    observed: dict[str, Path] = {}
    for candidate in sorted(data_root.rglob("*")):
        if candidate.is_symlink():
            raise DetectionCohortError("SOURCE_DATA_SYMLINK_REJECTED")
        if candidate.is_file():
            relative = candidate.relative_to(data_root).as_posix()
            observed[relative] = candidate
    if set(observed) != set(expected):
        raise DetectionCohortError("SOURCE_INVENTORY_DOES_NOT_COVER_EXACT_DATA_ROOT")
    for relative, candidate in observed.items():
        entry = expected[relative]
        if (
            candidate.stat().st_size != entry["size_bytes"]
            or _sha256_file(candidate) != entry["sha256"]
        ):
            raise DetectionCohortError(f"SOURCE_FILE_INTEGRITY_MISMATCH:{relative}")
    return inventory, _sha256_file(path)


def _validate_label_map(value: Any) -> dict[str, int]:
    if not isinstance(value, dict) or not value:
        raise DetectionCohortError("COHORT_LABEL_MAP_INVALID")
    result: dict[str, int] = {}
    ids: list[int] = []
    for category, category_id in value.items():
        if (
            not isinstance(category, str)
            or not category.strip()
            or category.strip() != category
            or not isinstance(category_id, int)
            or isinstance(category_id, bool)
            or category_id < 1
        ):
            raise DetectionCohortError("COHORT_LABEL_MAP_ENTRY_INVALID")
        result[category] = category_id
        ids.append(category_id)
    if sorted(ids) != list(range(1, len(ids) + 1)):
        raise DetectionCohortError("COHORT_LABEL_MAP_IDS_NOT_CONTIGUOUS")
    return result


def _pixel_sha256(pixels: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(pixels).tobytes(order="C")).hexdigest()


def _patient_hmac(identity_key: bytes, dataset_id: str, source_token: str) -> str:
    message = (
        "oncoprecision:patient-group:v1\x00"
        + dataset_id
        + "\x00"
        + source_token
    ).encode("utf-8")
    return hmac.new(identity_key, message, hashlib.sha256).hexdigest()


def _validate_evidence(
    evidence: Mapping[str, Any],
    *,
    import_payload: Mapping[str, Any],
) -> None:
    rights, patient, coordinates, negatives = evidence["rights"], evidence["patient"], evidence["coordinates"], evidence["negatives"]
    deidentification = evidence["deidentification"]
    coverage = evidence["coverage"]
    if (
        rights.get("status") != "APPROVED"
        or rights.get("permitted_use") != "RETROSPECTIVE_RESEARCH_ONLY"
    ):
        raise DetectionCohortError("RIGHTS_EVIDENCE_NOT_APPROVED_FOR_RESEARCH")
    _validate_review_metadata(rights, "RIGHTS_EVIDENCE")
    if (
        patient.get("status") != "VERIFIED"
        or patient.get("token_kind") not in {
            "SOURCE_ISSUED_STABLE_PSEUDONYM",
            "AUTHORIZED_STABLE_PSEUDONYM",
            "AIME_HMAC_PATIENT_PSEUDONYM",
        }
        or patient.get("longitudinal_scope") != "ALL_EXAMS_FOR_PATIENT"
        or patient.get("linkage_method") not in {
            "SOURCE_PROVIDED_STABLE_PSEUDONYM",
            "AUTHORIZED_EXISTING_PATIENT_LINKAGE",
            "AIME_KEYED_PATIENT_HMAC",
        }
        or patient.get("reidentification_performed") is not False
    ):
        raise DetectionCohortError("VERIFIED_LONGITUDINAL_PATIENT_PSEUDONYM_REQUIRED")
    _validate_review_metadata(patient, "PATIENT_LINKAGE_EVIDENCE")
    if (
        coordinates.get("status") != "VERIFIED"
        or coordinates.get("coordinate_system") != "SOURCE_PIXEL_XYXY"
        or coordinates.get("pixel_grid") != "ORIGINAL_STORED_PIXEL_GRID"
        or coordinates.get("x_origin") != 0
        or coordinates.get("y_origin") != 0
        or coordinates.get("x_min_semantics") != "INCLUSIVE"
        or coordinates.get("y_min_semantics") != "INCLUSIVE"
        or coordinates.get("x_max_semantics") != "EXCLUSIVE"
        or coordinates.get("y_max_semantics") != "EXCLUSIVE"
    ):
        raise DetectionCohortError("SOURCE_PIXEL_COORDINATE_SEMANTICS_NOT_VERIFIED")
    _validate_review_metadata(coordinates, "COORDINATE_EVIDENCE")
    if (
        negatives.get("status") != "APPROVED"
        or not isinstance(negatives.get("policy_id"), str)
        or not negatives["policy_id"].strip()
        or not isinstance(negatives.get("known_negative_definition"), str)
        or not negatives["known_negative_definition"].strip()
        or negatives.get("unknown_policy") != "NO_BOX_OR_NO_LABEL_IS_UNKNOWN"
    ):
        raise DetectionCohortError("EXPLICIT_NEGATIVE_POLICY_NOT_APPROVED")
    _validate_review_metadata(negatives, "NEGATIVE_POLICY_EVIDENCE")
    if (
        deidentification.get("status") != "VERIFIED"
        or deidentification.get("method") not in {
            "SOURCE_DEIDENTIFICATION_VALIDATED",
            "AUTHORIZED_DICOM_DEIDENTIFICATION_PIPELINE",
        }
        or deidentification.get("direct_identifier_review") != "PASS"
        or deidentification.get("private_tag_review") != "COMPLETED"
        or deidentification.get("burned_in_annotation_review") != "COMPLETED"
        or deidentification.get("pixel_level_review") not in {"PASS", "DOCUMENTED_LIMITATIONS_ACCEPTED"}
    ):
        raise DetectionCohortError("DICOM_DEIDENTIFICATION_EVIDENCE_NOT_VERIFIED")
    _validate_review_metadata(deidentification, "DEIDENTIFICATION_EVIDENCE")
    if (
        coverage.get("status") != "VERIFIED"
        or coverage.get("scope") != "COMPLETE_DEVELOPMENT_PARTITION"
        or coverage.get("source_test_partition_excluded") is not True
        or coverage.get("all_development_images_enumerated") is not True
        or not _is_sha256(coverage.get("inventory_sha256"))
        or not isinstance(coverage.get("image_count"), int)
        or isinstance(coverage.get("image_count"), bool)
        or coverage.get("image_count") < 1
    ):
        raise DetectionCohortError("SOURCE_DEVELOPMENT_COHORT_COVERAGE_EVIDENCE_INVALID")
    _validate_review_metadata(coverage, "SOURCE_COVERAGE_EVIDENCE")




def create_source_inventory(
    data_root: str | Path,
    output_path: str | Path,
    *,
    dataset_id: str,
    dataset_version: str,
) -> dict[str, Any]:
    """Hash every extracted source file; generated inventory stays DRAFT until reviewed."""
    root = _resolve_path(data_root)
    if not root.is_dir():
        raise DetectionCohortError("SOURCE_DATA_ROOT_NOT_DIRECTORY")
    output = _resolve_path(output_path, must_exist=False)
    try:
        output.relative_to(_PROJECT_ROOT)
    except ValueError:
        pass
    else:
        raise DetectionCohortError("RESEARCH_INVENTORIES_MUST_REMAIN_OUTSIDE_GIT")
    try:
        output.relative_to(root)
    except ValueError:
        pass
    else:
        raise DetectionCohortError("SOURCE_INVENTORY_MUST_REMAIN_OUTSIDE_DATA_ROOT")
    files: list[dict[str, Any]] = []
    for candidate in sorted(root.rglob("*")):
        if candidate.is_symlink():
            raise DetectionCohortError("SOURCE_DATA_SYMLINK_REJECTED")
        if candidate.is_file():
            files.append({
                "relative_path": candidate.relative_to(root).as_posix(),
                "sha256": _sha256_file(candidate),
                "size_bytes": candidate.stat().st_size,
            })
    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "dataset_id": dataset_id,
        "dataset_version": dataset_version,
        "status": "DRAFT",
        "full_cohort_archive_coverage": False,
        "development_partition_complete": False,
        "files": files,
    }
    payload["inventory_sha256"] = canonical_sha256(payload)
    _atomic_json(output, payload)
    return {
        "status": "INVENTORY_DRAFT_CREATED",
        "inventory_path": str(output),
        "file_count": len(files),
        "inventory_sha256": payload["inventory_sha256"],
        "review_required": [
            "Reconcile the extracted inventory against the source archive manifest and confirm complete cohort coverage.",
            "Confirm that the development partition is complete and no source test partition is included in cohort import images.",
            "After independent review, update status/coverage fields and recalculate inventory_sha256.",
        ],
    }


def create_import_template(output_path: str | Path, *, dataset_id: str, dataset_version: str) -> Path:
    output = _resolve_path(output_path, must_exist=False)
    payload = {
        "schema_version": "1.0",
        "dataset_id": dataset_id,
        "dataset_version": dataset_version,
        "source_domain": "SET_SOURCE_DOMAIN",
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "source_inventory_path": "SOURCE_INVENTORY_JSON_PATH",
        "intake_manifest_path": "AIME_INTAKE_MANIFEST_JSON_PATH",
        "annotation_source_path": "SOURCE_ANNOTATION_FILE_PATH",
        "rights_evidence_path": "APPROVED_RIGHTS_EVIDENCE_JSON_PATH",
        "patient_linkage_evidence_path": "VERIFIED_PATIENT_LINKAGE_EVIDENCE_JSON_PATH",
        "coordinate_semantics_evidence_path": "VERIFIED_COORDINATE_SEMANTICS_EVIDENCE_JSON_PATH",
        "negative_policy_evidence_path": "APPROVED_NEGATIVE_POLICY_JSON_PATH",
        "deidentification_evidence_path": "VERIFIED_DICOM_DEIDENTIFICATION_EVIDENCE_JSON_PATH",
        "source_coverage_evidence_path": "VERIFIED_DEVELOPMENT_PARTITION_COVERAGE_EVIDENCE_JSON_PATH",
        "source_integrity_status": "DRAFT",
        "full_cohort_archive_coverage": False,
        "development_partition_complete": False,
        "label_map": {"lesion": 1},
        "images": [
            {
                "source_image_uid": "SOURCE_ISSUED_IMAGE_TOKEN",
                "relative_path": "relative/path/to/image.dcm",
                "source_partition": "DEVELOPMENT",
                "annotation_state": "UNKNOWN",
                "boxes": [],
                "negative_evidence": None,
            }
        ],
    }
    payload["import_manifest_sha256"] = canonical_sha256(payload)
    _atomic_json(output, payload)
    return output


def build_spatial_detection_manifest(
    *,
    data_root: str | Path,
    dataset_record_path: str | Path,
    cohort_import_path: str | Path,
    identity_key: bytes,
    output_manifest_path: str | Path,
    prepared_data_root: str | Path,
) -> dict[str, Any]:
    """Verify source rights, stable patient linkage, annotations and DICOM pixels."""
    if not isinstance(identity_key, bytes) or len(identity_key) < 32:
        raise DetectionCohortError("IDENTITY_KEY_MISSING_OR_TOO_SHORT")
    root = _resolve_path(data_root)
    if not root.is_dir():
        raise DetectionCohortError("SOURCE_DATA_ROOT_NOT_DIRECTORY")
    import_path = _resolve_path(cohort_import_path)
    record_path = _resolve_path(dataset_record_path)
    output_path = _resolve_path(output_manifest_path, must_exist=False)
    prepared_root = _resolve_path(prepared_data_root, must_exist=False)
    for value in (import_path, record_path, output_path, prepared_root):
        try:
            value.relative_to(root)
        except ValueError:
            pass
        else:
            raise DetectionCohortError("CONTROL_FILES_AND_OUTPUT_MUST_REMAIN_OUTSIDE_DATA_ROOT")

    imported = _read_json(import_path, "COHORT_IMPORT_UNREADABLE_OR_INVALID")
    if set(imported) != _IMPORT_FIELDS:
        raise DetectionCohortError("COHORT_IMPORT_FIELDS_INVALID")
    declared_import_hash = imported.get("import_manifest_sha256")
    import_payload = {key: value for key, value in imported.items() if key != "import_manifest_sha256"}
    if (
        imported.get("schema_version") != "1.0"
        or imported.get("intended_use") != "RETROSPECTIVE_RESEARCH_ONLY"
        or imported.get("source_integrity_status") != "VERIFIED"
        or imported.get("full_cohort_archive_coverage") is not True
        or imported.get("development_partition_complete") is not True
        or not _is_sha256(declared_import_hash)
        or canonical_sha256(import_payload) != declared_import_hash
    ):
        raise DetectionCohortError("COHORT_IMPORT_NOT_VERIFIED_OR_HASH_MISMATCH")

    dataset_id = imported.get("dataset_id")
    dataset_version = imported.get("dataset_version")
    source_domain = imported.get("source_domain")
    if (
        not isinstance(dataset_id, str)
        or not dataset_id.strip()
        or not isinstance(dataset_version, str)
        or not dataset_version.strip()
        or not isinstance(source_domain, str)
        or not source_domain.strip()
    ):
        raise DetectionCohortError("COHORT_SOURCE_IDENTITY_INVALID")
    try:
        record = DatasetRecord.from_dict(_read_json(record_path, "AIME_DATASET_RECORD_INVALID"))
        record.validate()
    except (TypeError, ValueError) as exc:
        raise DetectionCohortError("AIME_DATASET_RECORD_INVALID") from exc
    if (
        record.dataset_id != dataset_id
        or record.version != dataset_version
        or record.admission_status.value != "ACCEPTED"
        or record.academic_research_use_gate != "PASS"
    ):
        raise DetectionCohortError("AIME_DATASET_RECORD_NOT_ACCEPTED_FOR_COHORT")

    base = import_path.parent
    if output_path.exists():
        raise DetectionCohortError("COHORT_OUTPUT_ALREADY_EXISTS")
    if prepared_root.exists() and (
        not prepared_root.is_dir() or any(prepared_root.iterdir())
    ):
        raise DetectionCohortError("PREPARED_DATA_ROOT_MUST_BE_NEW_OR_EMPTY")
    try:
        output_path.relative_to(prepared_root)
    except ValueError:
        pass
    else:
        raise DetectionCohortError("COHORT_MANIFEST_MUST_REMAIN_OUTSIDE_PREPARED_DATA_ROOT")
    evidence_specs = {
        "rights": "rights_evidence_path",
        "patient": "patient_linkage_evidence_path",
        "coordinates": "coordinate_semantics_evidence_path",
        "negatives": "negative_policy_evidence_path",
        "deidentification": "deidentification_evidence_path",
        "coverage": "source_coverage_evidence_path",
    }
    evidence: dict[str, Any] = {}
    evidence_hashes: dict[str, str] = {}
    for name, field in evidence_specs.items():
        value, _, digest = _load_evidence(
            imported, field, base=base, dataset_id=dataset_id, dataset_version=dataset_version
        )
        evidence[name] = value
        evidence_hashes[name] = digest
    _validate_evidence(evidence, import_payload=imported)

    inventory_path = _resolve_path(imported["source_inventory_path"], base=base)
    inventory, source_manifest_hash = _validate_inventory(
        inventory_path,
        data_root=root,
        dataset_id=dataset_id,
        dataset_version=dataset_version,
    )
    coverage = evidence["coverage"]
    inventory_image_count = sum(
        PurePosixPath(item["relative_path"]).suffix.lower() in {".dcm", ".dicom", ".ima"}
        for item in inventory["files"]
    )
    if (
        coverage.get("inventory_sha256") != inventory.get("inventory_sha256")
        or coverage.get("image_count") != inventory_image_count
    ):
        raise DetectionCohortError("SOURCE_COVERAGE_EVIDENCE_INVENTORY_BINDING_MISMATCH")
    deidentification = evidence["deidentification"]
    if (
        deidentification.get("source_inventory_sha256") != inventory.get("inventory_sha256")
        or deidentification.get("image_count") != inventory_image_count
    ):
        raise DetectionCohortError("DEIDENTIFICATION_EVIDENCE_INVENTORY_BINDING_MISMATCH")
    intake_path = _resolve_path(imported["intake_manifest_path"], base=base)
    _intake_manifest, intake_manifest_hash, intake_by_hash = _validate_intake_manifest(
        intake_path, dataset_id=dataset_id
    )
    patient_evidence = evidence["patient"]
    if patient_evidence.get("aime_intake_manifest_sha256") != intake_manifest_hash:
        raise DetectionCohortError("PATIENT_LINKAGE_EVIDENCE_AIME_MANIFEST_BINDING_MISMATCH")
    if dataset_id == "vindr-mammo" and dataset_version == "1.0.0":
        raise DetectionCohortError(
            "VINDR_MAMMO_1_0_0_HAS_NO_RELEASED_LONGITUDINAL_PATIENT_ID; "
            "study_id_is_exam_level_and_must_not_be_reused_as_patient_id"
        )
    annotation_path = _resolve_path(imported["annotation_source_path"], base=base)
    annotation_hash = _sha256_file(annotation_path)
    if (
        evidence["coordinates"].get("annotation_manifest_sha256") != annotation_hash
        or evidence["negatives"].get("annotation_manifest_sha256") != annotation_hash
    ):
        raise DetectionCohortError("ANNOTATION_EVIDENCE_SOURCE_HASH_BINDING_MISMATCH")
    label_map = _validate_label_map(imported.get("label_map"))
    entries = imported.get("images")
    if not isinstance(entries, list) or not entries:
        raise DetectionCohortError("COHORT_IMAGE_ENTRIES_MISSING")

    inventory_by_path = {item["relative_path"]: item for item in inventory["files"]}
    seen_source_uids: set[str] = set()
    seen_paths: set[str] = set()
    seen_content: set[str] = set()
    images: list[dict[str, Any]] = []
    expected_dicom_paths = {
        relative for relative in inventory_by_path
        if PurePosixPath(relative).suffix.lower() in {".dcm", ".dicom", ".ima"}
    }
    if not expected_dicom_paths:
        raise DetectionCohortError("SOURCE_INVENTORY_HAS_NO_DEVELOPMENT_DICOM_IMAGES")
    state_counts = {"POSITIVE": 0, "KNOWN_NEGATIVE": 0, "UNKNOWN": 0}
    patient_groups: set[str] = set()
    for index, item in enumerate(entries):
        if not isinstance(item, dict) or set(item) != _IMAGE_IMPORT_FIELDS:
            raise DetectionCohortError(f"COHORT_IMAGE_ENTRY_FIELDS_INVALID:{index}")
        source_uid = item.get("source_image_uid")
        relative_path = item.get("relative_path")
        if not isinstance(source_uid, str) or not source_uid.strip():
            raise DetectionCohortError(f"COHORT_SOURCE_IMAGE_TOKEN_MISSING:{index}")
        if item.get("source_partition") != "DEVELOPMENT":
            raise DetectionCohortError("SOURCE_TEST_OR_UNDECLARED_PARTITION_CANNOT_ENTER_COHORT")
        if not _safe_relative_path(relative_path):
            raise DetectionCohortError("COHORT_IMAGE_RELATIVE_PATH_UNSAFE")
        if source_uid in seen_source_uids or relative_path in seen_paths:
            raise DetectionCohortError("COHORT_DUPLICATE_SOURCE_IMAGE_OR_PATH")
        seen_source_uids.add(source_uid)
        seen_paths.add(relative_path)
        inventory_item = inventory_by_path.get(relative_path)
        if inventory_item is None:
            raise DetectionCohortError(f"COHORT_IMAGE_NOT_IN_SOURCE_INVENTORY:{index}")
        image_path = root.joinpath(*PurePosixPath(relative_path).parts)
        if image_path.is_symlink() or any(parent.is_symlink() for parent in image_path.parents):
            raise DetectionCohortError("COHORT_IMAGE_SYMLINK_REJECTED")
        try:
            resolved_image = image_path.resolve(strict=True)
            resolved_image.relative_to(root)
        except (OSError, ValueError) as exc:
            raise DetectionCohortError("COHORT_IMAGE_PATH_UNRESOLVED") from exc
        image_digest = _sha256_file(resolved_image)
        if image_digest != inventory_item["sha256"]:
            raise DetectionCohortError("COHORT_IMAGE_HASH_DIFFERS_FROM_SOURCE_INVENTORY")
        intake_entry = intake_by_hash.get(image_digest)
        if intake_entry is None:
            raise DetectionCohortError("COHORT_IMAGE_MISSING_FROM_AIME_INTAKE_MANIFEST")
        patient_token = intake_entry["patient_internal_id"]
        if image_digest in seen_content:
            raise DetectionCohortError("COHORT_DUPLICATE_IMAGE_CONTENT")
        seen_content.add(image_digest)
        try:
            dicom = read_dicom(resolved_image)
        except Exception as exc:
            raise DetectionCohortError(f"COHORT_DICOM_UNREADABLE:{index}") from exc
        if dicom.acquisition_support is not AcquisitionSupport.MAMMOGRAPHY_2D:
            raise DetectionCohortError("COHORT_DICOM_NOT_SUPPORTED_2D_MAMMOGRAPHY")
        if dicom.source_file_sha256 != image_digest:
            raise DetectionCohortError("COHORT_DICOM_SOURCE_HASH_MISMATCH")
        height, width = int(dicom.pixels.shape[0]), int(dicom.pixels.shape[1])
        if height < 1 or width < 1:
            raise DetectionCohortError("COHORT_DICOM_PIXEL_DIMENSIONS_INVALID")
        state = item.get("annotation_state")
        boxes_in = item.get("boxes")
        negative_in = item.get("negative_evidence")
        if state not in {"POSITIVE", "KNOWN_NEGATIVE", "UNKNOWN"} or not isinstance(boxes_in, list):
            raise DetectionCohortError("COHORT_ANNOTATION_STATE_INVALID")
        boxes: list[dict[str, Any]] = []
        for box_index, box in enumerate(boxes_in):
            if not isinstance(box, dict) or set(box) != _BOX_IMPORT_FIELDS:
                raise DetectionCohortError("COHORT_BOX_FIELDS_INVALID")
            category = box.get("category")
            coords = box.get("bbox_xyxy")
            annotation_type = box.get("annotation_type")
            annotation_source = box.get("annotation_source")
            reader_count = box.get("reader_count")
            if category not in label_map:
                raise DetectionCohortError("COHORT_BOX_CATEGORY_NOT_IN_LABEL_MAP")
            if (
                not isinstance(coords, list)
                or len(coords) != 4
                or any(
                    not isinstance(value, (int, float))
                    or isinstance(value, bool)
                    or not np.isfinite(value)
                    for value in coords
                )
            ):
                raise DetectionCohortError("COHORT_BOX_COORDINATES_INVALID")
            x_min, y_min, x_max, y_max = (float(value) for value in coords)
            if not (0 <= x_min < x_max <= width and 0 <= y_min < y_max <= height):
                raise DetectionCohortError("COHORT_BOX_OUT_OF_IMAGE_BOUNDS")
            if not isinstance(annotation_source, str) or not annotation_source.strip():
                raise DetectionCohortError("COHORT_BOX_ANNOTATION_SOURCE_MISSING")
            if annotation_type == "READER_ADJUDICATED_BOX":
                if not isinstance(reader_count, int) or isinstance(reader_count, bool) or reader_count < 1:
                    raise DetectionCohortError("COHORT_BOX_READER_COUNT_INVALID")
            elif annotation_type == "SOURCE_CURATED_BOX":
                if reader_count is not None:
                    raise DetectionCohortError("SOURCE_CURATED_BOX_READER_COUNT_MUST_BE_NULL")
            else:
                raise DetectionCohortError("COHORT_BOX_ANNOTATION_TYPE_UNSUPPORTED")
            boxes.append({
                "category_id": label_map[category],
                "bbox_xyxy": [x_min, y_min, x_max, y_max],
                "annotation_type": annotation_type,
                "annotation_source": annotation_source.strip(),
                "reader_count": reader_count,
            })
        if state == "POSITIVE" and (not boxes or negative_in is not None):
            raise DetectionCohortError("COHORT_POSITIVE_IMAGE_REQUIRES_BOXES")
        if state == "KNOWN_NEGATIVE":
            if boxes or not isinstance(negative_in, dict) or set(negative_in) != _NEGATIVE_IMPORT_FIELDS:
                raise DetectionCohortError("COHORT_KNOWN_NEGATIVE_REQUIRES_EXPLICIT_EVIDENCE")
            if (
                not isinstance(negative_in.get("evidence_type"), str)
                or not negative_in["evidence_type"].strip()
                or not isinstance(negative_in.get("source_reference"), str)
                or not negative_in["source_reference"].strip()
            ):
                raise DetectionCohortError("COHORT_NEGATIVE_EVIDENCE_INVALID")
        if state == "UNKNOWN" and (boxes or negative_in is not None):
            raise DetectionCohortError("COHORT_UNKNOWN_IMAGE_CANNOT_CARRY_LABELS")
        patient_hmac = _patient_hmac(identity_key, dataset_id, patient_token)
        patient_groups.add(patient_hmac)
        image_identity = "\x00".join(("oncoprecision:image:v1", dataset_id, source_uid)).encode("utf-8")
        image_uid = hmac.new(identity_key, image_identity, hashlib.sha256).hexdigest()
        prepared_relative = f"images/{image_digest}.dcm"
        prepared_image = prepared_root / prepared_relative
        prepared_image.parent.mkdir(parents=True, exist_ok=True)
        if prepared_image.exists() or prepared_image.is_symlink():
            raise DetectionCohortError("PREPARED_IMAGE_PATH_ALREADY_EXISTS")
        temporary_prepared = prepared_image.with_name(f".{prepared_image.name}.tmp")
        try:
            with resolved_image.open("rb") as source_stream, temporary_prepared.open("xb") as target_stream:
                shutil.copyfileobj(source_stream, target_stream)
                target_stream.flush()
                os.fsync(target_stream.fileno())
            os.replace(temporary_prepared, prepared_image)
        except Exception:
            temporary_prepared.unlink(missing_ok=True)
            raise
        if _sha256_file(prepared_image) != image_digest:
            raise DetectionCohortError("PREPARED_IMAGE_COPY_HASH_MISMATCH")
        images.append({
            "image_uid": image_uid,
            "patient_group_hmac_sha256": patient_hmac,
            "relative_path": prepared_relative,
            "image_sha256": image_digest,
            "pixel_sha256": _pixel_sha256(dicom.pixels),
            "width": width,
            "height": height,
            "annotation_state": state,
            "boxes": boxes,
            "negative_evidence": (
                {
                    "evidence_type": negative_in["evidence_type"],
                    "evidence_sha256": annotation_hash,
                    "policy_id": evidence["negatives"]["policy_id"],
                }
                if state == "KNOWN_NEGATIVE"
                else None
            ),
        })
        state_counts[state] += 1

    if seen_paths != expected_dicom_paths:
        raise DetectionCohortError("COHORT_IMPORT_MUST_COVER_EVERY_DEVELOPMENT_DICOM_EXACTLY_ONCE")
    if not images or not patient_groups:
        raise DetectionCohortError("COHORT_HAS_NO_IMAGES_OR_VERIFIED_PATIENTS")
    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "dataset_id": dataset_id,
        "dataset_version": dataset_version,
        "source_domain": source_domain,
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "aime_admission_status": "ACCEPTED",
        "rights_status": "ACCEPTED",
        "aime_record_sha256": _sha256_file(record_path),
        "rights_evidence_sha256": evidence_hashes["rights"],
        "deidentification_evidence_sha256": evidence_hashes["deidentification"],
        "source_coverage_evidence_sha256": evidence_hashes["coverage"],
        "source_integrity_status": "VERIFIED",
        "full_cohort_archive_coverage": True,
        "patient_identity_status": "VERIFIED",
        "patient_linkage_evidence_sha256": evidence_hashes["patient"],
        "aime_intake_manifest_sha256": intake_manifest_hash,
        "cohort_import_manifest_sha256": _sha256_file(import_path),
        "coordinate_system": "SOURCE_PIXEL_XYXY",
        "coordinate_semantics_verified": True,
        "coordinate_semantics_evidence_sha256": evidence_hashes["coordinates"],
        "negative_policy_verified": True,
        "negative_policy_evidence_sha256": evidence_hashes["negatives"],
        "source_manifest_sha256": source_manifest_hash,
        "annotation_manifest_sha256": annotation_hash,
        "label_map": label_map,
        "images": images,
    }
    manifest["manifest_sha256"] = canonical_sha256(manifest)
    errors = validate_spatial_manifest_dict(manifest)
    if errors:
        raise DetectionCohortError("CANONICAL_SPATIAL_MANIFEST_INVALID:" + ";".join(errors))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    receipt = {
        "schema_version": "1.0",
        "status": "DETECTION_COHORT_ADMITTED",
        "dataset_id": dataset_id,
        "dataset_version": dataset_version,
        "spatial_manifest_sha256": manifest["manifest_sha256"],
        "source_manifest_sha256": source_manifest_hash,
        "annotation_manifest_sha256": annotation_hash,
        "aime_record_sha256": manifest["aime_record_sha256"],
        "rights_evidence_sha256": evidence_hashes["rights"],
        "deidentification_evidence_sha256": evidence_hashes["deidentification"],
        "source_coverage_evidence_sha256": evidence_hashes["coverage"],
        "patient_linkage_evidence_sha256": evidence_hashes["patient"],
        "aime_intake_manifest_sha256": intake_manifest_hash,
        "cohort_import_manifest_sha256": _sha256_file(import_path),
        "coordinate_semantics_evidence_sha256": evidence_hashes["coordinates"],
        "negative_policy_evidence_sha256": evidence_hashes["negatives"],
        "image_count": len(images),
        "verified_patient_group_count": len(patient_groups),
        "annotation_state_counts": state_counts,
        "sealed_test_included": False,
        "raw_patient_tokens_persisted": False,
        "clinical_use_authorized": False,
    }
    receipt["admission_receipt_sha256"] = canonical_sha256(receipt)
    _atomic_json(output_path, manifest)
    _atomic_json(output_path.with_name(output_path.stem + ".admission-receipt.json"), receipt)
    return {
        "status": "DETECTION_COHORT_ADMITTED",
        "manifest_path": str(output_path),
        "manifest_sha256": manifest["manifest_sha256"],
        "receipt_path": str(output_path.with_name(output_path.stem + ".admission-receipt.json")),
        "image_count": len(images),
        "patient_count": len(patient_groups),
        "annotation_state_counts": state_counts,
        "sealed_test_included": False,
    }


def create_key(path: str | Path) -> Path:
    target = _resolve_path(path, must_exist=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise DetectionCohortError("IDENTITY_KEY_ALREADY_EXISTS") from exc
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(secrets.token_bytes(32))
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prepare and admit research-only detection cohorts.")
    parser.add_argument("--create-key", type=Path, help="Create a protected 32-byte patient HMAC key.")
    parser.add_argument("--create-inventory", action="store_true", help="Hash the extracted dataset tree into a DRAFT inventory.")
    parser.add_argument("--create-import-template", action="store_true", help="Write an editable cohort import template.")
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--dataset-id")
    parser.add_argument("--dataset-version")
    parser.add_argument("--output", type=Path, help="Inventory/template output or canonical spatial manifest output.")
    parser.add_argument("--dataset-record", type=Path)
    parser.add_argument("--cohort-import", type=Path)
    parser.add_argument("--identity-key-file", type=Path)
    parser.add_argument("--prepared-data-root", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.create_key:
            path = create_key(args.create_key)
            print(json.dumps({"status": "IDENTITY_KEY_CREATED", "path": str(path)}, indent=2))
            return 0
        if args.create_inventory:
            if not all((args.data_root, args.dataset_id, args.dataset_version, args.output)):
                parser.error("--create-inventory requires --data-root, --dataset-id, --dataset-version and --output")
            result = create_source_inventory(
                args.data_root, args.output, dataset_id=args.dataset_id, dataset_version=args.dataset_version
            )
            print(json.dumps(result, indent=2))
            return 0
        if args.create_import_template:
            if not all((args.dataset_id, args.dataset_version, args.output)):
                parser.error("--create-import-template requires --dataset-id, --dataset-version and --output")
            path = create_import_template(args.output, dataset_id=args.dataset_id, dataset_version=args.dataset_version)
            print(json.dumps({"status": "IMPORT_TEMPLATE_CREATED", "path": str(path)}, indent=2))
            return 0
        if not all((args.data_root, args.dataset_record, args.cohort_import, args.identity_key_file, args.output, args.prepared_data_root)):
            parser.error("Provide --data-root, --dataset-record, --cohort-import, --identity-key-file, --prepared-data-root and --output.")
        key_path = _resolve_path(args.identity_key_file)
        key = key_path.read_bytes()
        result = build_spatial_detection_manifest(
            data_root=args.data_root,
            dataset_record_path=args.dataset_record,
            cohort_import_path=args.cohort_import,
            identity_key=key,
            output_manifest_path=args.output,
            prepared_data_root=args.prepared_data_root,
        )
        print(json.dumps(result, indent=2))
        return 0
    except (DetectionCohortError, OSError, ValueError) as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}, indent=2))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
