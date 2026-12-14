"""Reproducible fuzzy C-means for exploratory mammography pattern analysis.

Cluster IDs are intensity-ranked partitions, never anatomical tissue labels.
This module deliberately avoids mapping clusters to fat/fibroglandular truth.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from itertools import combinations
from typing import Any

import numpy as np
from scipy import ndimage as ndi


FEATURE_PROFILE_ID = "TC04_FCM_INTENSITY_ONLY_B0_1.1.0"
MULTIFEATURE_PROFILE_ID = "TC04_FCM_MULTIFEATURE_B1_EXPLORATORY_1.0.0"
FCM_ENGINE_VERSION = "TC04_FCM_ENGINE_1.1.0"


@dataclass(frozen=True)
class FCMConfig:
    n_clusters: int = 3
    fuzzifier: float = 2.0
    max_iter: int = 80
    tolerance: float = 1e-4
    chunk_size: int = 120_000
    random_state: int = 42
    smoothing_sigma_px: float = 0.0
    minimum_membership: float = 0.62
    local_scale_sigma_px: float = 3.0
    feature_profile: str = "INTENSITY_ONLY_B0"
    feature_weights: tuple[float, ...] = (1.0, 0.45, 0.25, 0.15)

    def validate(self) -> None:
        if self.n_clusters < 2:
            raise ValueError("n_clusters debe ser >= 2.")
        if self.fuzzifier <= 1:
            raise ValueError("fuzzifier debe ser > 1.")
        if self.max_iter < 1 or self.chunk_size < 1:
            raise ValueError("max_iter y chunk_size deben ser positivos.")
        if not np.isfinite([self.tolerance, self.smoothing_sigma_px,
                            self.minimum_membership, self.local_scale_sigma_px]).all():
            raise ValueError("La configuración contiene valores no finitos.")
        if self.tolerance <= 0 or self.smoothing_sigma_px < 0 or self.local_scale_sigma_px <= 0:
            raise ValueError("Tolerancia/sigmas inválidos.")
        if not 0 <= self.minimum_membership <= 1:
            raise ValueError("minimum_membership debe estar en [0,1].")
        if self.feature_profile not in {"INTENSITY_ONLY_B0", "MULTIFEATURE_B1_EXPLORATORY"}:
            raise ValueError("feature_profile desconocido.")
        if self.feature_profile == "MULTIFEATURE_B1_EXPLORATORY":
            if len(self.feature_weights) != 4 or not np.isfinite(self.feature_weights).all():
                raise ValueError("B1 requiere cuatro feature_weights finitos.")
        if self.feature_profile == "INTENSITY_ONLY_B0" and self.smoothing_sigma_px != 0:
            raise ValueError("FCM B0 es intensity-only y no aplica suavizado espacial; use otra configuración experimental.")


@dataclass
class FCMResult:
    cluster_map: np.ndarray
    membership_maps: np.ndarray
    entropy_map: np.ndarray
    ambiguous_mask: np.ndarray
    centers: np.ndarray
    iterations: int
    converged: bool
    objective: float
    cluster_proportions: dict[str, float]
    mean_normalized_entropy: float
    mean_max_membership: float
    config: dict[str, Any]


def build_feature_matrix(signal: np.ndarray, roi_mask: np.ndarray,
                         config: FCMConfig | None = None) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Build the declared FCM feature profile for ROI pixels.

    B0 is a one-dimensional normalized-intensity baseline. The four-feature
    intensity/texture profile is retained as an explicitly exploratory B1,
    not used in the Mammo-MX B0 runner.
    """
    cfg = config or FCMConfig()
    cfg.validate()
    x = np.asarray(signal, dtype=np.float32)
    roi = np.asarray(roi_mask, dtype=bool)
    if x.ndim != 2 or roi.shape != x.shape:
        raise ValueError("signal y roi_mask deben ser matrices 2D de igual forma.")
    finite_roi = roi & np.isfinite(x)
    if int(finite_roi.sum()) < max(100, cfg.n_clusters * 10):
        raise ValueError("La ROI contiene muy pocos píxeles finitos para FCM.")

    vals = x[finite_roi]
    p1, p99 = np.percentile(vals, [1.0, 99.0])
    if not np.isfinite([p1, p99]).all() or p99 <= p1:
        raise ValueError("El rango de intensidad dentro de ROI es insuficiente.")
    normalized = np.clip((x - p1) / (p99 - p1), 0.0, 1.0).astype(np.float32)

    if cfg.feature_profile == "INTENSITY_ONLY_B0":
        features = normalized[finite_roi, None].astype(np.float32)
        metadata = {
            "feature_profile_id": FEATURE_PROFILE_ID,
            "feature_profile": "INTENSITY_ONLY_B0",
            "feature_names": ["normalized_intensity"],
            "feature_units": ["normalized_intensity_0_1"],
            "feature_weights": [1.0],
            "normalization_percentiles": [1.0, 99.0],
            "spatial_features_included": False,
            "texture_features_included": False,
        }
    else:
        local_mean = ndi.gaussian_filter(normalized, sigma=cfg.local_scale_sigma_px)
        local_mean_sq = ndi.gaussian_filter(normalized * normalized, sigma=cfg.local_scale_sigma_px)
        local_sd = np.sqrt(np.maximum(local_mean_sq - local_mean * local_mean, 0.0))
        grad_y = ndi.sobel(normalized, axis=0, mode="nearest")
        grad_x = ndi.sobel(normalized, axis=1, mode="nearest")
        gradient = np.hypot(grad_y, grad_x)
        grad_scale = max(float(np.percentile(gradient[finite_roi], 99.0)), 1e-6)
        gradient = np.clip(gradient / grad_scale, 0.0, 1.0)
        raw = np.column_stack((normalized[finite_roi], local_mean[finite_roi],
                               local_sd[finite_roi], gradient[finite_roi])).astype(np.float32)
        median = np.median(raw, axis=0)
        q25, q75 = np.percentile(raw, [25, 75], axis=0)
        iqr = np.maximum(q75 - q25, 1e-3)
        features = ((raw - median) / iqr) * np.asarray(cfg.feature_weights, dtype=np.float32)
        metadata = {
            "feature_profile_id": MULTIFEATURE_PROFILE_ID,
            "feature_profile": "MULTIFEATURE_B1_EXPLORATORY",
            "feature_names": ["normalized_intensity", "local_mean", "local_standard_deviation", "gradient_magnitude"],
            "feature_units": ["robust_scaled_intensity", "robust_scaled_intensity", "robust_scaled_intensity", "robust_scaled_gradient"],
            "feature_median": median.astype(float).tolist(),
            "feature_iqr": iqr.astype(float).tolist(),
            "feature_weights": list(cfg.feature_weights),
            "normalization_percentiles": [1.0, 99.0],
            "local_scale_sigma_px": float(cfg.local_scale_sigma_px),
            "spatial_features_included": True,
            "texture_features_included": True,
            "experimental_status": "NOT_ENABLED_IN_B0_RUNNER",
        }
    if not np.isfinite(features).all():
        raise ValueError("La matriz de características contiene valores no finitos.")
    return features.astype(np.float32), normalized, metadata


