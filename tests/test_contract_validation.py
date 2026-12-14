from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

from oncoprecision.contract_validation import (
    SUPPORTED_CONTRACT_TYPES,
    validate_contract_file,
    validate_contract_instance,
)


ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "schemas" / "contracts" / "v1"


def _hash(char: str) -> str:
    return char * 64


def _valid_dataset() -> dict:
    return {
        "schema_version": "1.0", "contract_type": "DATASET",
        "dataset_id": "example-mammo", "dataset_version": "1.0.0",
        "source": {"publisher": "Example publisher", "title": "2D FFDM cohort", "release": "1.0", "citation": "controlled source reference"},
        "access": {"access_model": "INSTITUTIONAL", "rights_status": "REQUIRES_REVIEW", "license_id": "UNKNOWN", "permitted_use_scope": ["RETROSPECTIVE_RESEARCH"], "redistribution": "NOT_PERMITTED", "dua_required": True, "evidence_refs": []},
        "governance": {"local_authorization_status": "REQUIRES_REVIEW", "ethics_status": "REQUIRES_REVIEW", "consent_status": "REQUIRES_REVIEW", "privacy_review_status": "REQUIRES_REVIEW", "deidentification_status": "NOT_ASSESSED", "permitted_environments": ["CONTROLLED_LOCAL"], "evidence_refs": []},
        "identity": {"grouping_unit": "PATIENT", "pseudonymization_scheme": "HMAC_SHA256", "key_version": "managed-outside-repository", "linkage_status": "UNVERIFIED", "uniqueness_scope": "SOURCE_DATASET_VERSION"},
        "inventory": {"manifest_ref": "dataset-inventory-v1", "manifest_sha256": _hash("a"), "expected_asset_count": 10, "observed_asset_count": 10, "modality_scope": ["MG"], "representation_scope": ["2D_FFDM"]},
        "annotation_sets": [], "task_eligibility": [], "record_status": "UNDER_REVIEW",
        "created_at": "2026-12-14T08:00:00Z", "updated_at": "2026-12-14T08:00:00Z",
    }


def _valid_image() -> dict:
    return {
        "schema_version": "1.0", "contract_type": "IMAGE",
        "image_id": "image-0001", "dataset_id": "example-mammo", "dataset_version": "1.0.0",
        "source_asset": {"asset_ref": "asset-0001", "sha256": _hash("b"), "byte_size": 1024, "media_type": "application/dicom"},
        "dicom": {"modality": "MG", "sop_class_uid": "1.2.840.10008.5.1.4.1.1.1.2", "transfer_syntax_uid": "1.2.840.10008.1.2.1", "view_position": "MLO", "laterality": "L"},
        "representation": {"representation_id": "image-0001-native", "representation_role": "NATIVE_FOR_PROCESSING", "parent_representation_id": None, "rows": 100, "columns": 80, "samples_per_pixel": 1, "bits_allocated": 16, "bits_stored": 12, "high_bit": 11, "pixel_representation": "UNSIGNED", "photometric_interpretation": "MONOCHROME2", "decoded_dtype": "uint16", "decoded_pixel_sha256": _hash("c")},
        "coordinate_frame": {"frame_id": "image-0001-frame", "coordinate_system": "IMAGE_PIXEL_XY", "origin": "UPPER_LEFT", "indexing": "ZERO_BASED", "box_convention": "XYXY_HALF_OPEN", "width": 80, "height": 100},
        "pixel_spacing": {"value_mm": [0.07, 0.07], "source_tag": "ImagerPixelSpacing", "measurement_plane": "DETECTOR"},
        "transformations": [], "quality": {"decode_status": "DECODED", "qc_status": "NOT_ASSESSED", "reason_codes": []},
        "created_at": "2026-12-14T08:00:00Z",
    }


def _valid_task() -> dict:
    return {
        "schema_version": "1.0", "contract_type": "TASK",
        "task_id": "detection-lesion-localization", "task_version": "1.0.0", "pathway_id": "full-field-detection", "task_family": "OBJECT_DETECTION",
        "target": {"name": "Mass localization", "description": "Reader-adjudicated localization in 2D FFDM.", "analysis_unit": "FINDING", "claim_boundary": "Retrospective localization research only."},
        "inputs": {"required_contracts": ["DATASET", "IMAGE"], "accepted_representation_roles": ["NATIVE_FOR_PROCESSING"], "requires_full_field": True, "requires_coordinate_provenance": True},
        "labels": {"ontology_id": "mass-v1", "annotation_types": ["BOUNDING_BOX"], "missing_annotation_semantics": "UNKNOWN_NOT_NEGATIVE", "negative_states": ["POSITIVE", "KNOWN_NEGATIVE", "UNKNOWN"]},
        "reference_standard": {"reference_standard_id": "reader-spatial-v1", "type": "READER_ADJUDICATED_SPATIAL_ANNOTATION", "adjudication_status": "REQUIRES_REVIEW", "minimum_evidence": ["source audit", "coordinate audit"]},
        "dataset_eligibility": [],
        "split_policy": {"split_unit": "PATIENT", "required_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST", "patient_linkage_required": True, "sealed_test_required": True},
        "endpoints": [{"endpoint_id": "mass-froc", "role": "PRIMARY", "metric": "FROC", "reference_standard_id": "reader-spatial-v1"}],
        "status": "SPECIFIED", "created_at": "2026-12-14T08:00:00Z",
    }


