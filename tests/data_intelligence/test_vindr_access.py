from __future__ import annotations

import csv
import subprocess
from pathlib import Path

import numpy as np
import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import (
    DigitalMammographyXRayImageStorageForPresentation,
    ExplicitVRLittleEndian,
    generate_uid,
)

from oncoprecision.data_intelligence.physionet import AccessStatus, PhysioNetCLI
from oncoprecision.data_intelligence.security import (
    DataSecurityError,
    ensure_private_data_root,
    repository_root,
)
from oncoprecision.data_intelligence.vindr_mammo import (
    BREAST_FILE,
    FINDING_FILE,
    METADATA_FILE,
    audit_vindr_mammo,
    iter_vindr_records,
    load_vindr_sample,
)
from oncoprecision.image_intelligence.dicom import DicomReadPolicy


def write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def make_vindr_fixture(root: Path, *, cross_split: bool = False, invalid_box: bool = False) -> Path:
    folder = root / "vindr-mammo" / "1.0.0"
    images = folder / "images"
    breast_columns = [
        "study_id", "series_id", "image_id", "laterality", "view_position",
        "height", "width", "breast_birads", "breast_density", "split",
    ]
    findings_columns = [
        "image_id", "study_id", "series_id", "laterality", "view_position",
        "height", "width", "breast_birads", "breast_density", "finding_categories",
        "finding_birads", "xmin", "ymin", "xmax", "ymax", "split",
    ]
    views = [
        ("R", "CC", "synthetic-image-1"),
        ("R", "MLO", "synthetic-image-2"),
        ("L", "CC", "synthetic-image-3"),
        ("L", "MLO", "synthetic-image-4"),
    ]
    breast_rows = []
    for laterality, view, image_id in views:
        split = "test" if cross_split and image_id == "synthetic-image-4" else "training"
        breast_rows.append({
            "study_id": "synthetic-study-001",
            "series_id": f"synthetic-series-{image_id}",
            "image_id": image_id,
            "laterality": laterality,
            "view_position": view,
            "height": 64,
            "width": 72,
            "breast_birads": "BI-RADS 4",
            "breast_density": "C",
            "split": split,
        })
        study_dir = images / "synthetic-study-001"
        study_dir.mkdir(parents=True, exist_ok=True)
        (study_dir / f"{image_id}.dicom").write_bytes(b"SYNTHETIC_DICOM_FIXTURE_NOT_REAL")

    write_csv(folder / BREAST_FILE, breast_columns, breast_rows)
    findings = [{
        "image_id": "synthetic-image-2",
        "study_id": "synthetic-study-001",
        "series_id": "synthetic-series-synthetic-image-2",
        "laterality": "R",
        "view_position": "MLO",
        "height": 64,
        "width": 72,
        "breast_birads": "BI-RADS 4",
        "breast_density": "C",
        "finding_categories": '["Mass"]',
        "finding_birads": "BI-RADS 4",
        "xmin": 10,
        "ymin": 11,
        "xmax": 30 if not invalid_box else 80,
        "ymax": 40,
        "split": "training",
    }]
    write_csv(folder / FINDING_FILE, findings_columns, findings)
    write_csv(
        folder / METADATA_FILE,
        ["image_id", "age", "manufacturer", "manufacturer_model_name"],
        [{
            "image_id": "synthetic-image-1",
            "age": 55,
            "manufacturer": "SYNTHETIC",
            "manufacturer_model_name": "SYNTHETIC",
        }],
    )
    return folder


def test_vindr_audit_validates_four_views_and_preserves_source_layout(tmp_path):
    make_vindr_fixture(tmp_path)
    report = audit_vindr_mammo(tmp_path, require_images=True, create_manifest=True)
    assert report.status == "PASS"
    assert report.studies == 1
    assert report.images_annotated == 4
    assert report.findings == 1
    assert report.dicom_files == 4
    assert report.training_studies == 1
    assert report.test_studies == 0
    assert report.missing_dicom_files == 0
    assert report.orphan_dicom_files == 0
    assert (tmp_path / "vindr-mammo" / "1.0.0" / "oncoprecision_vindr_manifest.json").is_file()
    assert "synthetic-study-001" not in repr(report)


def test_vindr_audit_detects_cross_split_and_invalid_box(tmp_path):
    make_vindr_fixture(tmp_path, cross_split=True, invalid_box=True)
    report = audit_vindr_mammo(tmp_path, require_images=True, create_manifest=False)
    assert report.status == "FAIL"
    assert report.cross_split_studies == 1
    assert report.invalid_finding_rows == 1
    assert "STUDIES_CROSS_SPLIT" in report.issues
    assert "FINDING_ROWS_INVALID_OR_UNMATCHED" in report.issues


