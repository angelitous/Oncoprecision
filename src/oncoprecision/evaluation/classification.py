"""Binary classification metrics for pathology-linked research labels."""
import numpy as np


def _auc(labels: np.ndarray, scores: np.ndarray) -> float | None:
    positives, negatives = int(labels.sum()), int(labels.size - labels.sum())
    if not positives or not negatives:
        return None
    order = np.argsort(scores, kind="mergesort")
    sorted_scores = scores[order]
    ranks = np.empty(scores.size, dtype=np.float64)
    start = 0
    while start < scores.size:
        end = start + 1
        while end < scores.size and sorted_scores[end] == sorted_scores[start]:
            end += 1
        ranks[order[start:end]] = ((start + 1) + end) / 2.0
        start = end
    rank_sum = float(ranks[labels == 1].sum())
    return (rank_sum - positives * (positives + 1) / 2.0) / (positives * negatives)


def binary_classification_metrics(labels: np.ndarray, probabilities: np.ndarray,
                                  threshold: float = 0.5) -> dict[str, float | int | None]:
    y = np.asarray(labels, dtype=np.int64).ravel()
    scores = np.asarray(probabilities, dtype=np.float64).ravel()
    if not y.size or y.shape != scores.shape:
        raise ValueError("labels and probabilities must be non-empty and have equal length.")
    if not np.isin(y, [0, 1]).all():
        raise ValueError("labels must contain only 0 and 1.")
    if not np.isfinite(scores).all() or np.any((scores < 0) | (scores > 1)):
        raise ValueError("probabilities must be finite and in [0, 1].")
    if not 0 <= threshold <= 1:
        raise ValueError("threshold must be in [0, 1].")
    pred = (scores >= threshold).astype(np.int64)
    tp = int(np.sum((y == 1) & (pred == 1)))
    fp = int(np.sum((y == 0) & (pred == 1)))
    tn = int(np.sum((y == 0) & (pred == 0)))
    fn = int(np.sum((y == 1) & (pred == 0)))
    return {
        "true_positives": tp, "false_positives": fp,
        "true_negatives": tn, "false_negatives": fn,
        "sensitivity": tp / (tp + fn) if tp + fn else None,
        "specificity": tn / (tn + fp) if tn + fp else None,
        "precision": tp / (tp + fp) if tp + fp else None,
        "negative_predictive_value": tn / (tn + fn) if tn + fn else None,
        "auroc": _auc(y, scores),
        "brier_score": float(np.mean(np.square(scores - y))),
        "threshold": float(threshold),
    }
