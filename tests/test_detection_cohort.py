from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

from oncoprecision.datasets.detection_cohort import (
    DetectionCohortError,
    build_spatial_detection_manifest,
    create_source_inventory,
)
from oncoprecision.datasets.spatial import canonical_sha256, load_spatial_manifest
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)
from oncoprecision.intake.engine import ingest_directory


DM_PRESENTATION = "1.2.840.10008.5.1.4.1.1.1.2"


def _write_json(path: Path, value: dict) -> Path:
    path.write_text(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    return path


def _record(dataset_id: str = "synthetic-detection", version: str = "1.0") -> DatasetRecord:
    return DatasetRecord(
        dataset_id=dataset_id,
        name="Synthetic detection test cohort",
        source="OncoPrecision synthetic fixtures",
        version=version,
        license_id="SYNTHETIC-TEST-LICENSE",
        license_reference="test://synthetic-license",
        modality="2D digital mammography",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
        commercial_use=UsagePermission.PROHIBITED,
        rights_holder="Synthetic fixture authors",
        permitted_use_scope="Automated software verification only",
        redistribution_conditions="Fixtures remain in the test suite",
        research_restrictions="No patient research, clinical use or external substitution",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.SYNTHETIC_NO_PATIENT_DATA,
        authorization_date="2026-12-12",
        authorization_evidence_reference="test://synthetic-authorization",
        responsible_for_intake="OncoPrecision tests",
    )


def _make_dicom(path: Path, patient_id: str) -> Path:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = DM_PRESENTATION
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
    ds.SOPClassUID = DM_PRESENTATION
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = generate_uid()
    ds.SeriesInstanceUID = generate_uid()
    ds.PatientID = patient_id
    ds.Modality = "MG"
    ds.PatientName = "Synthetic^Fixture"
    ds.Rows, ds.Columns = 8, 8
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0
    ds.PixelSpacing = [0.1, 0.1]
    ds.PixelData = np.arange(64, dtype=np.uint8).tobytes()
    ds.save_as(path, enforce_file_format=True)
    return path


def _evidence(dataset_id: str, version: str) -> dict[str, dict]:
    common = {"schema_version": "1.0", "dataset_id": dataset_id, "dataset_version": version}
    return {
        "rights": common | {
            "status": "APPROVED",
            "permitted_use": "RETROSPECTIVE_RESEARCH_ONLY",
            "evidence_reference": "test://rights",
            "reviewed_by_role": "DATA_GOVERNANCE_REVIEWER",
            "reviewed_on": "2026-12-12",
        },
        "patient": common | {
            "status": "VERIFIED",
            "token_kind": "AIME_HMAC_PATIENT_PSEUDONYM",
            "longitudinal_scope": "ALL_EXAMS_FOR_PATIENT",
            "linkage_method": "AIME_KEYED_PATIENT_HMAC",
            "reidentification_performed": False,
            "evidence_reference": "test://patient-linkage",
            "reviewed_by_role": "DATA_STEWARD",
            "reviewed_on": "2026-12-12",
        },
        "coordinates": common | {
            "status": "VERIFIED",
            "coordinate_system": "SOURCE_PIXEL_XYXY",
            "pixel_grid": "ORIGINAL_STORED_PIXEL_GRID",
            "x_origin": 0,
            "y_origin": 0,
            "x_min_semantics": "INCLUSIVE",
            "y_min_semantics": "INCLUSIVE",
            "x_max_semantics": "EXCLUSIVE",
            "y_max_semantics": "EXCLUSIVE",
            "evidence_reference": "test://coordinate-semantics",
            "reviewed_by_role": "ANNOTATION_LEAD",
            "reviewed_on": "2026-12-12",
        },
        "deidentification": common | {
            "status": "VERIFIED",
            "method": "SOURCE_DEIDENTIFICATION_VALIDATED",
            "direct_identifier_review": "PASS",
            "private_tag_review": "COMPLETED",
            "burned_in_annotation_review": "COMPLETED",
            "pixel_level_review": "PASS",
            "evidence_reference": "test://deidentification",
            "reviewed_by_role": "PRIVACY_REVIEWER",
            "reviewed_on": "2026-12-12",
        },
        "negatives": common | {
            "status": "APPROVED",
            "policy_id": "synthetic-negative-policy-v1",
            "known_negative_definition": "Synthetic explicit negative reference only",
            "unknown_policy": "NO_BOX_OR_NO_LABEL_IS_UNKNOWN",
            "evidence_reference": "test://negative-policy",
            "reviewed_by_role": "ANNOTATION_LEAD",
            "reviewed_on": "2026-12-12",
        },
    }


def _build_fixture(tmp_path: Path, *, dataset_id: str = "synthetic-detection"):
    source_root = tmp_path / "source-cohort"
    image_root = source_root / "images"
    image_root.mkdir(parents=True)
    _make_dicom(image_root / "image-a.dcm", "PATIENT_A")
    _make_dicom(image_root / "image-b.dcm", "PATIENT_B")
    (source_root / "annotations.csv").write_text("synthetic,annotation,source\n", encoding="utf-8")
    annotation_path = source_root / "annotations.csv"

    version = "1.0.0" if dataset_id == "vindr-mammo" else "1.0"
    record = _record(dataset_id, version)
    record_path = _write_json(tmp_path / "dataset-record.json", record.to_dict())
    key = b"k" * 32
    intake_result = ingest_directory(image_root, record, key)
    intake_manifest = intake_result.manifest.to_dict()
    intake_path = _write_json(tmp_path / "aime-intake-manifest.json", intake_manifest)

    inventory_path = tmp_path / "source-inventory.json"
    create_source_inventory(
        source_root,
        inventory_path,
        dataset_id=dataset_id,
        dataset_version=version,
    )
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    inventory["status"] = "VERIFIED"
    inventory["full_cohort_archive_coverage"] = True
    inventory["development_partition_complete"] = True
    inventory["inventory_sha256"] = canonical_sha256({
        key: value for key, value in inventory.items() if key != "inventory_sha256"
    })
    _write_json(inventory_path, inventory)

    evidence_documents = _evidence(dataset_id, version)
    evidence_documents["coverage"] = {
        "schema_version": "1.0",
        "dataset_id": dataset_id,
        "dataset_version": version,
        "status": "VERIFIED",
        "scope": "COMPLETE_DEVELOPMENT_PARTITION",
        "source_test_partition_excluded": True,
        "all_development_images_enumerated": True,
        "inventory_sha256": inventory["inventory_sha256"],
        "image_count": 2,
        "evidence_reference": "test://source-coverage",
        "reviewed_by_role": "DATA_STEWARD",
        "reviewed_on": "2026-12-12",
    }
    evidence_paths = {}
    for name, value in evidence_documents.items():
        evidence_paths[name] = _write_json(tmp_path / f"{name}-evidence.json", value)

    images = []
    for index, name in enumerate(("image-a.dcm", "image-b.dcm")):
        is_positive = index == 0
        images.append({
            "source_image_uid": f"synthetic-image-token-{index}",
            "relative_path": f"images/{name}",
            "source_partition": "DEVELOPMENT",
            "annotation_state": "POSITIVE" if is_positive else "KNOWN_NEGATIVE",
            "boxes": ([{
                "category": "mass",
                "bbox_xyxy": [1.0, 1.0, 6.0, 7.0],
                "annotation_type": "SOURCE_CURATED_BOX",
                "annotation_source": "synthetic-adjudicated-fixture",
                "reader_count": None,
            }] if is_positive else []),
            "negative_evidence": (
                {"evidence_type": "EXPLICIT_SYNTHETIC_NEGATIVE", "source_reference": "annotations.csv:2"}
                if not is_positive else None
            ),
        })

    import_payload = {
        "schema_version": "1.0",
        "dataset_id": dataset_id,
        "dataset_version": version,
        "source_domain": "SYNTHETIC_FFDM",
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "source_inventory_path": str(inventory_path),
        "intake_manifest_path": str(intake_path),
        "annotation_source_path": str(annotation_path),
        "rights_evidence_path": str(evidence_paths["rights"]),
        "patient_linkage_evidence_path": str(evidence_paths["patient"]),
        "coordinate_semantics_evidence_path": str(evidence_paths["coordinates"]),
        "negative_policy_evidence_path": str(evidence_paths["negatives"]),
        "deidentification_evidence_path": str(evidence_paths["deidentification"]),
        "source_coverage_evidence_path": str(evidence_paths["coverage"]),
        "source_coverage_evidence_path": str(evidence_paths["coverage"]),
        "source_integrity_status": "VERIFIED",
        "full_cohort_archive_coverage": True,
        "development_partition_complete": True,
        "label_map": {"mass": 1},
        "images": images,
    }
    import_payload["import_manifest_sha256"] = canonical_sha256(import_payload)
    import_path = _write_json(tmp_path / "cohort-import.json", import_payload)
    output_path = tmp_path / "spatial-manifest.json"
    prepared_path = tmp_path / "prepared-data"
    return {
        "source_root": source_root,
        "record_path": record_path,
        "key": key,
        "import_path": import_path,
        "output_path": output_path,
        "prepared_path": prepared_path,
        "intake": intake_manifest,
    }


def test_detection_cohort_admission_uses_aime_patient_hmac_and_opaque_copy_paths(tmp_path):
    fixture = _build_fixture(tmp_path)
    result = build_spatial_detection_manifest(
        data_root=fixture["source_root"],
        dataset_record_path=fixture["record_path"],
        cohort_import_path=fixture["import_path"],
        identity_key=fixture["key"],
        output_manifest_path=fixture["output_path"],
        prepared_data_root=fixture["prepared_path"],
    )
    manifest = load_spatial_manifest(fixture["output_path"])
    assert result["status"] == "DETECTION_COHORT_ADMITTED"
    assert len(manifest["images"]) == 2
    assert all(item["relative_path"].startswith("images/") for item in manifest["images"])
    assert all(Path(item["relative_path"]).name == f'{item["image_sha256"]}.dcm' for item in manifest["images"])
    assert all((fixture["prepared_path"] / item["relative_path"]).is_file() for item in manifest["images"])
    assert all(len(item["patient_group_hmac_sha256"]) == 64 for item in manifest["images"])
    assert manifest["images"][0]["patient_group_hmac_sha256"] != manifest["images"][1]["patient_group_hmac_sha256"]
    manifest_text = fixture["output_path"].read_text(encoding="utf-8")
    assert "PATIENT_A" not in manifest_text
    assert "PATIENT_B" not in manifest_text
    assert "image-a.dcm" not in manifest_text
    assert "image-b.dcm" not in manifest_text
    assert result["sealed_test_included"] is False
    assert manifest["aime_intake_manifest_sha256"] == hashlib.sha256(fixture["intake_path"].read_bytes()).hexdigest()
    assert manifest["cohort_import_manifest_sha256"] == hashlib.sha256(fixture["import_path"].read_bytes()).hexdigest()
    receipt_path = fixture["output_path"].with_name(fixture["output_path"].stem + ".admission-receipt.json")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert receipt["deidentification_evidence_sha256"]
    assert receipt["source_coverage_evidence_sha256"]
    assert manifest["aime_intake_manifest_sha256"] == hashlib.sha256(
        fixture["intake_path"].read_bytes()
    ).hexdigest()
    assert manifest["cohort_import_manifest_sha256"] == hashlib.sha256(
        fixture["import_path"].read_bytes()
    ).hexdigest()
    receipt_path = fixture["output_path"].with_name(
        fixture["output_path"].stem + ".admission-receipt.json"
    )
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert receipt["deidentification_evidence_sha256"]
    assert receipt["source_coverage_evidence_sha256"]


def test_detection_cohort_admission_rejects_missing_dicom_from_import_even_with_valid_inventory(tmp_path):
    fixture = _build_fixture(tmp_path)
    payload = json.loads(fixture["import_path"].read_text(encoding="utf-8"))
    payload["images"].pop()
    payload["import_manifest_sha256"] = canonical_sha256({
        key: value for key, value in payload.items() if key != "import_manifest_sha256"
    })
    _write_json(fixture["import_path"], payload)
    with pytest.raises(DetectionCohortError, match="COHORT_IMPORT_MUST_COVER_EVERY_DEVELOPMENT_DICOM"):
        build_spatial_detection_manifest(
            data_root=fixture["source_root"],
            dataset_record_path=fixture["record_path"],
            cohort_import_path=fixture["import_path"],
            identity_key=fixture["key"],
            output_manifest_path=fixture["output_path"],
            prepared_data_root=fixture["prepared_path"],
        )


def test_detection_cohort_admission_blocks_public_vindr_patient_grouping(tmp_path):
    fixture = _build_fixture(tmp_path, dataset_id="vindr-mammo")
    with pytest.raises(DetectionCohortError, match="VINDR_MAMMO_1_0_0_HAS_NO_RELEASED_LONGITUDINAL_PATIENT_ID"):
        build_spatial_detection_manifest(
            data_root=fixture["source_root"],
            dataset_record_path=fixture["record_path"],
            cohort_import_path=fixture["import_path"],
            identity_key=fixture["key"],
            output_manifest_path=fixture["output_path"],
            prepared_data_root=fixture["prepared_path"],
        )


def test_detection_cohort_admission_rejects_unapproved_coordinate_evidence(tmp_path):
    fixture = _build_fixture(tmp_path)
    payload = json.loads(fixture["import_path"].read_text(encoding="utf-8"))
    coordinate_path = Path(payload["coordinate_semantics_evidence_path"])
    evidence = json.loads(coordinate_path.read_text(encoding="utf-8"))
    evidence["x_max_semantics"] = "INCLUSIVE"
    _write_json(coordinate_path, evidence)
    with pytest.raises(DetectionCohortError, match="SOURCE_PIXEL_COORDINATE_SEMANTICS_NOT_VERIFIED"):
        build_spatial_detection_manifest(
            data_root=fixture["source_root"],
            dataset_record_path=fixture["record_path"],
            cohort_import_path=fixture["import_path"],
            identity_key=fixture["key"],
            output_manifest_path=fixture["output_path"],
            prepared_data_root=fixture["prepared_path"],
        )