def test_vindr_records_join_original_labels_and_boxes(tmp_path):
    make_vindr_fixture(tmp_path)
    records = list(iter_vindr_records(tmp_path, split="training"))
    assert len(records) == 4
    target = next(item for item in records if item.view_position == "MLO" and item.laterality == "R")
    assert target.dicom_path.name == "synthetic-image-2.dicom"
    assert target.findings[0].categories == ("Mass",)
    assert target.findings[0].bbox_xyxy == (10.0, 11.0, 30.0, 40.0)


def test_data_root_inside_repository_is_rejected():
    with pytest.raises(DataSecurityError):
        ensure_private_data_root(repository_root() / "restricted-data")


def test_physionet_access_parses_json_without_exposing_username(monkeypatch):
    cli = PhysioNetCLI()
    monkeypatch.setattr(cli, "available", lambda: True)
    monkeypatch.setattr(
        cli,
        "_run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args=["physionet", "access"],
            returncode=0,
            stdout='{"authenticated": true, "can_download": true, "username": "private-user", "requirements": []}',
            stderr="",
        ),
    )
    status = cli.access("vindr-mammo", "1.0.0")
    assert isinstance(status, AccessStatus)
    assert status.authenticated is True
    assert status.can_download is True
    assert status.username_present is True
    assert "private-user" not in repr(status)


def test_physionet_access_reports_pending_dua(monkeypatch):
    cli = PhysioNetCLI()
    monkeypatch.setattr(cli, "available", lambda: True)
    monkeypatch.setattr(
        cli,
        "_run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args=["physionet", "access"],
            returncode=0,
            stdout='{"authenticated": true, "can_download": false, "requirements": [{"label": "Data use agreement", "status": "pending", "url": "https://physionet.org/"}]}',
            stderr="",
        ),
    )
    status = cli.access("vindr-mammo", "1.0.0")
    assert status.can_download is False
    assert status.requirements[0]["status"] == "pending"



def write_synthetic_dicom(path: Path) -> None:
    rows, columns = 64, 72
    pixels = np.arange(rows * columns, dtype=np.uint16).reshape(rows, columns)
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = DigitalMammographyXRayImageStorageForPresentation
    file_meta.MediaStorageSOPInstanceUID = generate_uid()
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    dataset = FileDataset(str(path), {}, file_meta=file_meta, preamble=b"\x00" * 128)
    dataset.SOPClassUID = file_meta.MediaStorageSOPClassUID
    dataset.SOPInstanceUID = file_meta.MediaStorageSOPInstanceUID
    dataset.Modality = "MG"
    dataset.Rows = rows
    dataset.Columns = columns
    dataset.SamplesPerPixel = 1
    dataset.PhotometricInterpretation = "MONOCHROME2"
    dataset.BitsAllocated = 16
    dataset.BitsStored = 16
    dataset.HighBit = 15
    dataset.PixelRepresentation = 0
    dataset.PixelSpacing = [0.1, 0.1]
    dataset.ImageLaterality = "R"
    dataset.ViewPosition = "MLO"
    dataset.PixelData = pixels.tobytes()
    dataset.save_as(path, enforce_file_format=True)


def test_vindr_sample_connects_real_image_engine_contract_with_synthetic_fixture(tmp_path):
    make_vindr_fixture(tmp_path)
    record = next(
        item for item in iter_vindr_records(tmp_path)
        if item.image_id == "synthetic-image-2"
    )
    write_synthetic_dicom(record.dicom_path)
    sample = load_vindr_sample(
        record,
        read_policy=DicomReadPolicy(source_kind="synthetic"),
    )
    assert sample.frame.pixels.shape == (64, 72)
    assert sample.frame.evidence_class == "SYNTHETIC"
    assert sample.metadata_consistency_warnings == ()
    assert sample.inspection is None
    assert sample.record.task_targets["grouping_unit"] == "STUDY_EXAM_NOT_VERIFIED_PATIENT"
    assert sample.record.task_targets["segmentation"]["pixel_masks_available"] is False
    assert sample.record.task_targets["physics_qa"]["phantom_measurements_available"] is False
    assert sample.record.task_targets["detection"]["boxes_xyxy_pixels"][0]["bbox_xyxy"] == [
        10.0, 11.0, 30.0, 40.0
    ]



def test_finding_annotations_accept_provider_view_position_header_typo(tmp_path):
    make_vindr_fixture(tmp_path)
    folder = tmp_path / "vindr-mammo" / "1.0.0"
    source = folder / FINDING_FILE
    with source.open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    columns = [column for column in rows[0] if column != "view_position"]
    for row in rows:
        row["view_positition"] = row.pop("view_position")
    write_csv(source, columns + ["view_positition"], rows)

    report = audit_vindr_mammo(tmp_path, require_images=True, create_manifest=False)
    assert report.status == "PASS"
    assert report.invalid_finding_rows == 0
