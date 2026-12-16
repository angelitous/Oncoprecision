from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from oncoprecision.contracts import ImageMetadata
from oncoprecision.datasets.catalog import load_data_catalog
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.intake.contract_bridge import build_contract_bundle


def _record():
    return DatasetRecord(
        dataset_id="mammo-mx-17740027",
        name="Mammo-MX",
        version="1.0.0",
    )


def _write_record(path: Path, record: DatasetRecord) -> Path:
    path.write_text(json.dumps(record.to_dict()), encoding="utf-8")
    return path


def _image():
    return SimpleNamespace(
        image_internal_id="i_" + "1" * 32,
        source_file_sha256="a" * 64,
        patient_internal_id="p_" + "2" * 32,
        study_internal_id="s_" + "3" * 32,
        dicom_metadata=ImageMetadata(
            modality="MG",
            sop_class_uid="1.2.840.10008.5.1.4.1.1.1.2",
            transfer_syntax_uid="1.2.840.10008.1.2.1",
            view_position="MLO",
            laterality="R",
            rows=100,
            columns=80,
            bits_allocated=16,
            bits_stored=12,
            high_bit=11,
            pixel_representation=0,
            samples_per_pixel=1,
            imager_pixel_spacing_mm=(0.07, 0.07),
            photometric_interpretation="MONOCHROME2",
        ),
        stored_pixels=SimpleNamespace(
            representation_id="stored:1234567890abcdef",
            name="stored_pixel_values_decoded",
            input_representation_id="source_pixel_data",
            transform_name="pydicom_pixel_decode",
            algorithm_version="pydicom-3.0.2",
            parameters={"transfer_syntax_uid": "1.2.840.10008.1.2.1"},
            potentially_lossy=False,
            dtype="uint16",
            shape=(100, 80),
            pixel_sha256="c" * 64,
        ),
        qc_report=SimpleNamespace(status=SimpleNamespace(value="PASS"), checks=()),
    )


def _output(images=()):
    return SimpleNamespace(
        manifest={
            "schema_version": "1.0",
            "created_utc": "2026-12-14T12:00:00+00:00",
            "file_count": len(images),
            "unique_content_count": len(images),
            "entries": [] if not images else [{
                "file_sha256": "a" * 64,
                "file_size_bytes": 4096,
                "modality": "MG",
                "acquisition_support": "MAMMOGRAPHY_2D",
                "patient_internal_id": "patient-hmac-01",
            }],
            "manifest_sha256": "b" * 64,
        },
        governance={"deidentification_verified": False},
        images=images,
    )


def test_bridge_uses_canonical_catalog_and_keeps_mammo_mx_blocked_or_potential(tmp_path):
    record = _record()
    bundle = build_contract_bundle(
        record,
        _output(),
        dataset_record_path=_write_record(tmp_path / "dataset-record.json", record),
    )
    assert bundle["bundle_status"] == "PASS", bundle["validation_report"]["errors"]
    dataset = bundle["dataset_contract"]
    assert dataset["record_status"] == "UNDER_REVIEW"
    assert dataset["access"]["rights_status"] == "REQUIRES_REVIEW"
    assert dataset["identity"]["linkage_status"] == "UNVERIFIED"

    density = next(
        row for row in dataset["task_eligibility"]
        if row["task_id"] == "bcqe-reader-density-agreement"
    )
    assert density["decision"] == "POTENTIAL_AFTER_AUDIT"

    detection = next(
        row for row in next(
            task for task in bundle["task_contracts"]
            if task["task_id"] == "detection-lesion-localization"
        )["dataset_eligibility"]
        if row["dataset_id"] == "mammo-mx-17740027"
    )
    assert detection["decision"] == "BLOCKED"