def _valid_experiment() -> dict:
    return {
        "schema_version": "1.0", "contract_type": "EXPERIMENT",
        "experiment_id": "mass-detector-v1", "experiment_version": "1.0.0",
        "task_id": "detection-lesion-localization", "task_version": "1.0.0", "data_scope": "RESEARCH_COHORT",
        "dataset_bindings": [{"dataset_id": "example-mammo", "dataset_version": "1.0.0", "dataset_manifest_sha256": _hash("a"), "eligibility_decision": "ELIGIBLE", "reference_standard_id": "reader-spatial-v1"}],
        "protocol": {"protocol_id": "mass-detector-protocol", "protocol_version": "1.0.0", "status": "FROZEN", "sha256": _hash("d")},
        "split": {"split_id": "patient-split-v1", "split_unit": "PATIENT", "strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST", "split_manifest_sha256": _hash("e"), "split_audit_sha256": _hash("f"), "sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE"},
        "preprocessing": [],
        "method": {"method_id": "fasterrcnn-baseline", "method_version": "1.0.0", "method_family": "DEEP_LEARNING", "configuration_sha256": _hash("1")},
        "code": {"commit_sha": "1" * 40, "tree_sha": "2" * 40, "worktree_state": "CLEAN"},
        "environment": {"runtime": "Python 3.12", "dependency_lock_sha256": _hash("3"), "platform": "linux-x86_64"},
        "random_seeds": {"python": 7, "numpy": 7, "torch": 7},
        "endpoints": [{"endpoint_id": "mass-froc", "role": "PRIMARY", "metric": "FROC", "reference_standard_id": "reader-spatial-v1"}],
        "status": "SPECIFIED", "created_at": "2026-12-14T08:00:00Z",
    }


def _valid_result() -> dict:
    return {
        "schema_version": "1.0", "contract_type": "RESULT",
        "result_id": "mass-detector-run-result", "experiment_id": "mass-detector-v1",
        "run_id": "mass-detector-run-001", "task_id": "detection-lesion-localization", "task_version": "1.0.0",
        "result_status": "COMPLETE_WITH_LIMITATIONS",
        "dataset_bindings": [{"dataset_id": "example-mammo", "dataset_version": "1.0.0", "dataset_manifest_sha256": _hash("a")}],
        "outputs": [{
            "output_id": "finding-output-001", "entity_type": "IMAGE", "entity_ref": "image-0001",
            "result_kind": "DETECTION", "status": "PRODUCED", "reference_standard_id": "reader-spatial-v1",
            "payload": {"findings": [{"finding_id": "finding-001", "class_id": "MASS", "geometry": {"shape": "BOX_XYXY", "coordinates": [10, 20, 30, 45], "coordinate_frame_id": "image-0001-frame", "representation_id": "image-0001-native"}, "score": {"value": 0.73, "semantics": "UNCALIBRATED_SCORE"}}]},
            "reason_codes": [], "limitations": ["Research-only candidate output."],
        }],
        "metrics": [], "artifacts": [], "limitations": ["Illustrative fixture."],
        "created_at": "2026-12-14T08:00:00Z",
    }


@pytest.mark.parametrize("contract_type,factory", [
    ("DATASET", _valid_dataset), ("IMAGE", _valid_image), ("TASK", _valid_task),
    ("EXPERIMENT", _valid_experiment), ("RESULT", _valid_result),
])
def test_all_five_contracts_accept_valid_v1_examples(contract_type, factory):
    report = validate_contract_instance(factory(), contract_type)
    assert report["validation_status"] == "PASS", report["errors"]
    assert report["error_count"] == 0


def test_supported_contract_types_are_complete_and_stable():
    assert SUPPORTED_CONTRACT_TYPES == ("DATASET", "IMAGE", "TASK", "EXPERIMENT", "RESULT")


def test_dataset_cannot_claim_accepted_with_unresolved_governance():
    payload = _valid_dataset()
    payload["record_status"] = "ACCEPTED"
    report = validate_contract_instance(payload)
    assert "DATASET_ACCEPTANCE_GATES_NOT_MET" in {item["code"] for item in report["errors"]}


def test_image_coordinate_frame_must_match_representation_dimensions():
    payload = _valid_image()
    payload["coordinate_frame"]["width"] = 79
    report = validate_contract_instance(payload)
    assert "COORDINATE_FRAME_DIMENSIONS_MISMATCH" in {item["code"] for item in report["errors"]}


