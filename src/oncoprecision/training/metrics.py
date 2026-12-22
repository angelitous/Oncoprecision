"""Ordinal-aware multi-class metrics and patient-cluster bootstrap."""
from __future__ import annotations
from typing import Any

import numpy as np


def confusion_matrix_ordinal(labels: np.ndarray, predictions: np.ndarray, classes: int = 4) -> np.ndarray:
    y = np.asarray(labels, dtype=np.int64).ravel()
    p = np.asarray(predictions, dtype=np.int64).ravel()
    if not y.size or y.shape != p.shape:
        raise ValueError("labels and predictions must be non-empty and equally sized.")
    if not np.isin(y, np.arange(classes)).all() or not np.isin(p, np.arange(classes)).all():
        raise ValueError("class labels are outside the declared ordinal range.")
    matrix = np.zeros((classes, classes), dtype=np.int64)
    np.add.at(matrix, (y, p), 1)
    return matrix


def quadratic_weighted_kappa(confusion: np.ndarray) -> float | None:
    matrix = np.asarray(confusion, dtype=np.float64)
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1] or matrix.shape[0] < 2:
        raise ValueError("confusion matrix must be square with at least two classes.")
    total = float(matrix.sum())
    if total <= 0 or not np.isfinite(matrix).all() or np.any(matrix < 0):
        raise ValueError("confusion matrix must contain finite non-negative counts.")
    observed = matrix / total
    actual = observed.sum(axis=1)
    predicted = observed.sum(axis=0)
    expected = np.outer(actual, predicted)
    classes = matrix.shape[0]
    weights = (
        (np.arange(classes)[:, None] - np.arange(classes)[None, :]) ** 2
    ) / float((classes - 1) ** 2)
    denominator = float(np.sum(weights * expected))
    if denominator == 0:
        return None
    numerator = float(np.sum(weights * observed))
    return float(1.0 - numerator / denominator)


def expected_calibration_error(
    probabilities: np.ndarray, labels: np.ndarray, bins: int = 15
) -> float:
    probs = np.asarray(probabilities, dtype=np.float64)
    y = np.asarray(labels, dtype=np.int64).ravel()
    if probs.ndim != 2 or probs.shape[0] != y.size or y.size == 0:
        raise ValueError("probabilities must be N x C and align with labels.")
    if bins < 2 or not np.isfinite(probs).all() or np.any(probs < 0):
        raise ValueError("probabilities or calibration-bin count are invalid.")
    if not np.allclose(probs.sum(axis=1), 1.0, atol=1e-5):
        raise ValueError("each probability row must sum to one.")
    confidence = probs.max(axis=1)
    prediction = probs.argmax(axis=1)
    correctness = prediction == y
    edges = np.linspace(0.0, 1.0, bins + 1)
    error = 0.0
    for index in range(bins):
        selected = (confidence >= edges[index]) & (
            confidence <= edges[index + 1] if index == bins - 1
            else confidence < edges[index + 1]
        )
        if selected.any():
            error += float(selected.mean()) * abs(
                float(correctness[selected].mean()) - float(confidence[selected].mean())
            )
    return float(error)


