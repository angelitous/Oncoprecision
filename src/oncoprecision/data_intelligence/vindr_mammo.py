from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from oncoprecision.image_intelligence.models import ImageFrame

from .security import default_data_root, ensure_private_data_root

SLUG = "vindr-mammo"
VERSION = "1.0.0"
DOI = "10.13026/br2v-7517"
LICENSE = "PhysioNet Restricted Health Data License 1.5.0"

BREAST_FILE = "breast-level_annotations.csv"
FINDING_FILE = "finding_annotations.csv"
METADATA_FILE = "metadata.csv"

BREAST_COLUMNS = {
    "study_id", "series_id", "image_id", "laterality", "view_position",
    "height", "width", "breast_birads", "breast_density", "split",
}
FINDING_COLUMNS = {
    "image_id", "study_id", "series_id", "laterality",
    "height", "width", "breast_birads", "breast_density", "finding_categories",
    "finding_birads", "xmin", "ymin", "xmax", "ymax", "split",
}


@dataclass(frozen=True)
class VindrAuditReport:
    dataset: str
    version: str
    status: str
    studies: int
    images_annotated: int
    findings: int
    training_studies: int
    test_studies: int
    dicom_files: int
    missing_dicom_files: int
    orphan_dicom_files: int
    duplicate_image_ids: int
    invalid_breast_rows: int
    invalid_finding_rows: int
    cross_split_studies: int
    non_four_view_studies: int
    metadata_rows: int
    issues: tuple[str, ...]
    source_files: dict[str, dict[str, object]]
    created_utc: str
    split_unit: str
    patient_level_split_verified: bool


@dataclass(frozen=True)
class VindrFinding:
    categories: tuple[str, ...]
    birads: str
    bbox_xyxy: tuple[float, float, float, float]


@dataclass(frozen=True)
class VindrImageRecord:
    study_id: str
    image_id: str
    dicom_path: Path
    laterality: str
    view_position: str
    height: int
    width: int
    breast_birads: str
    breast_density: str
    split: str
    findings: tuple[VindrFinding, ...] = ()

    @property
    def task_targets(self) -> dict[str, object]:
        return {
            "source_dataset": SLUG,
            "source_version": VERSION,
            "grouping_key": self.study_id,
            "grouping_unit": "STUDY_EXAM_NOT_VERIFIED_PATIENT",
            "split": self.split,
            "breast_assessment": {
                "birads": self.breast_birads,
                "density": self.breast_density,
            },
            "detection": {
                "boxes_xyxy_pixels": [
                    {
                        "categories": list(item.categories),
                        "finding_birads": item.birads,
                        "bbox_xyxy": list(item.bbox_xyxy),
                    }
                    for item in self.findings
                ],
                "finding_identity_across_views": "NOT_PROVIDED_BY_SOURCE",
            },
            "segmentation": {
                "pixel_masks_available": False,
                "reason": "Source provides finding bounding boxes, not pixel-level masks.",
            },
            "physics_qa": {
                "phantom_measurements_available": False,
                "reason": "Clinical mammography exams are not phantom acquisitions.",
            },
        }


@dataclass(frozen=True)
class VindrLoadedSample:
    record: VindrImageRecord
    frame: ImageFrame
    inspection: object | None
    metadata_consistency_warnings: tuple[str, ...]


def dataset_dir(data_root: str | Path | None = None) -> Path:
    root = ensure_private_data_root(data_root or default_data_root())
    # The official PhysioNet CLI saves to output_dir/<slug>-<version>.
    return root / f"{SLUG}-{VERSION}"


def _read_header(path: Path) -> tuple[list[str], int]:
    if not path.is_file():
        raise FileNotFoundError(f"Required VinDr-Mammo file is missing: {path.name}")
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        try:
            header = next(reader)
        except StopIteration as exc:
            raise ValueError(f"{path.name} is empty") from exc
        return [name.strip() for name in header], sum(1 for _ in reader)