def _memberships_for_block(block: np.ndarray, centers: np.ndarray,
                           fuzzifier: float, eps: float = 1e-12) -> np.ndarray:
    distances_sq = np.sum((block[:, None, :] - centers[None, :, :]) ** 2, axis=2, dtype=np.float64)
    zero = distances_sq <= eps
    membership = np.zeros(distances_sq.shape, dtype=np.float32)
    zero_rows = zero.any(axis=1)
    if zero_rows.any():
        counts = zero[zero_rows].sum(axis=1, keepdims=True)
        membership[zero_rows] = zero[zero_rows] / counts
    other = ~zero_rows
    if other.any():
        inv = np.power(np.maximum(distances_sq[other], eps), -1.0 / (fuzzifier - 1.0))
        membership[other] = (inv / np.maximum(inv.sum(axis=1, keepdims=True), eps)).astype(np.float32)
    return membership


def _initialize_centers(features: np.ndarray, n_clusters: int, random_state: int) -> np.ndarray:
    rng = np.random.default_rng(int(random_state))
    n, d = features.shape
    centers = np.empty((n_clusters, d), dtype=np.float32)
    median_intensity = float(np.median(features[:, 0]))
    first_idx = int(np.argmin(np.abs(features[:, 0] - median_intensity)))
    chosen = [first_idx]
    centers[0] = features[first_idx]
    min_d2 = np.sum((features - centers[0]) ** 2, axis=1, dtype=np.float64)
    for k in range(1, n_clusters):
        weights = np.maximum(min_d2, 0.0)
        weights[np.asarray(chosen, dtype=int)] = 0.0
        total = float(weights.sum())
        if not np.isfinite(total) or total <= 1e-15:
            candidates = np.setdiff1d(np.arange(n), np.asarray(chosen), assume_unique=False)
            if candidates.size == 0:
                raise ValueError("No hay suficientes observaciones distintas para inicializar FCM.")
            idx = int(candidates[0])
        else:
            idx = int(rng.choice(n, p=weights / total))
        chosen.append(idx)
        centers[k] = features[idx]
        d2 = np.sum((features - centers[k]) ** 2, axis=1, dtype=np.float64)
        min_d2 = np.minimum(min_d2, d2)
    return centers