def test_derived_image_requires_parent_representation():
    payload = _valid_image()
    payload["representation"]["representation_role"] = "DERIVED_ANALYSIS"
    report = validate_contract_instance(payload)
    assert "DERIVED_REPRESENTATION_PARENT_REQUIRED" in {item["code"] for item in report["errors"]}


def test_detector_task_must_require_full_field_and_coordinate_provenance():
    payload = _valid_task()
    payload["inputs"]["requires_full_field"] = False
    report = validate_contract_instance(payload)
    assert "DETECTION_FULL_FIELD_REQUIRED" in {item["code"] for item in report["errors"]}


def test_patient_cohort_experiment_requires_scope_specific_split_policy():
    payload = _valid_experiment()
    payload["split"]["strategy"] = "INDEPENDENT_ACQUISITION_BLOCKS"
    report = validate_contract_instance(payload)
    assert "EXPERIMENT_SPLIT_POLICY_SCOPE_MISMATCH" in {item["code"] for item in report["errors"]}


def test_result_requires_valid_box_geometry():
    payload = _valid_result()
    payload["outputs"][0]["payload"]["findings"][0]["geometry"]["coordinates"] = [20, 30, 10, 5]
    report = validate_contract_instance(payload)
    assert "DETECTION_BOX_GEOMETRY_INVALID" in {item["code"] for item in report["errors"]}


def test_calibrated_probability_requires_reference_and_unit_interval():
    payload = _valid_result()
    payload["outputs"][0]["payload"]["findings"][0]["score"] = {
        "value": 1.2, "semantics": "CALIBRATED_PROBABILITY", "calibration_ref": None,
    }
    report = validate_contract_instance(payload)
    assert report["validation_status"] == "FAIL"
    assert any(item["code"].startswith("SCHEMA_") for item in report["errors"])


def test_abstained_result_requires_a_reason_code():
    payload = _valid_result()
    payload["outputs"][0]["status"] = "ABSTAINED"
    report = validate_contract_instance(payload)
    assert "ABSTENTION_REASON_REQUIRED" in {item["code"] for item in report["errors"]}


def test_duplicate_json_keys_are_rejected_without_echoing_content(tmp_path):
    path = tmp_path / "duplicate.json"
    path.write_text('{"contract_type":"DATASET","contract_type":"IMAGE"}', encoding="utf-8")
    report = validate_contract_file(path)
    assert report["validation_status"] == "FAIL"
    assert report["errors"][0]["code"] == "JSON_DUPLICATE_KEY"
    assert "DATASET" not in str(report["errors"])


def test_non_finite_json_numbers_are_rejected(tmp_path):
    path = tmp_path / "non-finite.json"
    path.write_text('{"contract_type":"IMAGE","value":NaN}', encoding="utf-8")
    report = validate_contract_file(path)
    assert report["validation_status"] == "FAIL"
    assert report["errors"][0]["code"] == "JSON_INPUT_INVALID"


def test_package_schemas_match_repository_reference_schemas():
    packaged = ROOT / "src" / "oncoprecision" / "contract_schemas" / "v1"
    for name in ("common", "dataset", "image", "task", "experiment", "result"):
        assert (packaged / f"{name}.schema.json").read_bytes() == (
            SCHEMAS / f"{name}.schema.json"
        ).read_bytes()


def test_cli_validates_contract_file_and_emits_machine_readable_report(tmp_path, monkeypatch, capsys):
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps(_valid_dataset()), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["oncoprecision", "validate-contract", "--input", str(path)])
    from oncoprecision.cli import main
    assert main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["validation_status"] == "PASS"
    assert report["contract_type"] == "DATASET"


def test_cli_returns_two_for_invalid_contract(tmp_path, monkeypatch, capsys):
    path = tmp_path / "not-a-contract.json"
    path.write_text('{"contract_type":"NOPE"}', encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["oncoprecision", "validate-contract", "--input", str(path)])
    from oncoprecision.cli import main
    assert main() == 2
    report = json.loads(capsys.readouterr().out)
    assert report["validation_status"] == "FAIL"


def test_embedded_shared_schema_references_resolve_without_network():
    dataset = _valid_dataset()
    dataset["access"]["evidence_refs"] = [{
        "ref_id": "rights-evidence-001",
        "kind": "LICENSE_REVIEW",
        "sha256": _hash("a"),
    }]
    dataset_report = validate_contract_instance(dataset)
    assert dataset_report["validation_status"] == "PASS", dataset_report["errors"]

    result = _valid_result()
    result["artifacts"] = [{
        "artifact_id": "metrics-json",
        "role": "evaluation-report",
        "path": "artifacts/metrics.json",
        "media_type": "application/json",
        "sha256": _hash("b"),
        "byte_size": 256,
    }]
    result_report = validate_contract_instance(result)
    assert result_report["validation_status"] == "PASS", result_report["errors"]
