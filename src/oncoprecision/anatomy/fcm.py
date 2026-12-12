"""Classic Fuzzy C-Means; memberships are not calibrated probabilities or tissue labels."""
from dataclasses import dataclass
import numpy as np


@dataclass(frozen=True)
class FCMResult:
    centers: np.ndarray
    memberships: np.ndarray
    objective_history: tuple[float, ...]
    iterations: int
    converged: bool


def _memberships(distances: np.ndarray, fuzzifier: float) -> np.ndarray:
    output = np.zeros_like(distances, dtype=np.float64)
    exponent = 2.0 / (fuzzifier - 1.0)
    for index, row in enumerate(distances):
        zero = row <= np.finfo(np.float64).eps
        if zero.any():
            output[index, zero] = 1.0 / int(zero.sum())
        else:
            inverse = np.power(row, -exponent)
            output[index] = inverse / inverse.sum()
    return output


def fuzzy_c_means(features: np.ndarray, n_clusters: int, fuzzifier: float = 2.0,
                  max_iter: int = 300, tolerance: float = 1e-5,
                  seed: int = 42) -> FCMResult:
    x = np.asarray(features, dtype=np.float64)
    if x.ndim != 2 or not x.shape[0] or not x.shape[1]:
        raise ValueError("features must be a non-empty N x D matrix.")
    if not np.isfinite(x).all():
        raise ValueError("features must be finite.")
    if not 2 <= n_clusters <= x.shape[0]:
        raise ValueError("n_clusters must be between 2 and N.")
    if fuzzifier <= 1 or max_iter < 1 or tolerance <= 0:
        raise ValueError("Invalid fuzzifier, iteration count or tolerance.")
    rng = np.random.default_rng(seed)
    u = rng.random((x.shape[0], n_clusters))
    u /= u.sum(axis=1, keepdims=True)
    history = []
    centers = np.zeros((n_clusters, x.shape[1]), dtype=np.float64)
    converged = False
    for _iteration in range(1, max_iter + 1):
        powered = np.power(u, fuzzifier)
        denominators = powered.sum(axis=0)
        if np.any(denominators <= np.finfo(np.float64).eps):
            raise FloatingPointError("A cluster collapsed to zero membership.")
        centers = (powered.T @ x) / denominators[:, None]
        distances = np.linalg.norm(x[:, None, :] - centers[None, :, :], axis=2)
        updated = _memberships(distances, fuzzifier)
        history.append(float(np.sum(np.power(updated, fuzzifier) * np.square(distances))))
        delta = float(np.max(np.abs(updated - u)))
        u = updated
        if delta < tolerance:
            converged = True
            break
    return FCMResult(centers, u, tuple(history), _iteration, converged)
