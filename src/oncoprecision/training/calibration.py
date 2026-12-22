"""Validation-holdout-only probability calibration for research classifiers."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
from typing import Any, Mapping

import numpy as np
from scipy.optimize import minimize_scalar
from scipy.special import logsumexp, softmax

from oncoprecision.training.metrics import classification_metrics


class ProbabilityCalibrationError(ValueError):
    """Calibration inputs or provenance violated the frozen contract."""


@dataclass(frozen=True)
class TemperatureCalibration:
    status: str
    temperature: float
    report: dict[str, Any]


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _validate_probabilities(
    probabilities: np.ndarray, labels: np.ndarray, *, class_count: int
) -> tuple[np.ndarray, np.ndarray]:
    probs = np.asarray(probabilities, dtype=np.float64)
    targets = np.asarray(labels, dtype=np.int64).reshape(-1)
    if probs.ndim != 2 or probs.shape != (targets.size, class_count) or targets.size == 0:
        raise ProbabilityCalibrationError("CALIBRATION_ARRAY_SHAPE_INVALID")
    if (
        not np.isfinite(probs).all()
        or np.any(probs < 0.0)
        or np.any(probs > 1.0)
        or not np.allclose(probs.sum(axis=1), 1.0, atol=1e-5)
    ):
        raise ProbabilityCalibrationError("CALIBRATION_PROBABILITIES_INVALID")
    if not np.isin(targets, np.arange(class_count)).all():
        raise ProbabilityCalibrationError("CALIBRATION_LABEL_OUT_OF_RANGE")
    return probs, targets


def apply_temperature_scaling(probabilities: np.ndarray, temperature: float) -> np.ndarray:
    """Apply one scalar temperature while retaining the class order/ranking."""
    probs = np.asarray(probabilities, dtype=np.float64)
    if (
        probs.ndim != 2 or probs.shape[0] == 0 or probs.shape[1] < 2
        or not np.isfinite(probs).all()
        or np.any(probs < 0.0) or np.any(probs > 1.0)
        or not np.allclose(probs.sum(axis=1), 1.0, atol=1e-5)
    ):
        raise ProbabilityCalibrationError("CALIBRATION_PROBABILITIES_INVALID")
    if not math.isfinite(float(temperature)) or not 0.05 <= float(temperature) <= 20.0:
        raise ProbabilityCalibrationError("CALIBRATION_TEMPERATURE_OUT_OF_RANGE")
    logits = np.log(np.clip(probs, 1e-12, 1.0))
    result = softmax(logits / float(temperature), axis=1)
    if not np.isfinite(result).all():
        raise ProbabilityCalibrationError("CALIBRATED_PROBABILITIES_NONFINITE")
    return result


def _nll(logits: np.ndarray, labels: np.ndarray) -> float:
    return float(np.mean(logsumexp(logits, axis=1) - logits[np.arange(labels.size), labels]))


def fit_temperature_scaling(
    probabilities: np.ndarray,
    labels: np.ndarray,
    patient_ids: np.ndarray,
    *,
    partition: str,
    dataset_manifest_sha256: str,
    split_manifest_sha256: str,
    model_sha256: str,
    protocol_sha256: str,
    min_validation_patients: int = 10,
    min_validation_samples: int = 20,
    class_names: tuple[str, ...] = ("D1", "D2", "D3", "D4"),
) -> TemperatureCalibration:
    """Fit only on a patient-disjoint calibration holdout inside validation."""
    if partition != "VALIDATION_CALIBRATION_HOLDOUT":
        raise ProbabilityCalibrationError("CALIBRATION_REQUIRES_DISJOINT_VALIDATION_HOLDOUT")
    hashes = {
        "dataset_manifest_sha256": dataset_manifest_sha256,
        "split_manifest_sha256": split_manifest_sha256,
        "model_sha256": model_sha256,
        "protocol_sha256": protocol_sha256,
    }
    for name, value in hashes.items():
        if (
            not isinstance(value, str) or len(value) != 64
            or any(char not in "0123456789abcdef" for char in value)
        ):
            raise ProbabilityCalibrationError(f"CALIBRATION_{name.upper()}_INVALID")
    if min_validation_patients < 2 or min_validation_samples < 2:
        raise ProbabilityCalibrationError("CALIBRATION_MINIMUM_SAMPLE_POLICY_INVALID")
    if not isinstance(class_names, tuple) or len(class_names) < 2:
        raise ProbabilityCalibrationError("CALIBRATION_CLASS_NAMES_INVALID")

    probs, targets = _validate_probabilities(probabilities, labels, class_count=len(class_names))
    patients = np.asarray(patient_ids, dtype=str).reshape(-1)
    if patients.size != targets.size or any(not item for item in patients):
        raise ProbabilityCalibrationError("CALIBRATION_PATIENT_LINKAGE_INVALID")
    unique_patients = sorted(set(patients.tolist()))
    patient_set_sha256 = _sha256_text("\n".join(unique_patients))
    before_metrics = classification_metrics(targets, probs, class_names=class_names)

    if (
        len(unique_patients) < min_validation_patients
        or targets.size < min_validation_samples
        or len(np.unique(targets)) < 2
    ):
        report = {
            "schema_version": "1.0",
            "calibration_id": "temperature-scaling-v1",
            "status": "NOT_CALIBRATED_INSUFFICIENT_VALIDATION_COHORT",
            "method": "SCALAR_TEMPERATURE_SCALING",
            "fit_partition": "VALIDATION_CALIBRATION_HOLDOUT",
            "temperature": 1.0,
            "sample_count": int(targets.size),
            "validation_patient_count": int(len(unique_patients)),
            "validation_patient_set_sha256": patient_set_sha256,
            **hashes,
            "class_names": list(class_names),
            "validation_metrics_before": before_metrics,
            "validation_metrics_after": before_metrics,
            "limitations": [
                "Minimum calibration patient/image support was not met.",
                "The identity temperature is not evidence of successful calibration.",
                "The sealed-test partition was not used.",
            ],
        }
        return TemperatureCalibration(report["status"], 1.0, report)

    logits = np.log(np.clip(probs, 1e-12, 1.0))
    baseline = _nll(logits, targets)

    def objective(log_temperature: float) -> float:
        return _nll(logits / math.exp(log_temperature), targets)

    fitted = minimize_scalar(
        objective,
        method="bounded",
        bounds=(math.log(0.05), math.log(20.0)),
        options={"xatol": 1e-6, "maxiter": 500},
    )
    if not fitted.success or not math.isfinite(float(fitted.fun)):
        raise ProbabilityCalibrationError("CALIBRATION_OPTIMIZATION_FAILED")
    candidate_temperature = float(math.exp(float(fitted.x)))
    if not 0.05 <= candidate_temperature <= 20.0:
        raise ProbabilityCalibrationError("CALIBRATION_TEMPERATURE_OUT_OF_RANGE")

    improved = float(fitted.fun) < baseline - 1e-8
    temperature = candidate_temperature if improved else 1.0
    after_probabilities = apply_temperature_scaling(probs, temperature) if improved else probs
    after_metrics = classification_metrics(targets, after_probabilities, class_names=class_names)
    after_nll = _nll(logits / temperature, targets)
    status = "CALIBRATED" if improved else "CALIBRATION_NOT_IMPROVED"
    report = {
        "schema_version": "1.0",
        "calibration_id": "temperature-scaling-v1",
        "status": status,
        "method": "SCALAR_TEMPERATURE_SCALING",
        "fit_partition": "VALIDATION_CALIBRATION_HOLDOUT",
        "temperature": temperature,
        "sample_count": int(targets.size),
        "validation_patient_count": int(len(unique_patients)),
        "validation_patient_set_sha256": patient_set_sha256,
        **hashes,
        "class_names": list(class_names),
        "validation_negative_log_likelihood_before": baseline,
        "validation_negative_log_likelihood_after": after_nll,
        "validation_metrics_before": before_metrics,
        "validation_metrics_after": after_metrics,
        "limitations": [
            "Calibration fits only on a patient-disjoint holdout carved from validation.",
            "Model-selection patients and calibration-holdout patients are disjoint.",
            "Before/after metrics on the calibration holdout are fit-set diagnostics, not independent performance estimates.",
            "The sealed test is not used to fit, select or tune the calibrator; its single post-freeze evaluation is the final internal estimate.",
            "Temperature scaling adjusts confidence, not ranking or the learned representation.",
            "Calibration is specific to this task, dataset version, model and protocol.",
            "This report is not clinical calibration or medical-device authorization.",
        ],
    }
    return TemperatureCalibration(status, temperature, report)


def validate_calibration_report(
    report: Mapping[str, Any],
    *,
    expected_partition: str = "VALIDATION_CALIBRATION_HOLDOUT",
) -> list[str]:
    if not isinstance(report, Mapping):
        return ["CALIBRATION_REPORT_NOT_OBJECT"]
    required = {
        "schema_version", "calibration_id", "status", "method", "fit_partition",
        "temperature", "sample_count", "validation_patient_count",
        "validation_patient_set_sha256", "dataset_manifest_sha256",
        "split_manifest_sha256", "model_sha256", "protocol_sha256",
        "class_names", "validation_metrics_before", "validation_metrics_after", "limitations",
    }
    errors: list[str] = []
    if not required.issubset(report.keys()):
        errors.append("CALIBRATION_REPORT_FIELDS_MISSING")
    if report.get("schema_version") != "1.0":
        errors.append("CALIBRATION_REPORT_SCHEMA_UNSUPPORTED")
    if report.get("fit_partition") != expected_partition or expected_partition != "VALIDATION_CALIBRATION_HOLDOUT":
        errors.append("CALIBRATION_REPORT_PARTITION_INVALID")
    if report.get("method") != "SCALAR_TEMPERATURE_SCALING":
        errors.append("CALIBRATION_REPORT_METHOD_INVALID")
    if report.get("status") not in {
        "CALIBRATED", "CALIBRATION_NOT_IMPROVED",
        "NOT_CALIBRATED_INSUFFICIENT_VALIDATION_COHORT",
    }:
        errors.append("CALIBRATION_REPORT_STATUS_INVALID")
    temperature = report.get("temperature")
    if (
        not isinstance(temperature, (int, float)) or isinstance(temperature, bool)
        or not math.isfinite(float(temperature))
        or not 0.05 <= float(temperature) <= 20.0
    ):
        errors.append("CALIBRATION_REPORT_TEMPERATURE_INVALID")
    for field in (
        "dataset_manifest_sha256", "split_manifest_sha256", "model_sha256",
        "protocol_sha256", "validation_patient_set_sha256",
    ):
        value = report.get(field)
        if (
            not isinstance(value, str) or len(value) != 64
            or any(char not in "0123456789abcdef" for char in value)
        ):
            errors.append(f"CALIBRATION_REPORT_{field.upper()}_INVALID")
    if not isinstance(report.get("limitations"), list) or not report["limitations"]:
        errors.append("CALIBRATION_REPORT_LIMITATIONS_INVALID")
    if report.get("status") != "CALIBRATED" and temperature != 1.0:
        errors.append("UNCALIBRATED_REPORT_MUST_USE_IDENTITY_TEMPERATURE")
    return errors