def classification_metrics(
    labels: np.ndarray, probabilities: np.ndarray, class_names: tuple[str, ...] = ("A", "B", "C", "D")
) -> dict[str, Any]:
    y = np.asarray(labels, dtype=np.int64).ravel()
    probs = np.asarray(probabilities, dtype=np.float64)
    classes = len(class_names)
    if not y.size or probs.shape != (y.size, classes):
        raise ValueError("labels and probabilities must align with the declared class set.")
    if not np.isfinite(probs).all() or np.any(probs < 0) or np.any(probs > 1):
        raise ValueError("probabilities must be finite and in [0, 1].")
    if not np.allclose(probs.sum(axis=1), 1.0, atol=1e-5):
        raise ValueError("probability rows must sum to one.")
    if not np.isin(y, np.arange(classes)).all():
        raise ValueError("labels are outside the declared class set.")

    pred = probs.argmax(axis=1)
    matrix = confusion_matrix_ordinal(y, pred, classes)
    class_metrics: dict[str, dict[str, float | int | None]] = {}
    f1_values = []
    recalls = []
    for index, name in enumerate(class_names):
        tp = int(matrix[index, index])
        fp = int(matrix[:, index].sum() - tp)
        fn = int(matrix[index, :].sum() - tp)
        tn = int(matrix.sum() - tp - fp - fn)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else None
        specificity = tn / (tn + fp) if tn + fp else None
        f1 = (
            2 * precision * recall / (precision + recall)
            if recall is not None and precision + recall else 0.0
        )
        class_metrics[name] = {
            "support": int(matrix[index, :].sum()),
            "precision": float(precision),
            "sensitivity": None if recall is None else float(recall),
            "specificity": None if specificity is None else float(specificity),
            "f1": float(f1),
        }
        f1_values.append(f1)
        if recall is not None:
            recalls.append(recall)

    one_hot = np.eye(classes, dtype=np.float64)[y]
    return {
        "sample_count": int(y.size),
        "accuracy": float(np.mean(pred == y)),
        "macro_f1": float(np.mean(f1_values)),
        "balanced_accuracy": float(np.mean(recalls)) if len(recalls) == classes else None,
        "quadratic_weighted_kappa": quadratic_weighted_kappa(matrix),
        "multiclass_brier_score": float(np.mean(np.sum((probs - one_hot) ** 2, axis=1))),
        "expected_calibration_error_15_bins": expected_calibration_error(probs, y, 15),
        "confusion_matrix": matrix.tolist(),
        "classes": list(class_names),
        "per_class": class_metrics,
    }


def patient_cluster_bootstrap(
    labels: np.ndarray,
    probabilities: np.ndarray,
    patient_ids: np.ndarray,
    *,
    draws: int = 1000,
    seed: int = 20261213,
) -> dict[str, object]:
    """Resample patients, retaining all their breast views/images within each draw."""
    y = np.asarray(labels, dtype=np.int64).ravel()
    probs = np.asarray(probabilities, dtype=np.float64)
    patients = np.asarray(patient_ids, dtype=str).ravel()
    if y.size == 0 or y.size != probs.shape[0] or y.size != patients.size:
        raise ValueError("labels, probabilities and patient ids must align.")
    unique_patients = np.unique(patients)
    if unique_patients.size < 10:
        return {
            "status": "NOT_ESTIMATED_TOO_FEW_PATIENTS",
            "patient_count": int(unique_patients.size),
            "draws_requested": draws,
        }
    if draws < 100:
        raise ValueError("at least 100 bootstrap draws are required.")
    indices_by_patient = {
        patient: np.flatnonzero(patients == patient) for patient in unique_patients
    }
    rng = np.random.default_rng(seed)
    macro_f1: list[float] = []
    balanced_accuracy: list[float] = []
    qwk: list[float] = []
    for _ in range(draws):
        selected = rng.choice(unique_patients, size=unique_patients.size, replace=True)
        sample_indices = np.concatenate([indices_by_patient[item] for item in selected])
        try:
            result = classification_metrics(y[sample_indices], probs[sample_indices])
        except ValueError:
            continue
        macro_f1.append(float(result["macro_f1"]))
        if result["balanced_accuracy"] is not None:
            balanced_accuracy.append(float(result["balanced_accuracy"]))
        if result["quadratic_weighted_kappa"] is not None:
            qwk.append(float(result["quadratic_weighted_kappa"]))

    def interval(values: list[float]) -> dict[str, float] | None:
        if len(values) < max(100, int(draws * 0.5)):
            return None
        lower, upper = np.quantile(np.asarray(values), [0.025, 0.975])
        return {"lower_95": float(lower), "upper_95": float(upper)}

    return {
        "status": "ESTIMATED",
        "resampling_unit": "PATIENT",
        "patient_count": int(unique_patients.size),
        "draws_requested": draws,
        "valid_macro_f1_draws": len(macro_f1),
        "valid_balanced_accuracy_draws": len(balanced_accuracy),
        "valid_qwk_draws": len(qwk),
        "macro_f1_ci_95": interval(macro_f1),
        "balanced_accuracy_ci_95": interval(balanced_accuracy),
        "quadratic_weighted_kappa_ci_95": interval(qwk),
    }
