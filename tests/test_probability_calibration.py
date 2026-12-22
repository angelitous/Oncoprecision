from __future__ import annotations

import numpy as np
import pytest

from oncoprecision.training.calibration import (
    ProbabilityCalibrationError,
    apply_temperature_scaling,
    fit_temperature_scaling,
    validate_calibration_report,
)


def _validation_fixture():
    labels = np.tile(np.arange(4, dtype=np.int64), 20)
    probabilities = np.full((labels.size, 4), 0.08, dtype=np.float64)
    probabilities[np.arange(labels.size), labels] = 0.76
    probabilities /= probabilities.sum(axis=1, keepdims=True)
    # Two images per pseudonymous validation patient; no raw identifier is persisted.
    patients = np.asarray([f"p_{index // 2:032x}" for index in range(labels.size)])
    return labels, probabilities, patients


def _hashes():
    return {
        "dataset_manifest_sha256": "a" * 64,
        "split_manifest_sha256": "b" * 64,
        "model_sha256": "c" * 64,
        "protocol_sha256": "d" * 64,
    }


def test_temperature_calibration_fits_on_validation_and_binds_provenance():
    labels, probabilities, patients = _validation_fixture()
    result = fit_temperature_scaling(
        probabilities,
        labels,
        patients,
        partition="VALIDATION_CALIBRATION_HOLDOUT",
        **_hashes(),
    )

    assert result.status in {"CALIBRATED", "CALIBRATION_NOT_IMPROVED"}
    assert 0.05 <= result.temperature <= 20.0
    assert result.report["fit_partition"] == "VALIDATION_CALIBRATION_HOLDOUT"
    assert result.report["validation_patient_count"] == 40
    assert result.report["sample_count"] == 80
    assert result.report["dataset_manifest_sha256"] == "a" * 64
    assert validate_calibration_report(result.report) == []
    assert all(patient not in str(result.report) for patient in patients)


def test_temperature_scaling_preserves_probability_simplex():
    probabilities = np.asarray([[0.7, 0.2, 0.05, 0.05], [0.1, 0.2, 0.3, 0.4]])
    calibrated = apply_temperature_scaling(probabilities, temperature=1.7)

    assert calibrated.shape == probabilities.shape
    assert np.isfinite(calibrated).all()
    assert np.all(calibrated >= 0.0)
    assert np.allclose(calibrated.sum(axis=1), 1.0, atol=1e-10)


@pytest.mark.parametrize("partition", ["TRAIN", "TEST", "SEALED_TEST", "VALIDATION", "test"])
def test_temperature_calibration_rejects_non_validation_partition(partition):
    labels, probabilities, patients = _validation_fixture()

    with pytest.raises(
        ProbabilityCalibrationError,
        match="CALIBRATION_REQUIRES_DISJOINT_VALIDATION_HOLDOUT",
    ):
        fit_temperature_scaling(
            probabilities,
            labels,
            patients,
            partition=partition,
            **_hashes(),
        )


def test_small_validation_cohort_does_not_claim_calibration():
    labels, probabilities, patients = _validation_fixture()
    result = fit_temperature_scaling(
        probabilities[:8],
        labels[:8],
        patients[:8],
        partition="VALIDATION_CALIBRATION_HOLDOUT",
        **_hashes(),
    )

    assert result.status == "NOT_CALIBRATED_INSUFFICIENT_VALIDATION_COHORT"
    assert result.temperature == 1.0
    assert result.report["temperature"] == 1.0
    assert validate_calibration_report(result.report) == []


def test_invalid_probability_matrix_is_rejected():
    labels, probabilities, patients = _validation_fixture()
    invalid = probabilities.copy()
    invalid[0, 0] = 1.5

    with pytest.raises(ProbabilityCalibrationError, match="CALIBRATION_PROBABILITIES_INVALID"):
        fit_temperature_scaling(
            invalid,
            labels,
            patients,
            partition="VALIDATION_CALIBRATION_HOLDOUT",
            **_hashes(),
        )


def test_calibration_report_rejects_hash_tampering_and_non_validation_fit():
    labels, probabilities, patients = _validation_fixture()
    result = fit_temperature_scaling(
        probabilities,
        labels,
        patients,
        partition="VALIDATION_CALIBRATION_HOLDOUT",
        **_hashes(),
    )
    changed = dict(result.report)
    changed["model_sha256"] = "not-a-hash"
    changed["fit_partition"] = "TEST"

    errors = validate_calibration_report(changed)
    assert "CALIBRATION_REPORT_PARTITION_INVALID" in errors
    assert "CALIBRATION_REPORT_MODEL_SHA256_INVALID" in errors