def fuzzy_c_means(features: np.ndarray, config: FCMConfig | None = None) -> tuple[np.ndarray, np.ndarray, int, bool, float]:
    """Chunked FCM; returns memberships, intensity-ranked centers, iterations, convergence, objective."""
    cfg = config or FCMConfig()
    cfg.validate()
    x = np.asarray(features, dtype=np.float32)
    if x.ndim != 2 or x.shape[0] < max(100, cfg.n_clusters * 10):
        raise ValueError("features debe ser N x D y contener suficientes observaciones.")
    if not np.isfinite(x).all():
        raise ValueError("features contiene valores no finitos.")
    n, d = x.shape
    centers = _initialize_centers(x, cfg.n_clusters, cfg.random_state)
    memberships = np.full((n, cfg.n_clusters), 1.0 / cfg.n_clusters, dtype=np.float32)
    converged = False
    iterations = 0

    for iteration in range(cfg.max_iter):
        weighted_sum = np.zeros((cfg.n_clusters, d), dtype=np.float64)
        weight_sum = np.zeros(cfg.n_clusters, dtype=np.float64)
        for start in range(0, n, cfg.chunk_size):
            stop = min(n, start + cfg.chunk_size)
            block = x[start:stop]
            u = _memberships_for_block(block, centers, cfg.fuzzifier)
            memberships[start:stop] = u
            um = np.power(u, cfg.fuzzifier, dtype=np.float32)
            weighted_sum += um.T @ block
            weight_sum += um.sum(axis=0, dtype=np.float64)
        new_centers = (weighted_sum / np.maximum(weight_sum[:, None], 1e-12)).astype(np.float32)
        delta = float(np.max(np.abs(new_centers - centers)))
        centers = new_centers
        iterations = iteration + 1
        if delta < cfg.tolerance:
            converged = True
            break

    for start in range(0, n, cfg.chunk_size):
        stop = min(n, start + cfg.chunk_size)
        memberships[start:stop] = _memberships_for_block(x[start:stop], centers, cfg.fuzzifier)
    order = np.argsort(centers[:, 0], kind="stable")
    centers = centers[order]
    memberships = memberships[:, order]

    objective = 0.0
    for start in range(0, n, cfg.chunk_size):
        stop = min(n, start + cfg.chunk_size)
        block = x[start:stop]
        d2 = np.sum((block[:, None, :] - centers[None, :, :]) ** 2, axis=2, dtype=np.float64)
        objective += float(np.sum(np.power(memberships[start:stop], cfg.fuzzifier) * d2))
    return memberships, centers, iterations, converged, float(objective)


