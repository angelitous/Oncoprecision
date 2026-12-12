"""Binary segmentation metrics; empty-reference behavior is explicit."""
import numpy as np


def dice_coefficient(prediction: np.ndarray, reference: np.ndarray) -> float | None:
    pred, ref = np.asarray(prediction, dtype=bool), np.asarray(reference, dtype=bool)
    if pred.shape != ref.shape:
        raise ValueError("Prediction and reference masks must have the same shape.")
    denominator = int(pred.sum()) + int(ref.sum())
    if denominator == 0:
        return None
    return float(2 * np.logical_and(pred, ref).sum() / denominator)


def intersection_over_union(prediction: np.ndarray,
                            reference: np.ndarray) -> float | None:
    pred, ref = np.asarray(prediction, dtype=bool), np.asarray(reference, dtype=bool)
    if pred.shape != ref.shape:
        raise ValueError("Prediction and reference masks must have the same shape.")
    union = int(np.logical_or(pred, ref).sum())
    if union == 0:
        return None
    return float(np.logical_and(pred, ref).sum() / union)
