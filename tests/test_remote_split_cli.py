from __future__ import annotations

import hashlib
import json

import pytest

from oncoprecision.datasets.remote_split_cli import (
    RemoteSplitError,
    _canonical_sha256,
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