def _normalized_entropy(membership: np.ndarray) -> np.ndarray:
    u = np.clip(np.asarray(membership, dtype=np.float32), 1e-8, 1.0)
    k = u.shape[-1]
    if k <= 1:
        return np.zeros(u.shape[:-1], dtype=np.float32)
    return (-np.sum(u * np.log(u), axis=-1) / np.log(float(k))).astype(np.float32)


def run_fcm(signal: np.ndarray, roi_mask: np.ndarray,
            config: FCMConfig | None = None) -> FCMResult:
    cfg = config or FCMConfig()
    cfg.validate()
    x = np.asarray(signal, dtype=np.float32)
    roi = np.asarray(roi_mask, dtype=bool) & np.isfinite(x)
    features, normalized, feature_meta = build_feature_matrix(x, roi, cfg)
    u, centers, iterations, converged, objective = fuzzy_c_means(features, cfg)
    h, w = x.shape
    maps = np.zeros((h, w, cfg.n_clusters), dtype=np.float32)
    maps[roi] = u
    if cfg.smoothing_sigma_px > 0:
        for k in range(cfg.n_clusters):
            maps[..., k] = ndi.gaussian_filter(maps[..., k], sigma=cfg.smoothing_sigma_px)
        maps[~roi] = 0.0
        denom = maps.sum(axis=2, keepdims=True)
        maps = np.divide(maps, np.maximum(denom, 1e-12), out=np.zeros_like(maps), where=denom > 0)
    cluster_map = np.full((h, w), -1, dtype=np.int16)
    cluster_map[roi] = np.argmax(maps[roi], axis=1).astype(np.int16)
    max_membership = np.max(maps, axis=2)
    ambiguous = roi & (max_membership < cfg.minimum_membership)
    entropy = np.zeros((h, w), dtype=np.float32)
    entropy[roi] = _normalized_entropy(maps[roi])
    proportions = {}
    assigned = int(roi.sum())
    for index in range(cfg.n_clusters):
        proportions[f"cluster_{index:02d}_intensity_rank"] = float(np.sum((cluster_map == index) & roi) / max(assigned, 1))
    return FCMResult(
        cluster_map=cluster_map,
        membership_maps=maps,
        entropy_map=entropy,
        ambiguous_mask=ambiguous,
        centers=centers,
        iterations=iterations,
        converged=converged,
        objective=objective,
        cluster_proportions=proportions,
        mean_normalized_entropy=float(np.mean(entropy[roi])),
        mean_max_membership=float(np.mean(max_membership[roi])),
        config={**asdict(cfg), "feature_metadata": feature_meta,
                "engine_version": FCM_ENGINE_VERSION,
                "cluster_order": "ascending_first_feature_intensity_rank",
                "semantic_status": "UNSUPERVISED_CLUSTER_ONLY"},
    )


