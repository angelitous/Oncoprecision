"""Evidence-gated VinDr-Mammo conversion to the canonical spatial contract.

The adapter never performs patient re-identification and never reads the
source test split. Patient grouping is accepted only from opaque,
non-reversible tokens issued by the source data custodian.
"""
from __future__ import annotations

import csv
from datetime import date
import hashlib
import hmac
import json
import math
import os
from pathlib import Path, PurePosixPath
import shutil
import tempfile
from typing import Any, Mapping

import numpy as np

from oncoprecision.datasets.spatial import (
    canonical_sha256,
    validate_spatial_manifest_dict,
)
from oncoprecision.dicom.reader import AcquisitionSupport, read_dicom
from oncoprecision.governance.contracts import DatasetRecord

DATASET_ID = "vindr-mammo"
DATASET_VERSION = "1.0.0"
BREAST_COLUMNS = {
    "image_id", "study_id", "series_id", "laterality", "view_position",
    "height", "width", "breast_birads", "breast_density", "split",
}
LINKAGE_COLUMNS = {"study_id", "provider_patient_group_token"}
REVIEW_COLUMNS = [
    "image_sha256", "finding_index", "categories", "laterality", "view_position",
    "width", "height", "x_min", "y_min", "x_max", "y_max", "overlay_path",
    "review_status", "reviewer_role", "reviewed_on", "review_note",
]


