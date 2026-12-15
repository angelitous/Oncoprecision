"""Shared safety, provenance and DICOM helpers for source-specific adapters."""
from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Iterable, Mapping

import pydicom


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class SourceAdapterError(ValueError):
    """Stable, non-PHI error codes for source-adapter failures."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def canonical_sha256(value: Any) -> str:
    raw = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_sha256(value: Any) -> bool:
    return isinstance(value, str) and bool(_SHA256_RE.fullmatch(value))


def ensure_external_path(path: str | Path, *, must_exist: bool = True) -> Path:
    candidate = Path(path).expanduser()
    if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
        raise SourceAdapterError("INPUT_PATH_SYMLINK_REJECTED")
    try:
        resolved = candidate.resolve(strict=must_exist)
    except OSError as exc:
        raise SourceAdapterError("INPUT_PATH_MISSING_OR_UNREADABLE") from exc
    repository_root = Path(__file__).resolve().parents[4]
    try:
        resolved.relative_to(repository_root)
    except ValueError:
        return resolved
    raise SourceAdapterError("PATIENT_DATA_MUST_REMAIN_OUTSIDE_GIT")


def normalize_source_relative_path(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise SourceAdapterError("SOURCE_RELATIVE_PATH_INVALID")
    raw = value.strip()
    windows = PureWindowsPath(raw)
    posix = PurePosixPath(raw.replace("\\", "/"))
    if windows.is_absolute() or windows.drive or posix.is_absolute():
        raise SourceAdapterError("SOURCE_ABSOLUTE_PATH_REJECTED")
    if any(part in {"", ".", ".."} for part in posix.parts):
        raise SourceAdapterError("SOURCE_PATH_TRAVERSAL_REJECTED")
    return posix.as_posix()


def resolve_source_file(root: str | Path, relative_path: str) -> Path:
    root_path = Path(root).expanduser().resolve(strict=True)
    normalized = normalize_source_relative_path(relative_path)
    candidate = root_path.joinpath(*PurePosixPath(normalized).parts)
    current = root_path
    for part in PurePosixPath(normalized).parts:
        current = current / part
        if current.is_symlink():
            raise SourceAdapterError("SOURCE_SYMLINK_REJECTED")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root_path)
    except (OSError, ValueError) as exc:
        raise SourceAdapterError("SOURCE_FILE_MISSING_OR_OUTSIDE_ROOT") from exc
    if not resolved.is_file():
        raise SourceAdapterError("SOURCE_PATH_NOT_A_FILE")
    return resolved


def read_dicom_header(path: str | Path) -> dict[str, Any]:
    try:
        dataset = pydicom.dcmread(str(path), stop_before_pixels=True, force=False)
    except Exception as exc:
        raise SourceAdapterError("DICOM_HEADER_UNREADABLE") from exc

    modality = str(getattr(dataset, "Modality", "")).strip().upper()
    if modality != "MG":
        raise SourceAdapterError("DICOM_MODALITY_NOT_MG")
    patient_id = str(getattr(dataset, "PatientID", "")).strip()
    sop_instance_uid = str(getattr(dataset, "SOPInstanceUID", "")).strip()
    if not patient_id or not sop_instance_uid:
        raise SourceAdapterError("DICOM_PATIENT_OR_SOP_ID_MISSING")

    rows = getattr(dataset, "Rows", None)
    columns = getattr(dataset, "Columns", None)
    if (
        not isinstance(rows, int)
        or isinstance(rows, bool)
        or rows < 1
        or not isinstance(columns, int)
        or isinstance(columns, bool)
        or columns < 1
    ):
        raise SourceAdapterError("DICOM_DIMENSIONS_INVALID")

    def numbers(key: str) -> list[float] | None:
        value = getattr(dataset, key, None)
        if value is None:
            return None
        try:
            result = [float(item) for item in value]
        except (TypeError, ValueError, OverflowError):
            return None
        if not result or any(not (-1e12 < item < 1e12) for item in result):
            return None
        return result

    return {
        "patient_id": patient_id,
        "sop_instance_uid": sop_instance_uid,
        "study_instance_uid": str(getattr(dataset, "StudyInstanceUID", "")).strip() or None,
        "series_instance_uid": str(getattr(dataset, "SeriesInstanceUID", "")).strip() or None,
        "modality": modality,
        "rows": int(rows),
        "columns": int(columns),
        "view_position": str(getattr(dataset, "ViewPosition", "")).strip().upper() or None,
        "laterality": (
            str(getattr(dataset, "ImageLaterality", "")).strip().upper()
            or str(getattr(dataset, "Laterality", "")).strip().upper()
            or None
        ),
        "pixel_spacing": numbers("PixelSpacing"),
        "image_position_patient": numbers("ImagePositionPatient"),
        "image_orientation_patient": numbers("ImageOrientationPatient"),
    }


def read_csv_table(path: str | Path) -> tuple[list[str], list[dict[str, str]]]:
    source = ensure_external_path(path)
    try:
        with source.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not reader.fieldnames:
                raise SourceAdapterError("SOURCE_CSV_HEADER_MISSING")
            headers = [str(name or "").strip() for name in reader.fieldnames]
            if any(not item for item in headers) or len(headers) != len(set(headers)):
                raise SourceAdapterError("SOURCE_CSV_DUPLICATE_OR_EMPTY_HEADER")
            rows = []
            for row_number, item in enumerate(reader, start=2):
                if None in item:
                    raise SourceAdapterError("SOURCE_CSV_ROW_HAS_EXTRA_COLUMNS")
                values = {key: (value or "").strip() for key, value in item.items()}
                if not any(values.values()):
                    continue
                values["_source_row_number"] = str(row_number)
                rows.append(values)
    except SourceAdapterError:
        raise
    except (OSError, UnicodeError, csv.Error) as exc:
        raise SourceAdapterError("SOURCE_CSV_UNREADABLE") from exc
    if not rows:
        raise SourceAdapterError("SOURCE_CSV_HAS_NO_DATA_ROWS")
    return headers, rows


def normalized_header_map(headers: Iterable[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for header in headers:
        key = re.sub(r"[^a-z0-9]", "", header.lower())
        if not key or key in result:
            raise SourceAdapterError("SOURCE_CSV_HEADER_NORMALIZATION_COLLISION")
        result[key] = header
    return result


def require_columns(headers: Iterable[str], required: Mapping[str, tuple[str, ...]]) -> dict[str, str]:
    normalized = normalized_header_map(headers)
    result: dict[str, str] = {}
    for canonical, aliases in required.items():
        matched = [normalized[name] for name in aliases if name in normalized]
        if len(matched) != 1:
            raise SourceAdapterError(f"SOURCE_CSV_REQUIRED_COLUMN_INVALID:{canonical}")
        result[canonical] = matched[0]
    return result


def load_cbis_patient_crosswalk(path: str | Path) -> dict[tuple[str, str], str]:
    headers, rows = read_csv_table(path)
    columns = require_columns(
        headers,
        {
            "source_patient_id": ("sourcepatientid", "patientid"),
            "dicom_patient_id": ("dicompatientid",),
            "patient_group_hmac_sha256": (
                "patientgrouphmacsha256",
                "patienthmachash",
            ),
        },
    )
    mapping: dict[tuple[str, str], str] = {}
    source_hashes: dict[str, set[str]] = {}
    dicom_hashes: dict[str, set[str]] = {}
    for row in rows:
        source_id = row[columns["source_patient_id"]]
        dicom_id = row[columns["dicom_patient_id"]]
        patient_hash = row[columns["patient_group_hmac_sha256"]].lower()
        if not source_id or not dicom_id or not is_sha256(patient_hash):
            raise SourceAdapterError("CBIS_PATIENT_CROSSWALK_ROW_INVALID")
        key = (source_id, dicom_id)
        if key in mapping:
            raise SourceAdapterError("CBIS_PATIENT_CROSSWALK_DUPLICATE_PAIR")
        mapping[key] = patient_hash
        source_hashes.setdefault(source_id, set()).add(patient_hash)
        dicom_hashes.setdefault(dicom_id, set()).add(patient_hash)
    if any(len(values) != 1 for values in source_hashes.values()):
        raise SourceAdapterError("CBIS_SOURCE_PATIENT_SPLIT_ACROSS_HMAC_GROUPS")
    if any(len(values) != 1 for values in dicom_hashes.values()):
        raise SourceAdapterError("CBIS_DICOM_PATIENT_LINKS_TO_MULTIPLE_HMAC_GROUPS")
    return mapping


def load_inbreast_patient_crosswalk(path: str | Path) -> dict[str, str]:
    headers, rows = read_csv_table(path)
    columns = require_columns(
        headers,
        {
            "dicom_patient_id": ("dicompatientid", "patientid"),
            "patient_group_hmac_sha256": (
                "patientgrouphmacsha256",
                "patienthmachash",
            ),
        },
    )
    mapping: dict[str, str] = {}
    for row in rows:
        dicom_id = row[columns["dicom_patient_id"]]
        patient_hash = row[columns["patient_group_hmac_sha256"]].lower()
        if not dicom_id or not is_sha256(patient_hash):
            raise SourceAdapterError("INBREAST_PATIENT_CROSSWALK_ROW_INVALID")
        if dicom_id in mapping:
            raise SourceAdapterError("INBREAST_PATIENT_CROSSWALK_DUPLICATE_DICOM_ID")
        mapping[dicom_id] = patient_hash
    return mapping
