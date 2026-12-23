from __future__ import annotations

import hashlib
import json

import pytest

from oncoprecision.datasets.mammo_mx import COHORT_ARCHIVES
from oncoprecision.datasets.remote_split_cli import (
    RemoteSplitError,
    _build_remote_split_audit,
    _canonical_sha256,
    _validate_remote_audit_sidecars,
    build_remote_patient_split,
)


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _eligible_fixture(patient_count: int = 40):
    entries = []
    patient_ids = [f"p_{index:032x}" for index in range(patient_count)]
    for patient_index, patient in enumerate(patient_ids):
        # Multiple images per patient prove that splitting is patient-grouped,
        # not image-row-grouped.
        for view_index in range(2):
            entries.append({
                "image_sha256": _sha(f"image-{patient_index}-{view_index}"),
                "pixel_sha256": _sha(f"pixels-{patient_index}-{view_index}"),
                "patient_internal_id": patient,
                "patient_identity_source": "IMAGE_ID_PATIENT_TOKEN_HMAC",
            })
    manifest = {
        "schema_version": "1.0",
        "dataset_id": "mammo-mx-17740027",
        "source_version": "1.0.0",
        "admission_status": "ACCEPTED",
        "full_cohort_archive_coverage": True,
        "selected_cohort_archives": sorted(COHORT_ARCHIVES),
        "metadata_sha256": _sha("metadata"),
        "acquisition_manifest_sha256": _sha("acquisition"),
        "audit_implementation_manifest_sha256": _sha("implementation"),
        "audit_execution_config_sha256": _sha("execution-config"),
        "entries": entries,
    }
    manifest["manifest_sha256"] = _canonical_sha256(manifest)
    report = {
        "dataset_id": manifest["dataset_id"],
        "source_version": manifest["source_version"],
        "status": "CLASS_COVERAGE_INCOMPLETE",
        "admission_status": "ACCEPTED",
        "full_cohort_archive_coverage": True,
        "remote_fcm_eligible": True,
        "manifest_sha256": manifest["manifest_sha256"],
        "decoded_image_count": len(entries),
        "matched_image_count": len(entries),
        "patient_count": patient_count,
    }
    receipt = {
        "status": "COMPLETED",
        "run_id": "synthetic-remote-audit-run",
        "completed_image_count": len(entries),
        "manifest_sha256": manifest["manifest_sha256"],
        "remote_fcm_eligible": True,
        "full_cohort_archive_coverage": True,
        "source_mode": "REMOTE_HTTP_RANGE_MEMBER",
        "whole_archive_md5_verified": False,
        "audit_report_sha256": _canonical_sha256(report),
        "audit_implementation_manifest_sha256": manifest["audit_implementation_manifest_sha256"],
        "audit_execution_config_sha256": manifest["audit_execution_config_sha256"],
        "metadata_csv_sha256": manifest["metadata_sha256"],
        "acquisition_manifest_sha256": manifest["acquisition_manifest_sha256"],
    }
    return manifest, report, receipt, patient_count


def test_remote_patient_split_is_deterministic_and_patient_grouped():
    manifest, report, receipt, patient_count = _eligible_fixture()

    first = build_remote_patient_split(
        manifest=manifest,
        report=report,
        receipt=receipt,
        split_id="mammo-mx-fcm-seed-20261214",
        seed=20261214,
    )
    second = build_remote_patient_split(
        manifest=manifest,
        report=report,
        receipt=receipt,
        split_id="mammo-mx-fcm-seed-20261214",
        seed=20261214,
    )

    assert first == second
    assert first["dataset_manifest_sha256"] == manifest["manifest_sha256"]
    assert first["split_unit"] == "PATIENT"
    assert first["data_scope"] == "RESEARCH_COHORT"
    assert first["sealed_test_policy"] == "NO_TEST_ACCESS_BEFORE_FREEZE"
    assert len(first["groups"]) == patient_count
    assert len({item["group_sha256"] for item in first["groups"]}) == patient_count
    counts = {
        partition: sum(item["partition"] == partition for item in first["groups"])
        for partition in ("TRAIN", "VALIDATION", "TEST")
    }
    assert counts == {"TRAIN": 28, "VALIDATION": 6, "TEST": 6}
    assert set(item["partition"] for item in first["groups"]) == {
        "TRAIN", "VALIDATION", "TEST",
    }


def test_remote_patient_split_does_not_require_density_label_completeness():
    manifest, report, receipt, _ = _eligible_fixture()
    report["status"] = "CLASS_COVERAGE_INCOMPLETE"
    report["density_classifier_eligible"] = False
    receipt["audit_report_sha256"] = _canonical_sha256(report)
    split = build_remote_patient_split(
        manifest=manifest,
        report=report,
        receipt=receipt,
        split_id="fcm-only-cohort",
        seed=7,
    )
    assert split["split_unit"] == "PATIENT"


def test_remote_patient_split_fails_closed_when_fcm_audit_gate_is_missing():
    manifest, report, receipt, _ = _eligible_fixture()
    report["remote_fcm_eligible"] = False
    with pytest.raises(
        RemoteSplitError,
        match="REMOTE_SPLIT_AUDIT_REPORT_NOT_FCM_ELIGIBLE",
    ):
        build_remote_patient_split(
            manifest=manifest,
            report=report,
            receipt=receipt,
            split_id="blocked",
            seed=7,
        )