def adjusted_rand_index(labels_a: np.ndarray, labels_b: np.ndarray) -> float:
    """Permutation-invariant ARI, excluding pixels labelled -1 in either map."""
    a = np.asarray(labels_a).reshape(-1)
    b = np.asarray(labels_b).reshape(-1)
    if a.shape != b.shape:
        raise ValueError("Los mapas de clusters deben tener igual forma.")
    keep = (a >= 0) & (b >= 0)
    a, b = a[keep].astype(np.int64), b[keep].astype(np.int64)
    n = int(a.size)
    if n < 2:
        return 1.0
    _, ai = np.unique(a, return_inverse=True)
    _, bi = np.unique(b, return_inverse=True)
    contingency = np.zeros((ai.max() + 1, bi.max() + 1), dtype=np.int64)
    np.add.at(contingency, (ai, bi), 1)
    choose2 = lambda z: z * (z - 1) / 2.0
    sum_cells = float(np.sum(choose2(contingency)))
    sum_rows = float(np.sum(choose2(contingency.sum(axis=1))))
    sum_cols = float(np.sum(choose2(contingency.sum(axis=0))))
    total = choose2(n)
    expected = (sum_rows * sum_cols / total) if total else 0.0
    maximum = 0.5 * (sum_rows + sum_cols)
    denominator = maximum - expected
    if abs(denominator) < 1e-12:
        return 1.0 if np.array_equal(a, b) else 0.0
    return float((sum_cells - expected) / denominator)


def evaluate_fcm_stability(signal: np.ndarray, roi_mask: np.ndarray,
                           config: FCMConfig | None = None,
                           seeds: tuple[int, ...] = (42, 43, 44),
                           perturbation_std: float = 0.005) -> tuple[FCMResult, dict[str, Any]]:
    """Measure seed and small-intensity-perturbation stability, not anatomy accuracy."""
    cfg = config or FCMConfig()
    if len(seeds) < 2 or len(set(seeds)) != len(seeds):
        raise ValueError("Se requieren al menos dos semillas únicas.")
    if perturbation_std < 0 or not np.isfinite(perturbation_std):
        raise ValueError("perturbation_std inválido.")
    results = [run_fcm(signal, roi_mask, FCMConfig(**{**asdict(cfg), "random_state": int(seed)})) for seed in seeds]
    pairwise = [adjusted_rand_index(a.cluster_map, b.cluster_map)
                for a, b in combinations(results, 2)]
    x = np.asarray(signal, dtype=np.float32)
    roi = np.asarray(roi_mask, dtype=bool) & np.isfinite(x)
    # Perturb in the normalized intensity domain regardless of stored DICOM scale.
    # Clipping raw 12/16-bit pixels to [0,1] would collapse the image and invalidate ARI.
    _, normalized, _ = build_feature_matrix(x, roi, cfg)
    rng = np.random.default_rng(int(seeds[0]) + 100_003)
    perturbed = normalized.copy()
    perturbed[roi] = np.clip(
        perturbed[roi] + rng.normal(0.0, perturbation_std, int(roi.sum())),
        0.0, 1.0,
    )
    perturb_config = FCMConfig(**{**asdict(cfg), "random_state": int(seeds[0]) + 100_019})
    perturbed_result = run_fcm(perturbed, roi, perturb_config)
    perturb_ari = adjusted_rand_index(results[0].cluster_map, perturbed_result.cluster_map)
    metrics = {
        "evaluation_scope": "EXPLORATORY_NO_REFERENCE",
        "reference_standard": "NONE",
        "seed_values": [int(x) for x in seeds],
        "seed_pairwise_ari_mean": float(np.mean(pairwise)),
        "seed_pairwise_ari_min": float(np.min(pairwise)),
        "seed_pairwise_ari_max": float(np.max(pairwise)),
        "seed_pairwise_ari_values": [float(x) for x in pairwise],
        "perturbation_std_normalized_intensity": float(perturbation_std),
        "perturbation_input_space": "NORMALIZED_INTENSITY_0_1",
        "perturbation_adjusted_rand_index": float(perturb_ari),
        "mean_normalized_entropy": float(results[0].mean_normalized_entropy),
        "mean_max_membership": float(results[0].mean_max_membership),
        "fcm_converged": bool(results[0].converged),
        "fcm_iterations": int(results[0].iterations),
        "fcm_objective": float(results[0].objective),
        "semantic_status": "UNSUPERVISED_CLUSTER_ONLY",
        "warning": "ARI and entropy quantify algorithmic stability/partition ambiguity only; they do not establish anatomical validity.",
    }
    return results[0], metrics
