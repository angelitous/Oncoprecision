from __future__ import annotations

import csv
import subprocess
from pathlib import Path

import pytest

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
)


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
