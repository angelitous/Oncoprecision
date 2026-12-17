from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)
from oncoprecision.training.bcqe_fcm import (
    BCQEFuzzyTrainingError,
    _adjusted_rand_index,
    _aggregate_summaries,
    _fit_variant,
    _infer_image,
    _require_mammo_mx_fcm_source_ready,
    create_unsupervised_patient_splits,
)

ROOT = Path(__file__).resolve().parents[1]


def _accepted_mammo_record() -> DatasetRecord:
    return DatasetRecord(
        dataset_id="mammo-mx-17740027",
        name="Mammo-MX synthetic source-gate fixture",
        source="Synthetic test; no patient data",
        version="1.0.0",
        license_id="cc-by-4.0",
        license_reference="https://creativecommons.org/licenses/by/4.0/",
        modality="MG",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
        rights_holder="Synthetic fixture",
        permitted_use_scope="Software tests only",
        redistribution_conditions="No source data",
        research_restrictions="No patient data",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.SYNTHETIC_NO_PATIENT_DATA,
        authorization_date="2026-12-16",
        authorization_evidence_reference="local://synthetic-test",
        responsible_for_intake="automated test",
    )


def test_unsupervised_split_is_deterministic_patient_only_and_complete():
    patients = [f"p_{index:032x}" for index in range(1, 41)]
    first = create_unsupervised_patient_splits(patients, seed=17)
    second = create_unsupervised_patient_splits(patients, seed=17)

    assert first == second
    assert set(first) == {"train", "validation", "test"}
    flattened = [patient for values in first.values() for patient in values]
    assert len(flattened) == len(set(flattened))
    assert set(flattened) == set(patients)
    assert len(first["train"]) + len(first["validation"]) + len(first["test"]) == 40


def test_unsupervised_split_rejects_duplicate_patient_pseudonyms():
    patients = [f"p_{index:032x}" for index in range(1, 21)]
    patients[-1] = patients[0]
    try:
        create_unsupervised_patient_splits(patients, seed=5)
    except ValueError as exc:
        assert "unique" in str(exc)
    else:
        raise AssertionError("Duplicate patient pseudonyms must be rejected.")


def test_adjusted_rand_index_is_permutation_invariant():
    reference = np.array([0, 0, 0, 1, 1, 1, 2, 2, 2])
    permuted = np.array([2, 2, 2, 0, 0, 0, 1, 1, 1])
    unrelated = np.array([0, 1, 0, 1, 0, 1, 0, 1, 0])

    assert _adjusted_rand_index(reference, reference) == 1.0
    assert _adjusted_rand_index(reference, permuted) == 1.0
    assert _adjusted_rand_index(reference, unrelated) < 0.5


def test_b0_fcm_fits_centers_and_reports_seed_stability():
    rng = np.random.default_rng(21)
    features = np.concatenate((
        rng.normal(0.15, 0.025, size=(500, 1)),
        rng.normal(0.85, 0.025, size=(500, 1)),
    ))
    model, runtime = _fit_variant(
        "B0",
        features,
        seed=13,
        max_iter=80,
        stability_repeats=3,
    )

    assert model["method"] == "B0"
    assert model["cluster_count"] == 2
    assert model["converged"] is True
    assert model["stability_ari_vs_primary_mean"] is not None
    assert model["stability_ari_vs_primary_mean"] > 0.95
    assert runtime["centers"].shape == (2, 1)
    assert runtime["centers"][0, 0] < runtime["centers"][1, 0]


def test_b1_inference_writes_downsampled_membership_and_validity_maps(tmp_path):
    rng = np.random.default_rng(31)
    intensity = np.zeros((64, 64), dtype=np.float32)
    intensity[:, :32] = rng.normal(0.15, 0.02, size=(64, 32))
    intensity[:, 32:] = rng.normal(0.85, 0.02, size=(64, 32))
    intensity = np.clip(intensity, 0.0, 1.0)
    local_mean = intensity.copy()
    local_std = np.full_like(intensity, 0.04)
    valid = np.ones((64, 64), dtype=bool)
    valid[:2, :2] = False

    training_features = np.column_stack((
        intensity.ravel(),
        local_mean.ravel(),
        local_std.ravel(),
    ))
    model, runtime = _fit_variant(
        "B1",
        training_features,
        seed=7,
        max_iter=60,
        stability_repeats=2,
    )
    summary = _infer_image(
        "B1",
        runtime,
        (intensity, local_mean, local_std, valid),
        image_sha256="a" * 64,
        split_name="validation",
        batch_pixels=512,
        uncertain_threshold=0.80,
        selected_for_map=True,
        map_side=32,
        output_root=tmp_path,
    )

    map_info = summary["membership_preview"]
    memberships = np.load(tmp_path / map_info["path"], allow_pickle=False)
    valid_map = np.load(tmp_path / map_info["valid_mask_path"], allow_pickle=False).astype(bool)
    assert memberships.shape == (32, 32, 2)
    assert valid_map.shape == (32, 32)
    assert np.isfinite(memberships).all()
    assert np.allclose(memberships[valid_map].sum(axis=1), 1.0, atol=2e-3)
    assert summary["split"] == "validation"
    assert 0.0 <= summary["uncertain_pixel_fraction"] <= 1.0
    assert model["feature_names"] == [
        "modality_intensity_normalized",
        "local_mean_31px",
        "local_standard_deviation_31px",
    ]