def test_bridge_creates_image_contract_from_only_aime_processed_images():
    bundle = build_contract_bundle(_record(), _output(images=(_image(),)))
    assert bundle["bundle_status"] == "PASS", bundle["validation_report"]["errors"]
    assert len(bundle["image_contracts"]) == 1
    contract = bundle["image_contracts"][0]
    assert contract["image_id"] == "i-" + "1" * 32
    assert contract["patient_key"] == "p-" + "2" * 32
    assert contract["exam_key"] == "s-" + "3" * 32
    assert contract["source_asset"]["sha256"] == "a" * 64
    assert contract["representation"]["decoded_pixel_sha256"] == "c" * 64
    assert contract["coordinate_frame"]["width"] == 80
    assert contract["coordinate_frame"]["height"] == 100
    assert contract["pixel_spacing"]["source_tag"] == "ImagerPixelSpacing"
    assert contract["pixel_spacing"]["measurement_plane"] == "DETECTOR"
    assert contract["patient_key"] == "p-" + "2" * 32
    assert contract["exam_key"] == "s-" + "3" * 32
    assert len(contract["transformations"]) == 1
    transform = contract["transformations"][0]
    assert transform["transform_type"] == "OTHER"
    assert transform["input_representation_id"] == "source-pixel-data"
    assert transform["output_representation_id"] == "stored:1234567890abcdef"
    assert transform["invertible"] is True
    assert len(transform["parameters_sha256"]) == 64


def test_bridge_omits_missing_patient_and_exam_keys():
    image = _image()
    image.patient_internal_id = None
    image.study_internal_id = None
    bundle = build_contract_bundle(_record(), _output(images=(image,)))
    contract = bundle["image_contracts"][0]
    assert "patient_key" not in contract
    assert "exam_key" not in contract


def test_bridge_does_not_emit_raw_patient_identifiers_or_pixel_paths():
    bundle = build_contract_bundle(_record(), _output(images=(_image(),)))
    payload = json.dumps(bundle, sort_keys=True)
    assert "SENSITIVE_PATIENT_ID" not in payload
    assert "PatientName" not in payload
    assert "StudyInstanceUID" not in payload
    assert "SeriesInstanceUID" not in payload
    assert "PatientID" not in payload


def test_task_contract_set_matches_canonical_registry_and_preserves_version_bindings():
    catalog = load_data_catalog()
    bundle = build_contract_bundle(_record(), _output(), catalog=catalog)
    assert {item["task_id"] for item in bundle["task_contracts"]} == {
        item["task_id"] for item in catalog["tasks"]
    }
    lesion_segmentation = next(
        item for item in bundle["task_contracts"]
        if item["task_id"] == "lesion-segmentation"
    )
    assert lesion_segmentation["target"]["analysis_unit"] == "PIXEL"
    assert "PIXEL_MASK" in lesion_segmentation["labels"]["annotation_types"]
    assert "CONTOUR" in lesion_segmentation["labels"]["annotation_types"]
    current_binding = next(
        item for item in lesion_segmentation["dataset_eligibility"]
        if item["dataset_id"] == "mammo-mx-17740027"
    )
    assert current_binding["dataset_version"] == "1.0.0"
    assert current_binding["decision"] == "BLOCKED"
    assert "TASK_DATASET_PAIR_NOT_REGISTERED" in current_binding["blockers"]

    physics = next(
        item for item in bundle["task_contracts"]
        if item["task_id"] == "physics-equipment-qa"
    )
    assert physics["target"]["analysis_unit"] == "ACQUISITION_BLOCK"
    assert physics["reference_standard"]["type"] == "TRACEABLE_PHYSICAL_MEASUREMENT"



def test_bridge_rejects_dataset_record_path_that_differs_from_aime_record(tmp_path):
    record = _record()
    persisted = replace(_record(), version="2.0.0")
    path = _write_record(tmp_path / "dataset-record.json", persisted)

    with pytest.raises(ValueError, match="DATASET_RECORD_PATH_MISMATCH"):
        build_contract_bundle(
            record,
            _output(),
            dataset_record_path=path,
        )
