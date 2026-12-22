from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)
from oncoprecision.datasets.vindr_mammo import audit_vindr_mammo


IDENTITY_KEY = b"synthetic-vindr-mammo-identity-key-material-32-bytes"


def _record() -> DatasetRecord:
    return DatasetRecord(
        dataset_id="vindr-mammo",
        name="VinDr-Mammo synthetic CI fixture",
        source="Synthetic annotation/DICOM fixture; no patient data",
        version="1.0.0",
        license_id="physionet-restricted-health-data-license-1.5.0",
        license_reference="https://physionet.org/content/vindr-mammo/1.0.0/",
        modality="2D FFDM DICOM MG",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
        rights_holder="Synthetic CI fixture",
        permitted_use_scope="Synthetic software testing only",
        redistribution_conditions="No source data included",
        research_restrictions="Synthetic test fixture only",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.SYNTHETIC_NO_PATIENT_DATA,
        authorization_date="2026-12-14",
        authorization_evidence_reference="local://synthetic-test-authorization",
        responsible_for_intake="automated tests",
    )


def _write_dicom(path: Path, *, laterality: str, view: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.1.2"
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
    ds.SOPClassUID = meta.MediaStorageSOPClassUID
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = generate_uid()
    ds.SeriesInstanceUID = generate_uid()
    ds.Modality = "MG"
    ds.ImageLaterality = laterality
    ds.Laterality = laterality
    ds.ViewPosition = view
    ds.Rows = 64
    ds.Columns = 64
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 0
    ds.BurnedInAnnotation = "NO"
    ds.PixelData = np.arange(4096, dtype=np.uint16).tobytes()
    ds.save_as(path, enforce_file_format=True)


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _write_access_evidence(root: Path) -> tuple[Path, Path]:
    record_path = root / "dataset_record.local.json"
    record_path.write_text(json.dumps(_record().to_dict()), encoding="utf-8")
    dua_path = root / "dua_attestation.local.json"
    dua_path.write_text(json.dumps({
        "schema_version": "1.0",
        "dataset_id": "vindr-mammo",
        "dataset_version": "1.0.0",
        "access_verified": True,
        "dua_version": "1.5.0",
        "dua_evidence_reference": "local://synthetic-test-dua",
        "credential_evidence_reference": "local://synthetic-test-credential",
        "verified_on": "2026-12-14",
        "verified_by_role": "automated test fixture",
    }), encoding="utf-8")
    return record_path, dua_path


def test_vindr_audit_preserves_boxes_and_distinguishes_unknown_from_negative(tmp_path):
    root = tmp_path / "vindr"
    image_root = root / "images"
    image_root.mkdir(parents=True)
    record_path, dua_path = _write_access_evidence(root)

    ids = [
        ("1" * 32, "a" * 32, "0" * 32, "R", "CC", "1"),
        ("2" * 32, "b" * 32, "1" * 32, "L", "MLO", "2"),
        ("3" * 32, "c" * 32, "2" * 32, "R", "MLO", "4"),
    ]
    breast_rows = []
    for study, image, series, side, view, birads in ids:
        breast_rows.append({
            "image_id": image,
            "study_id": study,
            "series_id": series,
            "laterality": side,
            "view_position": view,
            "height": "64",
            "width": "64",
            "breast_birads": birads,
            "breast_density": "C",
            "split": "training",
        })
        _write_dicom(
            image_root / study / f"{image}.dicom",
            laterality=side,
            view=view,
        )

    test_study = "4" * 32
    test_image = "d" * 32
    test_series = "3" * 32
    breast_rows.append({
        "image_id": test_image,
        "study_id": test_study,
        "series_id": test_series,
        "laterality": "L",
        "view_position": "CC",
        "height": "not-parsed-test-row",
        "width": "not-parsed-test-row",
        "breast_birads": "not-parsed-test-row",
        "breast_density": "not-parsed-test-row",
        "split": "test",
    })
    _write_csv(
        root / "breast-level_annotations.csv",
        [
            "image_id", "study_id", "series_id", "laterality", "view_position",
            "height", "width", "breast_birads", "breast_density", "split",
        ],
        breast_rows,
    )

    finding_rows = [{
        "image_id": ids[2][1],
        "study_id": ids[2][0],
        "series_id": ids[2][2],
        "laterality": ids[2][3],
        "view_positition": ids[2][4],
        "height": "64",
        "width": "64",
        "breast_birads": "4",
        "breast_density": "C",
        "finding_categories": '["Mass"]',
        "finding_birads": "BI-RADS 4A",
        "xmin": "10.5",
        "ymin": "12",
        "xmax": "30",
        "ymax": "35",
        "split": "training",
    }, {
        "image_id": test_image,
        "study_id": test_study,
        "series_id": test_series,
        "laterality": "L",
        "view_positition": "CC",
        "height": "bad-test-height",
        "width": "bad-test-width",
        "breast_birads": "bad-test-birads",
        "breast_density": "bad-test-density",
        "finding_categories": "this-is-not-json",
        "finding_birads": "bad-test-birads",
        "xmin": "bad",
        "ymin": "bad",
        "xmax": "bad",
        "ymax": "bad",
        "split": "test",
    }]
    _write_csv(
        root / "finding_annotations.csv",
        [
            "image_id", "study_id", "series_id", "laterality", "view_positition",
            "height", "width", "breast_birads", "breast_density", "finding_categories",
            "finding_birads", "xmin", "ymin", "xmax", "ymax", "split",
        ],
        finding_rows,
    )

    result = audit_vindr_mammo(
        data_root=root,
        dataset_record_path=record_path,
        dua_attestation_path=dua_path,
        output_dir=tmp_path / "audit-output",
        identity_key=IDENTITY_KEY,
    )
    manifest = json.loads(
        (tmp_path / "audit-output" / "vindr_mammo_spatial_audit.json").read_text(
            encoding="utf-8"
        )
    )
    records = {item["image_id_sha256"]: item for item in manifest["images"]}

    assert result["status"] == "SPATIAL_ANNOTATION_AUDIT_COMPLETE"
    assert result["training_image_count"] == 3
    assert result["source_test_image_count"] == 1
    assert result["test_dicom_files_accessed"] == 0
    assert result["detector_training_eligible"] is False
    assert result["execution_status"] == "BLOCKED_PATIENT_LEVEL_PARTITION_NOT_VERIFIABLE"
    assert manifest["known_negative_count"] == 1
    assert manifest["unknown_no_box_count"] == 1
    assert manifest["annotated_positive_image_count"] == 1
    assert manifest["test_findings_rows_counted_not_parsed"] == 1
    assert all(record["source_split"] == "training" for record in records.values())
    positive = next(item for item in manifest["images"] if item["findings"])
    assert positive["findings"][0]["box_xyxy"] == [10.5, 12.0, 30.0, 35.0]
    assert positive["findings"][0]["categories"] == ["Mass"]
    assert not (image_root / test_study / f"{test_image}.dicom").exists()


def test_vindr_audit_rejects_unverified_dua_before_reading_annotations(tmp_path):
    root = tmp_path / "vindr"
    (root / "images").mkdir(parents=True)
    record_path, dua_path = _write_access_evidence(root)
    dua = json.loads(dua_path.read_text(encoding="utf-8"))
    dua["access_verified"] = False
    dua_path.write_text(json.dumps(dua), encoding="utf-8")

    try:
        audit_vindr_mammo(
            data_root=root,
            dataset_record_path=record_path,
            dua_attestation_path=dua_path,
            output_dir=tmp_path / "audit-output",
            identity_key=IDENTITY_KEY,
        )
    except ValueError as exc:
        assert "CREDENTIALLED_ACCESS_OR_DUA_NOT_VERIFIED" in str(exc)
    else:
        raise AssertionError("Unverified credentialed access must block the audit.")


def test_vindr_audit_rejects_insufficient_hmac_key(tmp_path):
    root = tmp_path / "vindr"
    (root / "images").mkdir(parents=True)
    record_path, dua_path = _write_access_evidence(root)
    try:
        audit_vindr_mammo(
            data_root=root,
            dataset_record_path=record_path,
            dua_attestation_path=dua_path,
            output_dir=tmp_path / "audit-output",
            identity_key=b"short",
        )
    except ValueError as exc:
        assert "IDENTITY_KEY_MISSING_OR_TOO_SHORT" in str(exc)
    else:
        raise AssertionError("A short HMAC key must be rejected.")