def test_remote_patient_split_rejects_manifest_source_hash_drift():
    manifest, report, receipt, _ = _eligible_fixture()
    manifest["entries"][0]["patient_internal_id"] = "p_" + "f" * 32
    with pytest.raises(
        RemoteSplitError,
        match="REMOTE_SPLIT_DATASET_MANIFEST_NOT_ELIGIBLE",
    ):
        build_remote_patient_split(
            manifest=manifest,
            report=report,
            receipt=receipt,
            split_id="blocked",
            seed=7,
        )


def test_remote_patient_split_requires_minimum_patient_support():
    manifest, report, receipt, _ = _eligible_fixture(patient_count=19)
    with pytest.raises(
        RemoteSplitError,
        match="REMOTE_SPLIT_INSUFFICIENT_PATIENTS",
    ):
        build_remote_patient_split(
            manifest=manifest,
            report=report,
            receipt=receipt,
            split_id="too-small",
            seed=7,
            minimum_patients=20,
        )



def _write_json(path, value):
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return path


def test_remote_split_validates_aime_acquisition_implementation_and_execution_sidecars(tmp_path):
    manifest, report, receipt, _ = _eligible_fixture()
    implementation = {"schema_version": "1.0", "module_sha256": {"remote": _sha("code")}}
    implementation["manifest_sha256"] = _canonical_sha256(implementation)
    execution = {"schema_version": "1.0", "range_chunk_bytes": 1048576}
    execution["config_sha256"] = _canonical_sha256(execution)
    acquisition = {
        "schema_version": "1.0",
        "record_id": 17740027,
        "doi": "10.5281/zenodo.17740027",
        "version": "1.0.0",
        "metadata_csv_sha256": manifest["metadata_sha256"],
        "implementation_manifest_sha256": implementation["manifest_sha256"],
        "execution_config_sha256": execution["config_sha256"],
        "scope": sorted(COHORT_ARCHIVES),
        "data_stored_in_git": False,
        "full_archive_downloaded": False,
        "whole_archive_md5_verified": False,
        "transfer_mode": "SELECTIVE_HTTP_RANGE_MEMBER_ONLY",
    }
    acquisition["manifest_sha256"] = _canonical_sha256(acquisition)
    acquisition_path = _write_json(tmp_path / "acquisition.json", acquisition)
    implementation_path = _write_json(tmp_path / "implementation.json", implementation)
    execution_path = _write_json(tmp_path / "execution.json", execution)
    manifest["acquisition_manifest_sha256"] = hashlib.sha256(acquisition_path.read_bytes()).hexdigest()
    manifest["audit_implementation_manifest_sha256"] = implementation["manifest_sha256"]
    manifest["audit_execution_config_sha256"] = execution["config_sha256"]
    manifest.pop("manifest_sha256")
    manifest["manifest_sha256"] = _canonical_sha256(manifest)
    receipt["manifest_sha256"] = manifest["manifest_sha256"]
    receipt["audit_implementation_manifest_sha256"] = implementation["manifest_sha256"]
    receipt["audit_execution_config_sha256"] = execution["config_sha256"]
    receipt["acquisition_manifest_sha256"] = manifest["acquisition_manifest_sha256"]
    report["manifest_sha256"] = manifest["manifest_sha256"]
    report["audit_implementation_manifest_sha256"] = implementation["manifest_sha256"]
    report["audit_execution_config_sha256"] = execution["config_sha256"]
    receipt["audit_report_sha256"] = _canonical_sha256(report)

    report_hashes = _validate_remote_audit_sidecars(
        manifest=manifest,
        receipt=receipt,
        acquisition_path=acquisition_path,
        implementation_path=implementation_path,
        execution_config_path=execution_path,
    )
    assert report_hashes["acquisition_manifest_sha256"] == manifest["acquisition_manifest_sha256"]
    assert report_hashes["implementation_manifest_sha256"] == implementation["manifest_sha256"]
    assert report_hashes["execution_config_sha256"] == execution["config_sha256"]


def test_remote_split_audit_is_computed_without_local_intake_or_pixel_files(tmp_path):
    manifest, report, receipt, _ = _eligible_fixture()
    split = build_remote_patient_split(
        manifest=manifest,
        report=report,
        receipt=receipt,
        split_id="remote-split-audit-test",
        seed=19,
    )
    split_path = tmp_path / "split.json"
    split_path.write_text(json.dumps(split, sort_keys=True, indent=2) + "\\n", encoding="utf-8")
    split_sha = hashlib.sha256(split_path.read_bytes()).hexdigest()
    audit = _build_remote_split_audit(
        manifest=manifest,
        split=split,
        split_file_sha256=split_sha,
    )
    assert audit["audit_status"] == "PASS"
    assert audit["source_group_coverage"] == "EXACT"
    assert audit["patient_overlap_count"] == 0
    assert audit["dicom_pixels_read"] is False
    assert audit["sealed_test_access"] == "NOT_ACCESSED"