def _hash_file(path: Path) -> dict[str, object]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(4 * 1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return {"size_bytes": size, "sha256": digest.hexdigest()}


def _iter_csv(path: Path) -> Iterator[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def _int(row: dict[str, str], key: str) -> int:
    try:
        value = int(float(row[key]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(key) from exc
    if value <= 0:
        raise ValueError(key)
    return value


def _float(row: dict[str, str], key: str) -> float:
    try:
        return float(row[key])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(key) from exc


def _parse_categories(value: str) -> tuple[str, ...]:
    try:
        parsed = json.loads(value)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError("finding_categories") from exc
    if not isinstance(parsed, list) or not all(isinstance(item, str) for item in parsed):
        raise ValueError("finding_categories")
    return tuple(parsed)


def audit_vindr_mammo(
    data_root: str | Path | None = None,
    *,
    require_images: bool = True,
    create_manifest: bool = True,
) -> VindrAuditReport:
    """Validate the original VinDr-Mammo layout without modifying its CSVs or DICOM files.

    Identifiers and raw metadata values remain local and are never included in the report.
    """
    folder = dataset_dir(data_root)
    breast_path = folder / BREAST_FILE
    finding_path = folder / FINDING_FILE
    headers: dict[str, list[str]] = {}
    row_counts: dict[str, int] = {}
    source_hashes: dict[str, dict[str, object]] = {}
    for name in (BREAST_FILE, FINDING_FILE, METADATA_FILE):
        path = folder / name
        header, count = _read_header(path)
        headers[name] = header
        row_counts[name] = count
        source_hashes[name] = _hash_file(path)

    missing_columns: list[str] = []
    for name, required in ((BREAST_FILE, BREAST_COLUMNS), (FINDING_FILE, FINDING_COLUMNS)):
        missing_columns.extend(
            f"{name}: missing column {column}" for column in sorted(required - set(headers[name]))
        )
    if not ({"view_position", "view_positition"} & set(headers[FINDING_FILE])):
        missing_columns.append(
            f"{FINDING_FILE}: missing column view_position (or provider typo view_positition)"
        )
    if missing_columns:
        raise ValueError("VinDr-Mammo schema mismatch: " + "; ".join(missing_columns))

    if not headers[METADATA_FILE]:
        raise ValueError("metadata.csv has no header")
    if row_counts[METADATA_FILE] == 0:
        raise ValueError("metadata.csv contains no data rows")

    split_by_study: dict[str, set[str]] = defaultdict(set)
    study_views: dict[str, Counter[str]] = defaultdict(Counter)
    image_ids: set[str] = set()
    breast_rows: dict[str, dict[str, str]] = {}
    invalid_breast_rows = 0
    duplicate_image_ids = 0

    for row in _iter_csv(breast_path):
        try:
            study_id = row["study_id"].strip()
            image_id = row["image_id"].strip()
            laterality = row["laterality"].strip().upper()
            view = row["view_position"].strip().upper()
            split = row["split"].strip().lower()
            _int(row, "height")
            _int(row, "width")
            if not study_id or not image_id:
                raise ValueError("identifier")
            if laterality not in {"L", "R"} or view not in {"CC", "MLO"}:
                raise ValueError("anatomical_projection")
            if split not in {"training", "test"}:
                raise ValueError("split")
            if image_id in image_ids:
                duplicate_image_ids += 1
                invalid_breast_rows += 1
                continue
            image_ids.add(image_id)
            split_by_study[study_id].add(split)
            study_views[study_id][f"{laterality}_{view}"] += 1
            breast_rows[image_id] = row
        except (KeyError, ValueError):
            invalid_breast_rows += 1

    split_counts: Counter[str] = Counter()
    cross_split_studies = 0
    non_four_view_studies = 0
    for study_id, splits in split_by_study.items():
        if len(splits) != 1:
            cross_split_studies += 1
            continue
        split_counts[next(iter(splits))] += 1
        if sum(study_views[study_id].values()) != 4 or any(
            study_views[study_id][key] != 1
            for key in ("L_CC", "R_CC", "L_MLO", "R_MLO")
        ):
            non_four_view_studies += 1

    invalid_finding_rows = 0
    issues: list[str] = []
    for row in _iter_csv(finding_path):
        try:
            image_id = row["image_id"].strip()
            image = breast_rows.get(image_id)
            if image is None:
                raise ValueError("unmatched_image_id")
            if row["study_id"].strip() != image["study_id"].strip():
                raise ValueError("study_join")
            finding_view = row.get("view_position") or row.get("view_positition") or ""
            if finding_view.strip().lower() != image["view_position"].strip().lower():
                raise ValueError("annotation_view_join")
            for field in ("series_id", "laterality", "height", "width", "split"):
                if row[field].strip().lower() != image[field].strip().lower():
                    raise ValueError("annotation_join")
            height, width = int(image["height"]), int(image["width"])
            xmin, ymin, xmax, ymax = (
                _float(row, "xmin"), _float(row, "ymin"),
                _float(row, "xmax"), _float(row, "ymax"),
            )
            if not (0 <= xmin < xmax <= width and 0 <= ymin < ymax <= height):
                raise ValueError("bbox_bounds")
            _parse_categories(row["finding_categories"])
        except (KeyError, TypeError, ValueError):
            invalid_finding_rows += 1

    dicom_files = 0
    missing_dicom_files = 0
    orphan_dicom_files = 0
    if require_images:
        images_dir = folder / "images"
        if not images_dir.is_dir():
            raise FileNotFoundError("VinDr-Mammo images/ directory is missing")
        dicom_index: dict[tuple[str, str], Path] = {}
        for path in images_dir.glob("*/*.dicom"):
            dicom_files += 1
            dicom_index[(path.parent.name, path.stem)] = path
        for row in breast_rows.values():
            key = (row["study_id"].strip(), row["image_id"].strip())
            if key not in dicom_index:
                missing_dicom_files += 1
        expected_keys = {
            (row["study_id"].strip(), row["image_id"].strip()) for row in breast_rows.values()
        }
        orphan_dicom_files = len(set(dicom_index) - expected_keys)

    if invalid_breast_rows:
        issues.append("BREAST_LEVEL_ROWS_INVALID_OR_DUPLICATED")
    if duplicate_image_ids:
        issues.append("DUPLICATE_IMAGE_IDS")
    if invalid_finding_rows:
        issues.append("FINDING_ROWS_INVALID_OR_UNMATCHED")
    if cross_split_studies:
        issues.append("STUDIES_CROSS_SPLIT")
    if non_four_view_studies:
        issues.append("STUDIES_WITH_NON_CANONICAL_VIEW_COUNT")
    if require_images and missing_dicom_files:
        issues.append("ANNOTATED_IMAGES_MISSING_DICOM")
    if require_images and orphan_dicom_files:
        issues.append("DICOM_FILES_WITHOUT_BREAST_ANNOTATION")

    status = "PASS" if not issues else "FAIL"
    report = VindrAuditReport(
        dataset=SLUG,
        version=VERSION,
        status=status,
        studies=len(split_by_study),
        images_annotated=len(breast_rows),
        findings=row_counts[FINDING_FILE] - invalid_finding_rows,
        training_studies=split_counts["training"],
        test_studies=split_counts["test"],
        dicom_files=dicom_files,
        missing_dicom_files=missing_dicom_files,
        orphan_dicom_files=orphan_dicom_files,
        duplicate_image_ids=duplicate_image_ids,
        invalid_breast_rows=invalid_breast_rows,
        invalid_finding_rows=invalid_finding_rows,
        cross_split_studies=cross_split_studies,
        non_four_view_studies=non_four_view_studies,
        metadata_rows=row_counts[METADATA_FILE],
        issues=tuple(issues),
        source_files=source_hashes,
        created_utc=datetime.now(UTC).isoformat(),
        split_unit="STUDY_EXAM",
        patient_level_split_verified=False,
    )

    if create_manifest:
        manifest = {
            "schema_version": "1.0",
            "dataset": SLUG,
            "version": VERSION,
            "doi": DOI,
            "license": LICENSE,
            "source": "PhysioNet",
            "acquired_or_audited_utc": report.created_utc,
            "layout": "images/<study_id>/<image_id>.dicom",
            "split_unit": "STUDY_EXAM",
            "patient_level_split_verified": False,
            "training_permission_or_authorization": "NOT_ASSESSED",
            "source_files": source_hashes,
            "audit": asdict(report) | {"source_files": {}},
            "contains_patient_level_identifiers": False,
            "contains_image_pixels": False,
            "stored_outside_git": True,
        }
        target = folder / "oncoprecision_vindr_manifest.json"
        temporary = target.with_suffix(".json.part")
        temporary.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        temporary.replace(target)

    return report


def iter_vindr_records(
    data_root: str | Path | None = None,
    *,
    split: str | None = None,
) -> Iterator[VindrImageRecord]:
    """Yield one source image with its original breast and finding annotations."""
    folder = dataset_dir(data_root)
    if split is not None and split not in {"training", "test"}:
        raise ValueError("split must be 'training', 'test', or None")

    findings_by_image: dict[str, list[VindrFinding]] = defaultdict(list)
    for row in _iter_csv(folder / FINDING_FILE):
        try:
            image_id = row["image_id"].strip()
            findings_by_image[image_id].append(
                VindrFinding(
                    categories=_parse_categories(row["finding_categories"]),
                    birads=row["finding_birads"].strip(),
                    bbox_xyxy=(
                        _float(row, "xmin"), _float(row, "ymin"),
                        _float(row, "xmax"), _float(row, "ymax"),
                    ),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue

    for row in _iter_csv(folder / BREAST_FILE):
        row_split = row["split"].strip().lower()
        if split and row_split != split:
            continue
        study_id = row["study_id"].strip()
        image_id = row["image_id"].strip()
        yield VindrImageRecord(
            study_id=study_id,
            image_id=image_id,
            dicom_path=folder / "images" / study_id / f"{image_id}.dicom",
            laterality=row["laterality"].strip().upper(),
            view_position=row["view_position"].strip().upper(),
            height=int(row["height"]),
            width=int(row["width"]),
            breast_birads=row["breast_birads"].strip(),
            breast_density=row["breast_density"].strip(),
            split=row_split,
            findings=tuple(findings_by_image.get(image_id, ())),
        )



def load_vindr_sample(
    record: VindrImageRecord,
    *,
    read_policy: object | None = None,
    run_image_inspection: bool = False,
) -> VindrLoadedSample:
    """Decode one VinDr DICOM and join source targets to the central image engine."""
    from oncoprecision.image_intelligence.dicom import DicomReadPolicy, read_dicom

    policy = read_policy if isinstance(read_policy, DicomReadPolicy) else DicomReadPolicy()
    frame = read_dicom(record.dicom_path, policy=policy)
    if frame.pixels.shape != (record.height, record.width):
        raise ValueError("Decoded DICOM matrix does not match VinDr annotation dimensions")

    warnings: list[str] = []
    if frame.metadata.laterality and frame.metadata.laterality.upper() != record.laterality:
        warnings.append("DICOM_LATERALITY_DIFFERS_FROM_SOURCE_ANNOTATION")
    if frame.metadata.view_position and frame.metadata.view_position.upper() != record.view_position:
        warnings.append("DICOM_VIEW_DIFFERS_FROM_SOURCE_ANNOTATION")

    inspection = None
    if run_image_inspection:
        from oncoprecision.image_intelligence.pipeline import inspect_image
        inspection = inspect_image(frame)

    return VindrLoadedSample(
        record=record,
        frame=frame,
        inspection=inspection,
        metadata_consistency_warnings=tuple(warnings),
    )
