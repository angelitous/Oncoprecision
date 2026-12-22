"""Ambiguity measures for FCM memberships, not clinical probabilities."""
import numpy as np


def normalized_fuzzy_entropy(memberships: np.ndarray) -> tuple[np.ndarray, float]:
    """Return per-observation normalized entropy and its mean for N x C memberships."""
    values = np.asarray(memberships, dtype=np.float64)
    if values.ndim != 2 or not values.shape[0] or values.shape[1] < 2:
        raise ValueError("memberships must be a non-empty N x C matrix with C >= 2.")
    if not np.isfinite(values).all() or np.any(values < 0):
        raise ValueError("memberships must be finite and non-negative.")
    row_sums = values.sum(axis=1)
    if not np.allclose(row_sums, 1.0, atol=1e-6):
        raise ValueError("Each membership row must sum to one.")
    safe = np.clip(values, np.finfo(np.float64).tiny, 1.0)
    entropy = -np.sum(np.where(values > 0, values * np.log(safe), 0.0), axis=1)
    normalized = entropy / np.log(values.shape[1])
    return normalized, float(normalized.mean())