def test_summary_aggregation_is_weighted_by_valid_pixel_count():
    summaries = [
        {
            "valid_pixel_count": 100,
            "cluster_0_fraction": 0.8,
            "cluster_1_fraction": 0.2,
            "uncertain_pixel_fraction": 0.1,
            "mean_normalized_membership_entropy": 0.2,
        },
        {
            "valid_pixel_count": 300,
            "cluster_0_fraction": 0.2,
            "cluster_1_fraction": 0.8,
            "uncertain_pixel_fraction": 0.3,
            "mean_normalized_membership_entropy": 0.4,
        },
    ]
    result = _aggregate_summaries(summaries)
    assert result["valid_pixel_count"] == 400
    assert result["cluster_0_fraction"] == 0.35
    assert result["cluster_1_fraction"] == 0.65
    assert result["uncertain_pixel_fraction"] == 0.25
    assert result["mean_normalized_membership_entropy"] == 0.35



def test_fcm_input_metadata_manifest_is_rehashed_before_execution(tmp_path):
    import hashlib
    import json

    from oncoprecision.training.bcqe_fcm import (
        BCQEFuzzyTrainingError,
        _verify_source_metadata_inputs,
    )

    metadata = tmp_path / "Metadata.csv"
    metadata.write_text("ImageID,Breast Density\nsynthetic,D1\n", encoding="utf-8")
    acquisition = {
        "record_id": 17740027,
        "doi": "10.5281/zenodo.17740027",
        "version": "1.0.0",
        "license": "cc-by-4.0",
        "data_stored_in_git": False,
        "files": [{"filename": "Metadata.csv"}],
    }
    acquisition_path = tmp_path / "mammo_mx_acquisition_manifest.json"
    acquisition_path.write_text(json.dumps(acquisition), encoding="utf-8")
    manifest = {
        "source_version": "1.0.0",
        "license_id": "cc-by-4.0",
        "acquisition_manifest_sha256": hashlib.sha256(acquisition_path.read_bytes()).hexdigest(),
        "metadata_sha256": hashlib.sha256(metadata.read_bytes()).hexdigest(),
    }
    result = _verify_source_metadata_inputs(tmp_path, manifest)
    assert result["metadata_sha256"] == manifest["metadata_sha256"]
    assert result["acquisition_manifest_sha256"] == manifest["acquisition_manifest_sha256"]

    metadata.write_text("ImageID,Breast Density\nchanged,D4\n", encoding="utf-8")
    try:
        _verify_source_metadata_inputs(tmp_path, manifest)
    except BCQEFuzzyTrainingError as exc:
        assert str(exc) == "METADATA_CSV_HASH_CHANGED_AFTER_AUDIT"
    else:
        raise AssertionError("A stale metadata file must block the FCM workflow.")



def test_fcm_audit_accepts_integrity_complete_cohort_without_all_density_classes(tmp_path):
    import json

    from oncoprecision.training.bcqe_fcm import _verify_audit_report

    manifest = {
        "manifest_sha256": "a" * 64,
        "entries": [{}, {}, {}],
    }
    report = {
        "dataset_id": "mammo-mx-17740027",
        "status": "CLASS_COVERAGE_INCOMPLETE",
        "training_eligible": False,
        "full_cohort_archive_coverage": True,
        "manifest_sha256": "a" * 64,
        "admission_status": "ACCEPTED",
        "matched_image_count": 3,
        "decoded_image_count": 3,
        "patient_count": 24,
    }
    (tmp_path / "bcqe_density_audit_report.json").write_text(
        json.dumps(report),
        encoding="utf-8",
    )

    verified = _verify_audit_report(tmp_path, manifest)
    assert verified["status"] == "CLASS_COVERAGE_INCOMPLETE"
    assert verified["training_eligible"] is False


