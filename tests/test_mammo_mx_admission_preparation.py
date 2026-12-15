from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from scripts.prepare_mammo_mx_admission import (
    AdmissionPreparationError,
    prepare_admission,
)
from oncoprecision.governance.contracts import DatasetRecord


def _fixture(root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    metadata = root / "Metadata.csv"
    payload = (
        "ImageID,Laterality,View,BIRADS,Breast Density,Patient Age,Rows,Columns\n"
        "SYNTHETIC_0001,R,CC,B0,D2,50,1024,1024\n"
    ).encode("utf-8")
    metadata.write_bytes(payload)
    sha256 = hashlib.sha256(payload).hexdigest()
    md5 = hashlib.md5(payload, usedforsecurity=False).hexdigest()
    monkeypatch.setattr("scripts.prepare_mammo_mx_admission.EXPECTED_METADATA_MD5", md5)
    manifest = {
        "schema_version": "1.0",
        "dataset": "Mammo-MX",
        "record_id": 17740027,
        "doi": "10.5281/zenodo.17740027",
        "version": "1.0.0",
        "license": "cc-by-4.0",
        "acquired_utc": "2026-12-15T20:00:00+00:00",
        "scope": ["Metadata.csv"],
        "selected_cohorts": [],
        "acquisition_mode": "METADATA_ONLY",
        "dicom_payload_acquired": False,
        "files": [{
            "filename": "Metadata.csv",
            "size_bytes": len(payload),
            "md5": md5,
            "sha256": sha256,
            "status": "DOWNLOADED_VERIFIED",
        }],
        "metadata_summary": {
            "rows": 1,
            "unique_image_ids": 1,
            "duplicate_image_ids": 0,
        },
        "data_stored_in_git": False,
        "training_executed": False,
    }
    (root / "mammo_mx_acquisition_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    return root


def test_prepare_admission_creates_pending_local_record_and_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _fixture(tmp_path / "mammo-mx", monkeypatch)
    result = prepare_admission(root)

    assert result["admission_status"] == "REQUIRES_REVIEW"
    assert result["metadata_rows"] == 1
    assert result["unique_image_ids"] == 1
    assert result["pixel_processing_allowed"] is False
    assert result["training_executed"] is False

    record_data = json.loads((root / "dataset_record.local.json").read_text(encoding="utf-8"))
    record = DatasetRecord.from_dict(record_data)
    assert record.dataset_id == "mammo-mx-17740027"
    assert record.license_id == "cc-by-4.0"
    assert record.academic_use.value == "UNKNOWN"
    assert record.commercial_use.value == "UNKNOWN"
    assert record.validation_status.value == "PENDING"
    assert record.admission_status.value == "REQUIRES_REVIEW"

    receipt = json.loads((root / "metadata_source_receipt.json").read_text(encoding="utf-8"))
    assert receipt["metadata_file"]["local_sha256"] == result["metadata_sha256"]
    assert receipt["metadata_summary"]["rows"] == 1
    assert receipt["dicom_payload_acquired"] is False
    assert receipt["pixel_processing_allowed"] is False
    assert receipt["training_executed"] is False
    assert not (root / "dicom").exists()


def test_prepare_admission_rejects_modified_metadata_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _fixture(tmp_path / "mammo-mx", monkeypatch)
    (root / "Metadata.csv").write_bytes(b"modified")
    with pytest.raises(AdmissionPreparationError, match="METADATA_FILE_SIZE_MISMATCH|METADATA_FILE_SHA256_MISMATCH"):
        prepare_admission(root)


def test_prepare_admission_rejects_non_metadata_only_manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _fixture(tmp_path / "mammo-mx", monkeypatch)
    path = root / "mammo_mx_acquisition_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["dicom_payload_acquired"] = True
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(AdmissionPreparationError, match="METADATA_ONLY_MANIFEST_CONTRACT_MISMATCH"):
        prepare_admission(root)


def test_prepare_admission_rejects_duplicate_or_missing_image_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _fixture(tmp_path / "mammo-mx", monkeypatch)
    path = root / "mammo_mx_acquisition_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["metadata_summary"]["unique_image_ids"] = 0
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(AdmissionPreparationError, match="METADATA_IMAGE_ID_INTEGRITY_GATE_FAILED"):
        prepare_admission(root)


def test_prepare_admission_never_overwrites_existing_governance_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _fixture(tmp_path / "mammo-mx", monkeypatch)
    target = root / "dataset_record.local.json"
    target.write_text('{"operator_reviewed": true}', encoding="utf-8")
    with pytest.raises(AdmissionPreparationError, match="LOCAL_ADMISSION_ARTIFACT_EXISTS"):
        prepare_admission(root)
    assert json.loads(target.read_text(encoding="utf-8")) == {"operator_reviewed": True}