class VinDrSpatialAdmissionError(ValueError):
    """Raised when source or annotation evidence does not satisfy admission."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path, code: str) -> dict[str, Any]:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise VinDrSpatialAdmissionError("JSON_DUPLICATE_KEY")
            result[key] = value
        return result

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique,
            parse_constant=lambda _: (_ for _ in ()).throw(
                VinDrSpatialAdmissionError("JSON_NONFINITE_VALUE")
            ),
        )
    except VinDrSpatialAdmissionError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise VinDrSpatialAdmissionError(code) from exc
    if not isinstance(value, dict):
        raise VinDrSpatialAdmissionError(code)
    return value


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise VinDrSpatialAdmissionError("OUTPUT_PATH_SYMLINK_REJECTED")
    fd, name = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(dict(payload), stream, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise VinDrSpatialAdmissionError("OUTPUT_PATH_SYMLINK_REJECTED")
    fd, name = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=REVIEW_COLUMNS, extrasaction="raise")
            writer.writeheader()
            writer.writerows(rows)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _read_csv(path: Path, columns: set[str], code: str) -> list[dict[str, str]]:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if (
                not isinstance(reader.fieldnames, list)
                or len(reader.fieldnames) != len(set(reader.fieldnames))
                or set(reader.fieldnames) != columns
            ):
                raise VinDrSpatialAdmissionError(code + "_COLUMNS_INVALID")
            rows = []
            for row in reader:
                if None in row or any(value is None for value in row.values()):
                    raise VinDrSpatialAdmissionError(code + "_ROW_INVALID")
                rows.append({key: str(value).strip() for key, value in row.items()})
            return rows
    except VinDrSpatialAdmissionError:
        raise
    except (OSError, UnicodeError, csv.Error) as exc:
        raise VinDrSpatialAdmissionError(code) from exc


def _external(path: str | Path, *, exists: bool = True) -> Path:
    original = Path(path).expanduser().absolute()
    if original.is_symlink() or any(parent.is_symlink() for parent in original.parents):
        raise VinDrSpatialAdmissionError("INPUT_PATH_SYMLINK_REJECTED")
    try:
        resolved = original.resolve(strict=exists)
    except OSError as exc:
        raise VinDrSpatialAdmissionError("INPUT_PATH_UNRESOLVED") from exc
    repository = Path(__file__).resolve().parents[3]
    try:
        resolved.relative_to(repository)
    except ValueError:
        return resolved
    raise VinDrSpatialAdmissionError("RESEARCH_DATA_AND_EVIDENCE_MUST_REMAIN_OUTSIDE_GIT")


def _key(value: bytes) -> None:
    if not isinstance(value, bytes) or len(value) < 32:
        raise VinDrSpatialAdmissionError("IDENTITY_KEY_MISSING_OR_TOO_SHORT")


def _hmac(key: bytes, domain: str, value: str) -> str:
    return hmac.new(key, (domain + "\x00" + value).encode("utf-8"), hashlib.sha256).hexdigest()


def _date(value: Any, code: str) -> None:
    try:
        date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise VinDrSpatialAdmissionError(code) from exc


def _audit(path: Path) -> dict[str, Any]:
    payload = _read_json(path, "VINDR_AUDIT_UNREADABLE")
    declared = payload.get("audit_manifest_sha256")
    body = {key: value for key, value in payload.items() if key != "audit_manifest_sha256"}
    if declared != canonical_sha256(body):
        raise VinDrSpatialAdmissionError("VINDR_AUDIT_HASH_MISMATCH")
    if (
        payload.get("dataset_id") != DATASET_ID
        or payload.get("dataset_version") != DATASET_VERSION
        or payload.get("aime_admission_status") != "ACCEPTED"
        or payload.get("test_dicom_files_accessed") != 0
        or payload.get("detector_training_eligible") is not False
        or not isinstance(payload.get("images"), list)
        or not payload["images"]
    ):
        raise VinDrSpatialAdmissionError("VINDR_AUDIT_SCOPE_INVALID")
    return payload


def _governance(
    record_path: Path,
    dua_path: Path,
    audit: Mapping[str, Any],
) -> tuple[DatasetRecord, dict[str, Any]]:
    try:
        record = DatasetRecord.from_dict(_read_json(record_path, "DATASET_RECORD_INVALID"))
    except (TypeError, ValueError) as exc:
        raise VinDrSpatialAdmissionError("DATASET_RECORD_INVALID") from exc
    if (
        record.dataset_id != DATASET_ID
        or record.version != DATASET_VERSION
        or record.admission_status.value != "ACCEPTED"
        or record.academic_research_use_gate != "PASS"
        or _sha256_file(record_path) != audit.get("dataset_record_sha256")
    ):
        raise VinDrSpatialAdmissionError("AIME_ADMISSION_OR_RECORD_HASH_INVALID")
    dua = _read_json(dua_path, "DUA_ATTESTATION_INVALID")
    required = {
        "schema_version", "dataset_id", "dataset_version", "access_verified",
        "dua_version", "dua_evidence_reference", "credential_evidence_reference",
        "verified_on", "verified_by_role",
    }
    if set(dua) != required or (
        dua.get("schema_version") != "1.0"
        or dua.get("dataset_id") != DATASET_ID
        or dua.get("dataset_version") != DATASET_VERSION
        or dua.get("access_verified") is not True
        or dua.get("dua_version") != "1.5.0"
        or _sha256_file(dua_path) != audit.get("dua_attestation_sha256")
    ):
        raise VinDrSpatialAdmissionError("DUA_OR_CREDENTIALLED_ACCESS_NOT_VERIFIED")
    for field in ("dua_evidence_reference", "credential_evidence_reference", "verified_by_role"):
        if not isinstance(dua.get(field), str) or not dua[field].strip():
            raise VinDrSpatialAdmissionError("DUA_EVIDENCE_REFERENCE_MISSING")
    _date(dua.get("verified_on"), "DUA_ATTESTATION_DATE_INVALID")
    return record, dua


def _source_index(
    root: Path,
    audit: Mapping[str, Any],
    key: bytes,
) -> tuple[dict[tuple[str, str], tuple[Path, dict[str, str]]], set[str]]:
    csv_path = root / "breast-level_annotations.csv"
    if _sha256_file(csv_path) != audit.get("breast_annotations_sha256"):
        raise VinDrSpatialAdmissionError("BREAST_ANNOTATIONS_CHANGED_AFTER_AUDIT")
    rows = _read_csv(csv_path, BREAST_COLUMNS, "BREAST_ANNOTATIONS")
    indexed: dict[tuple[str, str], tuple[Path, dict[str, str]]] = {}
    studies: set[str] = set()
    for row in rows:
        if row["split"].lower() != "training":
            continue
        study = row["study_id"].lower()
        image = row["image_id"].lower()
        if len(study) != 32 or any(c not in "0123456789abcdef" for c in study):
            raise VinDrSpatialAdmissionError("TRAINING_STUDY_ID_INVALID")
        if len(image) != 32 or any(c not in "0123456789abcdef" for c in image):
            raise VinDrSpatialAdmissionError("TRAINING_IMAGE_ID_INVALID")
        study_hash = _hmac(key, "study", study)
        image_hash = hashlib.sha256(image.encode("ascii")).hexdigest()
        key_pair = (study_hash, image_hash)
        if key_pair in indexed:
            raise VinDrSpatialAdmissionError("TRAINING_IMAGE_DUPLICATE")
        path = root / "images" / study / (image + ".dicom")
        current = root
        for part in PurePosixPath(path.relative_to(root).as_posix()).parts:
            current = current / part
            if current.is_symlink():
                raise VinDrSpatialAdmissionError("TRAINING_DICOM_PATH_SYMLINKED")
        try:
            resolved = path.resolve(strict=True)
            resolved.relative_to(root)
        except (OSError, ValueError) as exc:
            raise VinDrSpatialAdmissionError("TRAINING_DICOM_MISSING_OR_OUTSIDE_ROOT") from exc
        if not resolved.is_file():
            raise VinDrSpatialAdmissionError("TRAINING_DICOM_NOT_FILE")
        indexed[key_pair] = (resolved, row)
        studies.add(study_hash)
    audit_keys = {
        (image.get("study_group_hmac_sha256"), image.get("image_id_sha256"))
        for image in audit["images"]
    }
    if set(indexed) != audit_keys or len(indexed) != len(audit["images"]):
        raise VinDrSpatialAdmissionError("AUDIT_TO_SOURCE_TRAINING_COVERAGE_MISMATCH")
    return indexed, studies


def _token_mapping(
    mapping_path: Path,
    attestation_path: Path,
    *,
    key: bytes,
    studies: set[str],
) -> tuple[dict[str, str], str]:
    rows = _read_csv(mapping_path, {"study_id", "provider_patient_group_token"}, "PATIENT_GROUP_TOKEN_MAP")
    attestation = _read_json(attestation_path, "PATIENT_LINKAGE_ATTESTATION_INVALID")
    required = {
        "schema_version", "dataset_id", "dataset_version", "status", "token_source",
        "token_type", "generated_by_source_custodian", "no_direct_patient_identifiers_shared",
        "no_reidentification_attempted", "researcher_can_reverse_token", "scope",
        "mapping_file_sha256", "training_study_count", "verified_by_role", "verified_on",
        "evidence_reference",
    }
    expected_flags = {
        "generated_by_source_custodian": True,
        "no_direct_patient_identifiers_shared": True,
        "no_reidentification_attempted": True,
        "researcher_can_reverse_token": False,
    }
    if set(attestation) != required or any(attestation.get(k) != v for k, v in expected_flags.items()):
        raise VinDrSpatialAdmissionError("PATIENT_LINKAGE_ATTESTATION_INVALID")
    if (
        attestation.get("schema_version") != "1.0"
        or attestation.get("dataset_id") != DATASET_ID
        or attestation.get("dataset_version") != DATASET_VERSION
        or attestation.get("status") != "APPROVED"
        or attestation.get("token_source") != "SOURCE_DATA_CUSTODIAN"
        or attestation.get("token_type") != "NONREVERSIBLE_PSEUDONYMOUS_PATIENT_GROUP_TOKEN"
        or attestation.get("scope") != "ALL_STUDIES_IN_SOURCE_TRAINING_SPLIT"
        or attestation.get("mapping_file_sha256") != _sha256_file(mapping_path)
        or attestation.get("training_study_count") != len(rows)
        or len(rows) != len(studies)
    ):
        raise VinDrSpatialAdmissionError("PATIENT_LINKAGE_ATTESTATION_SCOPE_OR_HASH_INVALID")
    for field in ("verified_by_role", "evidence_reference"):
        if not isinstance(attestation.get(field), str) or not attestation[field].strip():
            raise VinDrSpatialAdmissionError("PATIENT_LINKAGE_REVIEW_EVIDENCE_MISSING")
    _date(attestation.get("verified_on"), "PATIENT_LINKAGE_DATE_INVALID")
    result: dict[str, str] = {}
    for row in rows:
        study = row["study_id"].lower()
        token = row["provider_patient_group_token"]
        if (
            len(study) != 32
            or any(c not in "0123456789abcdef" for c in study)
            or len(token) < 16
            or len(token) > 128
            or not all(c.isalnum() or c in "_-" for c in token)
            or token.lower() in {"unknown", "none", "null", "patient", "patientid"}
            or token == study
        ):
            raise VinDrSpatialAdmissionError("PROVIDER_PATIENT_GROUP_TOKEN_INVALID")
        study_hash = _hmac(key, "study", study)
        if study_hash in result:
            raise VinDrSpatialAdmissionError("PATIENT_GROUP_MAPPING_DUPLICATE_STUDY")
        result[study_hash] = _hmac(key, "provider-patient-group", token)
    if set(result) != studies:
        raise VinDrSpatialAdmissionError("PATIENT_GROUP_MAPPING_COVERAGE_MISMATCH")
    return result, _sha256_file(attestation_path)


def _coordinate_evidence(
    review_path: Path,
    attestation_path: Path,
    audit: Mapping[str, Any],
) -> tuple[dict[str, Any], str]:
    rows = _read_csv(review_path, set(REVIEW_COLUMNS), "COORDINATE_REVIEW")
    attestation = _read_json(attestation_path, "COORDINATE_SEMANTICS_ATTESTATION_INVALID")
    required = {
        "schema_version", "dataset_id", "dataset_version", "status", "coordinate_system",
        "axis_order", "origin_location", "origin_index", "max_edge_semantics", "review_method",
        "review_csv_sha256", "reviewed_annotation_count", "verified_by_role", "verified_on",
        "evidence_reference",
    }
    if set(attestation) != required or (
        attestation.get("schema_version") != "1.0"
        or attestation.get("dataset_id") != DATASET_ID
        or attestation.get("dataset_version") != DATASET_VERSION
        or attestation.get("status") != "APPROVED"
        or attestation.get("coordinate_system") != "SOURCE_PIXEL_XYXY"
        or attestation.get("axis_order") != "XY"
        or attestation.get("origin_location") != "TOP_LEFT"
        or attestation.get("origin_index") not in {"ZERO_BASED", "ONE_BASED"}
        or attestation.get("max_edge_semantics") not in {"EXCLUSIVE_EDGE", "INCLUSIVE_PIXEL_INDEX"}
        or attestation.get("review_method") != "ORIGINAL_RESOLUTION_OVERLAY_REVIEW"
        or attestation.get("review_csv_sha256") != _sha256_file(review_path)
        or attestation.get("reviewed_annotation_count") != len(rows)
    ):
        raise VinDrSpatialAdmissionError("COORDINATE_SEMANTICS_ATTESTATION_INVALID")
    for field in ("verified_by_role", "evidence_reference"):
        if not isinstance(attestation.get(field), str) or not attestation[field].strip():
            raise VinDrSpatialAdmissionError("COORDINATE_REVIEW_EVIDENCE_MISSING")
    _date(attestation.get("verified_on"), "COORDINATE_REVIEW_DATE_INVALID")
    audited = {item["image_sha256"]: item for item in audit["images"]}
    total = sum(len(image.get("findings", [])) for image in audit["images"])
    minimum = min(30, total)
    if len(rows) < minimum:
        raise VinDrSpatialAdmissionError("COORDINATE_REVIEW_SAMPLE_TOO_SMALL")
    seen: set[tuple[str, int]] = set()
    for row in rows:
        if row["review_status"] != "PASS" or not row["reviewer_role"].strip():
            raise VinDrSpatialAdmissionError("COORDINATE_REVIEW_PENDING_OR_FAILED")
        _date(row["reviewed_on"], "COORDINATE_REVIEW_ROW_DATE_INVALID")
        try:
            index = int(row["finding_index"])
            image = audited[row["image_sha256"]]
            finding = image["findings"][index]
            coordinates = [float(row[field]) for field in ("x_min", "y_min", "x_max", "y_max")]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise VinDrSpatialAdmissionError("COORDINATE_REVIEW_ROW_INVALID") from exc
        if (row["image_sha256"], index) in seen:
            raise VinDrSpatialAdmissionError("COORDINATE_REVIEW_DUPLICATE_FINDING")
        seen.add((row["image_sha256"], index))
        if (
            coordinates != [float(x) for x in finding["box_xyxy"]]
            or row["categories"] != "|".join(finding["categories"])
            or row["laterality"] != image["laterality"]
            or row["view_position"] != image["view_position"]
            or int(row["width"]) != image["width"]
            or int(row["height"]) != image["height"]
        ):
            raise VinDrSpatialAdmissionError("COORDINATE_REVIEW_SOURCE_REFERENCE_MISMATCH")
    return attestation, _sha256_file(attestation_path)


def _negative_policy(path: Path) -> tuple[dict[str, Any], str]:
    policy = _read_json(path, "NEGATIVE_POLICY_ATTESTATION_INVALID")
    required = {
        "schema_version", "dataset_id", "dataset_version", "status", "policy_id",
        "known_negative_rule", "birads_1_without_finding_box_is_negative",
        "birads_2_without_finding_box_is_unknown",
        "birads_3_4_5_without_finding_box_is_unknown", "missing_box_is_not_globally_negative",
        "approved_by_role", "approved_on", "evidence_reference",
    }
    if set(policy) != required or (
        policy.get("schema_version") != "1.0"
        or policy.get("dataset_id") != DATASET_ID
        or policy.get("dataset_version") != DATASET_VERSION
        or policy.get("status") != "APPROVED"
        or policy.get("known_negative_rule") != "BREAST_BIRADS_1_AND_NO_FINDING_ROWS_ONLY"
        or policy.get("birads_1_without_finding_box_is_negative") is not True
        or policy.get("birads_2_without_finding_box_is_unknown") is not True
        or policy.get("birads_3_4_5_without_finding_box_is_unknown") is not True
        or policy.get("missing_box_is_not_globally_negative") is not True
    ):
        raise VinDrSpatialAdmissionError("NEGATIVE_POLICY_ATTESTATION_INVALID")
    for field in ("policy_id", "approved_by_role", "evidence_reference"):
        if not isinstance(policy.get(field), str) or not policy[field].strip():
            raise VinDrSpatialAdmissionError("NEGATIVE_POLICY_REVIEW_EVIDENCE_MISSING")
    _date(policy.get("approved_on"), "NEGATIVE_POLICY_DATE_INVALID")
    return policy, _sha256_file(path)


def _transform_box(
    box: list[float],
    *,
    origin_index: str,
    edge: str,
    width: int,
    height: int,
) -> list[float]:
    offset = 0.0 if origin_index == "ZERO_BASED" else 1.0
    upper_adjustment = 1.0 if edge == "INCLUSIVE_PIXEL_INDEX" else 0.0
    x1, y1, x2, y2 = (float(value) for value in box)
    result = [x1 - offset, y1 - offset, x2 - offset + upper_adjustment, y2 - offset + upper_adjustment]
    if not (0 <= result[0] < result[2] <= width and 0 <= result[1] < result[3] <= height):
        raise VinDrSpatialAdmissionError("COORDINATE_TRANSFORM_OUT_OF_BOUNDS")
    return result


def prepare_coordinate_review(
    *,
    data_root: str | Path,
    audit_manifest_path: str | Path,
    output_dir: str | Path,
    identity_key: bytes,
    max_samples: int = 60,
) -> dict[str, Any]:
    """Generate original-resolution box overlays for independent coordinate review."""
    _key(identity_key)
    root = _external(data_root)
    audit = _audit(_external(audit_manifest_path))
    output = _external(output_dir, exists=False)
    source_index, _ = _source_index(root, audit, identity_key)
    if not isinstance(max_samples, int) or isinstance(max_samples, bool) or max_samples < 1:
        raise VinDrSpatialAdmissionError("COORDINATE_REVIEW_SAMPLE_COUNT_INVALID")
    samples = [
        (image, index, finding)
        for image in audit["images"]
        for index, finding in enumerate(image.get("findings", []))
    ]
    if not samples:
        raise VinDrSpatialAdmissionError("NO_SPATIAL_FINDINGS_TO_REVIEW")
    # Deterministic spread across classes/views; one review row per finding.
    buckets: dict[tuple[str, str], list[tuple[dict[str, Any], int, dict[str, Any]]]] = {}
    for sample in samples:
        image, _, finding = sample
        for category in finding["categories"]:
            buckets.setdefault((category, image["view_position"]), []).append(sample)
    for values in buckets.values():
        values.sort(key=lambda item: (item[0]["image_sha256"], item[1]))
    strata = sorted(buckets)
    if max_samples < len(strata):
        raise VinDrSpatialAdmissionError("COORDINATE_REVIEW_SAMPLE_COUNT_BELOW_STRATA")
    selected: list[tuple[dict[str, Any], int, dict[str, Any]]] = []
    cursor = {key: 0 for key in strata}
    while len(selected) < min(max_samples, len(samples)):
        progressed = False
        for stratum in strata:
            position = cursor[stratum]
            group = buckets[stratum]
            if position < len(group) and len(selected) < max_samples:
                candidate = group[position]
                if candidate not in selected:
                    selected.append(candidate)
                cursor[stratum] += 1
                progressed = True
        if not progressed:
            break
    minimum = min(30, len(samples))
    if len(selected) < minimum:
        raise VinDrSpatialAdmissionError("COORDINATE_REVIEW_SAMPLE_TOO_SMALL")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise VinDrSpatialAdmissionError("OUTPUT_DIRECTORY_MUST_BE_NEW_OR_EMPTY")
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        raise VinDrSpatialAdmissionError('Install overlays dependency with: pip install -e ".[data]"') from exc
    output.mkdir(parents=True, exist_ok=True)
    overlays = output / "overlays"
    overlays.mkdir()
    cached: dict[str, str] = {}
    rows: list[dict[str, Any]] = []
    for image_record, finding_index, finding in selected:
        digest = image_record["image_sha256"]
        if digest not in cached:
            key_pair = (image_record["study_group_hmac_sha256"], image_record["image_id_sha256"])
            source_path = source_index[key_pair][0]
            dicom = read_dicom(source_path)
            if dicom.acquisition_support is not AcquisitionSupport.MAMMOGRAPHY_2D or dicom.source_file_sha256 != digest:
                raise VinDrSpatialAdmissionError("COORDINATE_REVIEW_DICOM_INVALID")
            pixels = np.asarray(dicom.pixels)
            valid = np.isfinite(pixels)
            padding = dicom.metadata.pixel_padding_value
            if padding is not None:
                limit = dicom.metadata.pixel_padding_range_limit
                lo, hi = sorted((padding, padding if limit is None else limit))
                valid &= ~((pixels >= lo) & (pixels <= hi))
            if not valid.any():
                raise VinDrSpatialAdmissionError("COORDINATE_REVIEW_NO_VALID_PIXELS")
            low, high = np.percentile(pixels[valid].astype(np.float64), [0.5, 99.5])
            if not math.isfinite(float(low)) or not math.isfinite(float(high)) or high <= low:
                raise VinDrSpatialAdmissionError("COORDINATE_REVIEW_INTENSITY_INVALID")
            normalized = np.zeros(pixels.shape, dtype=np.float32)
            normalized[valid] = np.clip((pixels[valid] - low) / (high - low), 0, 1)
            if dicom.metadata.photometric_interpretation == "MONOCHROME1":
                normalized[valid] = 1 - normalized[valid]
            render = Image.fromarray(np.rint(normalized * 255).astype(np.uint8)).convert("RGB")
            draw = ImageDraw.Draw(render)
            for box in image_record["findings"]:
                draw.rectangle(tuple(float(v) for v in box["box_xyxy"]), outline=(255, 32, 32), width=max(2, render.width // 1200 + 1))
            overlay_path = overlays / (digest[:24] + ".png")
            render.save(overlay_path, format="PNG", optimize=True)
            cached[digest] = str(Path("overlays") / overlay_path.name)
        x1, y1, x2, y2 = finding["box_xyxy"]
        rows.append({
            "image_sha256": digest,
            "finding_index": finding_index,
            "categories": "|".join(finding["categories"]),
            "laterality": image_record["laterality"],
            "view_position": image_record["view_position"],
            "width": image_record["width"],
            "height": image_record["height"],
            "x_min": x1, "y_min": y1, "x_max": x2, "y_max": y2,
            "overlay_path": cached[digest],
            "review_status": "PENDING",
            "reviewer_role": "",
            "reviewed_on": "",
            "review_note": "",
        })
    review_path = output / "coordinate-review.local.csv"
    _write_csv(review_path, rows)
    package = {
        "schema_version": "1.0",
        "dataset_id": DATASET_ID,
        "dataset_version": DATASET_VERSION,
        "audit_manifest_sha256": audit["audit_manifest_sha256"],
        "review_csv_sha256": _sha256_file(review_path),
        "sample_count": len(rows),
        "minimum_required_sample_count": minimum,
        "overlay_count": len(cached),
        "status": "REVIEW_REQUIRED",
        "limitations": [
            "Every sampled box must be reviewed against the original-resolution image.",
            "The image overlays are restricted local research data; never commit or share them outside the DUA scope.",
            "Coordinate origin and maximum-edge semantics remain unapproved until the separate attestation is completed.",
        ],
    }
    package["package_sha256"] = canonical_sha256(package)
    _write_json(output / "coordinate-review-package.local.json", package)
    return {
        "status": "COORDINATE_REVIEW_PACKAGE_CREATED",
        "sample_count": len(rows),
        "minimum_required_sample_count": minimum,
        "overlay_count": len(cached),
        "review_csv": str(review_path),
        "package_sha256": package["package_sha256"],
    }


def build_canonical_manifest(
    *,
    data_root: str | Path,
    audit_manifest_path: str | Path,
    dataset_record_path: str | Path,
    dua_attestation_path: str | Path,
    patient_group_tokens_path: str | Path,
    patient_linkage_attestation_path: str | Path,
    coordinate_review_csv_path: str | Path,
    coordinate_semantics_attestation_path: str | Path,
    negative_policy_attestation_path: str | Path,
    output_root: str | Path,
    identity_key: bytes,
    materialize_mode: str = "hardlink",
) -> dict[str, Any]:
    """Build the canonical train-only manifest after independent evidence approval."""
    _key(identity_key)
    if materialize_mode not in {"hardlink", "copy"}:
        raise VinDrSpatialAdmissionError("MATERIALIZE_MODE_INVALID")
    root = _external(data_root)
    audit_path = _external(audit_manifest_path)
    record_path = _external(dataset_record_path)
    dua_path = _external(dua_attestation_path)
    token_path = _external(patient_group_tokens_path)
    linkage_path = _external(patient_linkage_attestation_path)
    review_path = _external(coordinate_review_csv_path)
    coordinate_path = _external(coordinate_semantics_attestation_path)
    negative_path = _external(negative_policy_attestation_path)
    destination = _external(output_root, exists=False)
    if root == destination or root in destination.parents or destination in root.parents:
        raise VinDrSpatialAdmissionError("CANONICAL_OUTPUT_MUST_BE_SEPARATE_FROM_SOURCE")
    if destination.exists():
        raise VinDrSpatialAdmissionError("CANONICAL_OUTPUT_DIRECTORY_MUST_NOT_ALREADY_EXIST")
    audit = _audit(audit_path)
    record, _ = _governance(record_path, dua_path, audit)
    source_index, study_hashes = _source_index(root, audit, identity_key)
    groups, linkage_hash = _token_mapping(token_path, linkage_path, key=identity_key, studies=study_hashes)
    coordinate, coordinate_hash = _coordinate_evidence(review_path, coordinate_path, audit)
    negative, negative_hash = _negative_policy(negative_path)
    findings_csv = root / "finding_annotations.csv"
    if _sha256_file(findings_csv) != audit.get("finding_annotations_sha256"):
        raise VinDrSpatialAdmissionError("FINDING_ANNOTATIONS_CHANGED_AFTER_AUDIT")
    labels = sorted({
        category
        for image in audit["images"]
        for finding in image.get("findings", [])
        for category in finding.get("categories", [])
    })
    if not labels:
        raise VinDrSpatialAdmissionError("SPATIAL_LABEL_MAP_EMPTY")
    label_map = {name: index for index, name in enumerate(labels, 1)}
    destination.mkdir(parents=True, exist_ok=True)
    canonical_images = destination / "images"
    canonical_images.mkdir()
    records: list[dict[str, Any]] = []
    try:
        for source_record in sorted(audit["images"], key=lambda item: item["image_sha256"]):
            source_key = (
                source_record["study_group_hmac_sha256"],
                source_record["image_id_sha256"],
            )
            source_path, _ = source_index[source_key]
            patient_hash = groups.get(source_record["study_group_hmac_sha256"])
            if patient_hash is None:
                raise VinDrSpatialAdmissionError("PATIENT_GROUP_FOR_STUDY_MISSING")
            digest = source_record["image_sha256"]
            dicom = read_dicom(source_path)
            if dicom.acquisition_support is not AcquisitionSupport.MAMMOGRAPHY_2D:
                raise VinDrSpatialAdmissionError("SOURCE_DICOM_ACQUISITION_UNSUPPORTED")
            if dicom.source_file_sha256 != digest:
                raise VinDrSpatialAdmissionError("SOURCE_DICOM_HASH_CHANGED")
            if (
                dicom.metadata.columns != source_record["width"]
                or dicom.metadata.rows != source_record["height"]
                or dicom.metadata.laterality != source_record["laterality"]
                or dicom.metadata.view_position != source_record["view_position"]
            ):
                raise VinDrSpatialAdmissionError("SOURCE_DICOM_METADATA_CHANGED")
            pixel_hash = hashlib.sha256(
                np.ascontiguousarray(dicom.pixels).tobytes(order="C")
            ).hexdigest()
            relative = f"images/{digest[:2]}/{digest}.dicom"
            target = destination.joinpath(*PurePosixPath(relative).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() or target.is_symlink():
                raise VinDrSpatialAdmissionError("CANONICAL_IMAGE_TARGET_EXISTS")
            try:
                if materialize_mode == "hardlink":
                    os.link(source_path, target)
                else:
                    shutil.copyfile(source_path, target)
            except OSError as exc:
                raise VinDrSpatialAdmissionError("MATERIALIZATION_FAILED_USE_COPY_MODE_IF_CROSS_VOLUME") from exc
            if _sha256_file(target) != digest:
                raise VinDrSpatialAdmissionError("CANONICAL_IMAGE_HASH_MISMATCH")
            boxes: list[dict[str, Any]] = []
            for finding in source_record.get("findings", []):
                transformed = _transform_box(
                    finding["box_xyxy"],
                    origin_index=coordinate["origin_index"],
                    edge=coordinate["max_edge_semantics"],
                    width=source_record["width"],
                    height=source_record["height"],
                )
                for category in finding["categories"]:
                    boxes.append({
                        "category_id": label_map[category],
                        "bbox_xyxy": transformed,
                        "annotation_type": "READER_ADJUDICATED_BOX",
                        "annotation_source": "VinDr-Mammo v1.0.0 reader reference",
                        "reader_count": None,
                    })
            if boxes:
                state = "POSITIVE"
                negative_evidence = None
            elif source_record["breast_birads"] == "1":
                state = "KNOWN_NEGATIVE"
                negative_evidence = {
                    "evidence_type": "BREAST_BIRADS_1_NO_FINDING_ROWS",
                    "evidence_sha256": negative_hash,
                    "policy_id": negative["policy_id"],
                }
            else:
                state = "UNKNOWN"
                negative_evidence = None
            records.append({
                "image_uid": canonical_sha256({"dataset": DATASET_ID, "version": DATASET_VERSION, "image_sha256": digest}),
                "patient_group_hmac_sha256": patient_hash,
                "relative_path": relative,
                "image_sha256": digest,
                "pixel_sha256": pixel_hash,
                "width": int(source_record["width"]),
                "height": int(source_record["height"]),
                "annotation_state": state,
                "boxes": boxes,
                "negative_evidence": negative_evidence,
            })
        source_manifest_hash = canonical_sha256({
            "dataset_id": DATASET_ID,
            "dataset_version": DATASET_VERSION,
            "training_breast_csv_sha256": audit["breast_annotations_sha256"],
            "images": [
                {key: item[key] for key in ("image_sha256", "pixel_sha256", "patient_group_hmac_sha256", "width", "height")}
                for item in records
            ],
            "scope": "SOURCE_TRAINING_SPLIT_ONLY",
        })
        annotation_manifest_hash = canonical_sha256({
            "finding_csv_sha256": audit["finding_annotations_sha256"],
            "negative_policy_sha256": negative_hash,
            "images": [
                {key: item[key] for key in ("image_sha256", "annotation_state", "boxes", "negative_evidence")}
                for item in records
            ],
        })
        manifest: dict[str, Any] = {
            "schema_version": "1.0",
            "dataset_id": DATASET_ID,
            "dataset_version": DATASET_VERSION,
            "source_domain": "PHYSIONET_VINDR_MAMMO",
            "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
            "aime_admission_status": record.admission_status.value,
            "rights_status": "ACCEPTED",
            "aime_record_sha256": _sha256_file(record_path),
            "rights_evidence_sha256": _sha256_file(dua_path),
            "source_integrity_status": "VERIFIED",
            "full_cohort_archive_coverage": True,
            "patient_identity_status": "VERIFIED",
            "patient_linkage_evidence_sha256": canonical_sha256({
                "mapping_sha256": _sha256_file(token_path),
                "attestation_sha256": linkage_hash,
            }),
            "coordinate_system": "SOURCE_PIXEL_XYXY",
            "coordinate_semantics_verified": True,
            "coordinate_semantics_evidence_sha256": coordinate_hash,
            "negative_policy_verified": True,
            "negative_policy_evidence_sha256": negative_hash,
            "source_manifest_sha256": source_manifest_hash,
            "annotation_manifest_sha256": annotation_manifest_hash,
            "label_map": label_map,
            "images": records,
        }
        manifest["manifest_sha256"] = canonical_sha256(manifest)
        errors = validate_spatial_manifest_dict(manifest)
        if errors:
            raise VinDrSpatialAdmissionError("CANONICAL_SPATIAL_MANIFEST_INVALID:" + ";".join(errors))
        manifest_path = destination / "spatial-manifest.json"
        _write_json(manifest_path, manifest)
        states = {
            state: sum(item["annotation_state"] == state for item in records)
            for state in ("POSITIVE", "KNOWN_NEGATIVE", "UNKNOWN")
        }
        return {
            "status": "CANONICAL_SPATIAL_COHORT_ADMITTED",
            "dataset_id": DATASET_ID,
            "manifest_path": str(manifest_path),
            "manifest_sha256": manifest["manifest_sha256"],
            "training_image_count": len(records),
            "patient_group_count": len({item["patient_group_hmac_sha256"] for item in records}),
            "annotation_state_counts": states,
            "source_test_images_opened": 0,
            "source_test_annotations_parsed": False,
            "materialize_mode": materialize_mode,
        }
    except Exception:
        shutil.rmtree(destination, ignore_errors=True)
        raise