def test_fcm_source_resolver_hashes_only_selected_train_validation_patient_files(
    tmp_path, monkeypatch
):
    import hashlib
    from pathlib import Path

    from oncoprecision.intake.engine import _internal_id, patient_pseudonym_from_source_token
    from oncoprecision.training import bcqe_fcm

    identity_key = b"synthetic-test-identity-key-material-32-bytes"
    dicom_root = tmp_path / "dicom"
    dicom_root.mkdir()
    train_image_id = "000001_R_CC_B1_D1"
    test_image_id = "000002_L_MLO_B3_D3"
    train_path = dicom_root / f"{train_image_id}.dcm"
    test_path = dicom_root / f"{test_image_id}.dcm"
    train_bytes = b"synthetic train image bytes"
    test_bytes = b"synthetic sealed test image bytes"
    train_path.write_bytes(train_bytes)
    test_path.write_bytes(test_bytes)

    source_patient_id = f"{bcqe_fcm.DATASET_ID}\\x00{'000001'}"
    expected_aime = _internal_id(
        identity_key,
        "patient",
        f"source-override\\x00source-override\\x00{source_patient_id}",
    )
    train_patient = patient_pseudonym_from_source_token(
        identity_key, dataset_id=bcqe_fcm.DATASET_ID, source_token="000001"
    )
    assert train_patient == expected_aime
    test_patient = patient_pseudonym_from_source_token(
        identity_key, dataset_id=bcqe_fcm.DATASET_ID, source_token="000002"
    )
    assert bcqe_fcm._patient_pseudonym_from_image_id(
        train_image_id,
        identity_key,
    ) == train_patient
    entries = [
        {
            "image_sha256": hashlib.sha256(train_bytes).hexdigest(),
            "patient_internal_id": train_patient,
        },
        {
            "image_sha256": hashlib.sha256(test_bytes).hexdigest(),
            "patient_internal_id": test_patient,
        },
    ]

    hashed_paths: list[Path] = []
    original_hash = bcqe_fcm._sha256_file

    def track_hash(path: Path) -> str:
        hashed_paths.append(Path(path))
        return original_hash(Path(path))

    monkeypatch.setattr(bcqe_fcm, "_sha256_file", track_hash)
    resolved = bcqe_fcm._resolve_source_images(
        tmp_path,
        entries,
        selected_patient_ids={train_patient},
        identity_key=identity_key,
    )

    assert resolved == {entries[0]["image_sha256"]: train_path}
    assert hashed_paths == [train_path]
    assert test_path not in hashed_paths


def test_fcm_audit_rejects_partial_source_acquisition_even_for_unsupervised_task(tmp_path):
    import json

    from oncoprecision.training.bcqe_fcm import (
        BCQEFuzzyTrainingError,
        _verify_audit_report,
    )

    manifest = {"manifest_sha256": "b" * 64, "entries": [{}]}
    report = {
        "dataset_id": "mammo-mx-17740027",
        "status": "PILOT_ONLY",
        "training_eligible": False,
        "full_cohort_archive_coverage": False,
        "manifest_sha256": "b" * 64,
        "admission_status": "ACCEPTED",
        "matched_image_count": 1,
        "decoded_image_count": 1,
        "patient_count": 1,
    }
    (tmp_path / "bcqe_density_audit_report.json").write_text(
        json.dumps(report),
        encoding="utf-8",
    )
    try:
        _verify_audit_report(tmp_path, manifest)
    except BCQEFuzzyTrainingError as exc:
        assert str(exc) == "DATASET_AUDIT_REPORT_NOT_ELIGIBLE_FOR_FCM"
    else:
        raise AssertionError("A partial source acquisition must remain blocked.")


def test_direct_fcm_source_gate_blocks_audit_only_mammo_even_with_all_evidence(tmp_path):
    record = tmp_path / "accepted-record.json"
    record.write_text(json.dumps(_accepted_mammo_record().to_dict()), encoding="utf-8")
    evidence = {
        "source_access_verified": True,
        "source_integrity_verified": True,
        "rights_and_license_reviewed": True,
        "local_authorization_approved": True,
        "privacy_and_deidentification_reviewed": True,
        "patient_linkage_verified": True,
        "patient_grouped_partition_verified": True,
    }
    with pytest.raises(
        BCQEFuzzyTrainingError,
        match="FCM_SOURCE_PREFLIGHT_BLOCKED:BLOCKED_SOURCE_ADAPTER_NOT_TRAINING_READY",
    ):
        _require_mammo_mx_fcm_source_ready(
            repository_root=ROOT,
            dataset_record_path=record,
            evidence=evidence,
        )
