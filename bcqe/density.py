"""D1-D4 ordinal density reader-concordance baseline.

This is an auxiliary research model, not tissue segmentation and not a
clinical breast-density report. It predicts reader labels from image features.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit


DENSITY_MODEL_ID = "TC04_DENS_ORDINAL_LOGIT_1.0.0"
DENSITY_LABELS = ("D1", "D2", "D3", "D4")


def encode_density_labels(values) -> np.ndarray:
    encoded = []
    for value in values:
        token = str(value).strip().upper()
        if token in DENSITY_LABELS:
            encoded.append(DENSITY_LABELS.index(token) + 1)
        elif token in {"1", "2", "3", "4"}:
            encoded.append(int(token))
        else:
            raise ValueError(f"Density label must be explicitly mapped to D1-D4; received {value!r}.")
    return np.asarray(encoded, dtype=np.int64)


def validate_density_group_splits(train_groups, validation_groups, test_groups) -> dict[str, Any]:
    from bcqe.nvce_mlle import validate_group_disjointness
    return validate_group_disjointness(train_groups, validation_groups, test_groups)


def aggregate_breast_views(feature_matrix: np.ndarray, feature_names: list[str],
                           subject_keys: list[str], lateralities: list[str],
                           view_positions: list[str], density_labels) -> dict[str, Any]:
    """Combine CC/MLO image features into one breast-level ordinal example."""
    x = np.asarray(feature_matrix, dtype=np.float64)
    n = len(subject_keys)
    if x.ndim != 2 or x.shape[0] != n or x.shape[1] != len(feature_names):
        raise ValueError("feature_matrix must be N x F and align with feature_names/identifiers.")
    if not np.isfinite(x).all() or any(len(v) != n for v in (lateralities, view_positions, density_labels)):
        raise ValueError("Breast-view rows are missing, misaligned, or non-finite.")
    labels = encode_density_labels(density_labels)
    if any(str(x).upper() not in {"L", "R"} for x in lateralities):
        raise ValueError("laterality must be explicit L or R.")
    if any(str(x).upper() not in {"CC", "MLO"} for x in view_positions):
        raise ValueError("view_position must be CC or MLO for the canonical two-view aggregate.")
    groups: dict[tuple[str, str], list[int]] = {}
    for i, key in enumerate(zip(subject_keys, lateralities)):
        groups.setdefault((str(key[0]), str(key[1]).upper()), []).append(i)
    output_features, output_labels, output_subjects, output_breasts, views = [], [], [], [], []
    for (subject, side), indices in sorted(groups.items()):
        group_labels = np.unique(labels[indices])
        if len(group_labels) != 1:
            raise ValueError(f"Density cross-view disagreement requires adjudication: {subject[:8]}-{side}.")
        group_views = [str(view_positions[i]).upper() for i in indices]
        if len(group_views) != len(set(group_views)):
            raise ValueError(f"Duplicate standard view within breast: {subject[:8]}-{side}.")
        output_features.append(np.mean(x[indices], axis=0))
        output_labels.append(int(group_labels[0]))
        output_subjects.append(subject)
        output_breasts.append(f"{subject}:{side}")
        views.append(sorted(group_views))
    return {
        "feature_matrix": np.asarray(output_features, dtype=np.float64),
        "labels": np.asarray(output_labels, dtype=np.int64),
        "subject_keys": output_subjects,
        "breast_keys": output_breasts,
        "views": views,
        "unit_of_analysis": "BREAST",
        "aggregation": "arithmetic_mean_of_available_standard_view_features",
        "reader_label_semantics": "source D1-D4 reader metadata; disagreement is not silently averaged",
    }


def quadratic_weighted_kappa(reference, predicted) -> float:
    y = encode_density_labels(reference)
    p = encode_density_labels(predicted)
    if y.shape != p.shape or y.size == 0:
        raise ValueError("Reference/predicted density labels must be aligned and non-empty.")
    n_classes = 4
    observed = np.zeros((n_classes, n_classes), dtype=np.float64)
    for a, b in zip(y, p):
        observed[a-1, b-1] += 1
    observed /= y.size
    actual = np.bincount(y-1, minlength=n_classes).astype(float) / y.size
    pred = np.bincount(p-1, minlength=n_classes).astype(float) / y.size
    expected = np.outer(actual, pred)
    i, j = np.indices((n_classes, n_classes))
    weights = ((i-j) / (n_classes-1)) ** 2
    denom = float(np.sum(weights * expected))
    if denom <= 1e-12:
        return 1.0 if np.array_equal(y, p) else float("nan")
    return float(1.0 - np.sum(weights * observed) / denom)


def density_classification_metrics(reference, predicted) -> dict[str, Any]:
    y = encode_density_labels(reference)
    p = encode_density_labels(predicted)
    if y.shape != p.shape or y.size == 0:
        raise ValueError("Reference/predicted density labels must be aligned and non-empty.")
    cm = np.zeros((4, 4), dtype=np.int64)
    for a, b in zip(y, p):
        cm[a-1, b-1] += 1
    f1s, sensitivities = [], []
    for idx in range(4):
        tp = int(cm[idx, idx])
        fp = int(cm[:, idx].sum() - tp)
        fn = int(cm[idx, :].sum() - tp)
        sensitivity = tp / max(tp+fn, 1)
        precision = tp / max(tp+fp, 1)
        f1 = 2*precision*sensitivity/max(precision+sensitivity, 1e-12)
        sensitivities.append(float(sensitivity))
        f1s.append(float(f1))
    return {
        "n_breasts": int(len(y)),
        "ordinal_mae": float(np.mean(np.abs(y-p))),
        "quadratic_weighted_kappa": quadratic_weighted_kappa(y, p),
        "macro_f1": float(np.mean(f1s)),
        "per_class_sensitivity": {f"D{i+1}": sensitivities[i] for i in range(4)},
        "confusion_matrix_D1_to_D4": cm.tolist(),
        "unit_of_analysis": "BREAST",
        "reference_type": "READER_ASSESSMENT_NOT_PIXEL_MASK",
    }


def pairwise_reader_concordance(reader_labels: np.ndarray) -> dict[str, Any]:
    """Pairwise quadratic weighted kappa for rows=breasts, columns=readers."""
    x = np.asarray(reader_labels, dtype=object)
    if x.ndim != 2 or x.shape[0] < 1 or x.shape[1] < 2:
        raise ValueError("reader_labels must be breasts x readers with at least two readers.")
    values = []
    for i in range(x.shape[1]):
        for j in range(i+1, x.shape[1]):
            values.append({
                "reader_a": i,
                "reader_b": j,
                "quadratic_weighted_kappa": quadratic_weighted_kappa(x[:, i], x[:, j]),
            })
    kappas = np.asarray([v["quadratic_weighted_kappa"] for v in values], dtype=float)
    return {
        "n_breasts": int(x.shape[0]),
        "n_readers": int(x.shape[1]),
        "pairwise": values,
        "mean_pairwise_quadratic_weighted_kappa": float(np.nanmean(kappas)),
        "reference_property_not_model_performance": True,
    }


@dataclass
class OrdinalLogisticRegression:
    """Cumulative-link proportional-odds ordinal logistic regression."""
    l2: float = 1e-3
    max_iter: int = 1000
    tolerance: float = 1e-8

    def fit(self, feature_matrix: np.ndarray, density_labels,
            feature_names: list[str] | None = None) -> "OrdinalLogisticRegression":
        x = np.asarray(feature_matrix, dtype=np.float64)
        y = encode_density_labels(density_labels)
        if x.ndim != 2 or x.shape[0] != len(y) or x.shape[0] < 8:
            raise ValueError("Training requires an N x F matrix with at least 8 breast-level examples.")
        if not np.isfinite(x).all() or np.unique(y).size < 2:
            raise ValueError("Training features/labels must be finite and contain at least two density classes.")
        names = list(feature_names or [f"feature_{i:03d}" for i in range(x.shape[1])])
        if len(names) != x.shape[1]:
            raise ValueError("feature_names dimension mismatch.")
        prohibited = ("density_label", "birads", "reader_label", "target", "outcome")
        if any(any(token in name.lower() for token in prohibited) for name in names):
            raise ValueError("Target/reader label leakage detected in feature_names.")
        self.feature_names_ = names
        self.mean_ = x.mean(axis=0)
        self.scale_ = x.std(axis=0)
        self.scale_[self.scale_ < 1e-8] = 1.0
        xs = (x - self.mean_) / self.scale_
        counts = np.bincount(y, minlength=5)[1:].astype(float) + 0.5
        proportions = counts / counts.sum()
        cumulative = np.cumsum(proportions)[:3]
        initial_thresholds = np.log(cumulative / np.maximum(1-cumulative, 1e-8))
        initial_deltas = np.diff(initial_thresholds)
        inverse_softplus = lambda z: np.log(np.expm1(np.maximum(z, 1e-4)))
        initial = np.concatenate([
            np.zeros(x.shape[1]),
            [initial_thresholds[0]],
            inverse_softplus(initial_deltas),
        ])

        def unpack(params):
            beta = params[:x.shape[1]]
            first = params[x.shape[1]]
            increments = np.logaddexp(0.0, params[x.shape[1]+1:]) + 1e-5
            thresholds = np.concatenate([[first], first + np.cumsum(increments)])
            return beta, thresholds

        def loss(params):
            beta, thresholds = unpack(params)
            eta = xs @ beta
            cum = expit(thresholds[None, :] - eta[:, None])
            probs = np.column_stack([
                cum[:, 0],
                cum[:, 1]-cum[:, 0],
                cum[:, 2]-cum[:, 1],
                1.0-cum[:, 2],
            ])
            probs = np.clip(probs, 1e-12, 1.0)
            nll = -np.mean(np.log(probs[np.arange(len(y)), y-1]))
            return float(nll + self.l2*np.sum(beta**2))

        fit = minimize(loss, initial, method="L-BFGS-B",
                       options={"maxiter": int(self.max_iter), "ftol": float(self.tolerance)})
        if not fit.success and not np.isfinite(fit.fun):
            raise RuntimeError(f"Ordinal logistic optimization failed: {fit.message}")
        self.coef_, self.thresholds_ = unpack(fit.x)
        self.optimizer_ = {
            "success": bool(fit.success),
            "message": str(fit.message),
            "iterations": int(fit.nit),
            "objective": float(fit.fun),
        }
        self.model_id_ = DENSITY_MODEL_ID
        return self

    def predict_proba(self, feature_matrix: np.ndarray) -> np.ndarray:
        if not hasattr(self, "coef_"):
            raise RuntimeError("Ordinal model must be fitted before prediction.")
        x = np.asarray(feature_matrix, dtype=np.float64)
        if x.ndim != 2 or x.shape[1] != len(self.coef_) or not np.isfinite(x).all():
            raise ValueError("Prediction feature matrix invalid or dimension mismatch.")
        xs = (x - self.mean_) / self.scale_
        eta = xs @ self.coef_
        cum = expit(self.thresholds_[None, :] - eta[:, None])
        probs = np.column_stack([
            cum[:, 0],
            cum[:, 1]-cum[:, 0],
            cum[:, 2]-cum[:, 1],
            1.0-cum[:, 2],
        ])
        probs = np.clip(probs, 1e-12, 1.0)
        return probs / probs.sum(axis=1, keepdims=True)

    def predict(self, feature_matrix: np.ndarray) -> np.ndarray:
        probabilities = self.predict_proba(feature_matrix)
        return np.asarray([DENSITY_LABELS[i] for i in np.argmax(probabilities, axis=1)])

    def to_manifest(self) -> dict[str, Any]:
        if not hasattr(self, "coef_"):
            raise RuntimeError("Model has not been fitted.")
        manifest = {
            "model_id": self.model_id_,
            "task_id": "TC04-DENS-001",
            "unit_of_analysis": "BREAST",
            "feature_names": self.feature_names_,
            "feature_mean": self.mean_.tolist(),
            "feature_scale": self.scale_.tolist(),
            "coefficients": self.coef_.tolist(),
            "thresholds": self.thresholds_.tolist(),
            "optimizer": self.optimizer_,
            "task_type": "ORDINAL_READER_CONCORDANCE",
            "target_labels": list(DENSITY_LABELS),
            "semantic_limit": "Predicts agreement with reader density labels; not segmentation or clinical density reporting.",
        }
        from bcqe.schema_validation import validate_contract
        validate_contract(manifest, "tc04-density-model-manifest.v1.schema.json")
        return manifest
