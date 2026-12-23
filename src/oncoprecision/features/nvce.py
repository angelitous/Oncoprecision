"""Canonical NVCE feature catalogue and perturbation robustness protocol.

Feature values are descriptors, not pathology or ground-truth tissue labels.
No feature is selected against a test outcome in this module. This module
lives in the canonical OncoPrecision package and does not depend on the
legacy TC04 package namespace.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from typing import Any

import numpy as np
from scipy import ndimage as ndi

NVCE_SCHEMA_ID = "TC04_NVCE_FEATURES_1.0.0"
NVCE_STABILITY_PROTOCOL_ID = "TC04_NVCE_PERTURBATION_1.0.0"


@dataclass(frozen=True)
class FeatureDefinition:
    feature_id: str
    family: str
    mathematical_definition: str
    unit: str
    source: str
    parameters: dict[str, Any]
    semantic_limit: str


def feature_catalog(
    grid: tuple[int, int] = (6, 6),
    histogram_bins: int = 64,
    cluster_count: int | None = 3,
) -> list[FeatureDefinition]:
    rows, cols = map(int, grid)
    if rows < 1 or cols < 1 or histogram_bins < 2:
        raise ValueError("grid y histogram_bins deben ser positivos.")
    if cluster_count is not None and cluster_count < 2:
        raise ValueError("cluster_count debe ser >=2 o None.")
    definitions = [
        FeatureDefinition("intensity_mean", "first_order", "mean(x_i)", "normalized_intensity_0_1", "finite image pixels inside ROI", {}, "Not tissue-specific."),
        FeatureDefinition("intensity_std_population", "first_order", "sqrt(mean((x_i-mean(x))^2))", "normalized_intensity_0_1", "finite image pixels inside ROI", {"ddof": 0}, "Population standard deviation; not sample SD."),
        FeatureDefinition("intensity_p05", "first_order", "quantile(x, 0.05)", "normalized_intensity_0_1", "finite image pixels inside ROI", {"quantile_method": "numpy_linear"}, "Depends on image representation and normalization."),
        FeatureDefinition("intensity_p25", "first_order", "quantile(x, 0.25)", "normalized_intensity_0_1", "finite image pixels inside ROI", {"quantile_method": "numpy_linear"}, "Depends on image representation and normalization."),
        FeatureDefinition("intensity_p50", "first_order", "quantile(x, 0.50)", "normalized_intensity_0_1", "finite image pixels inside ROI", {"quantile_method": "numpy_linear"}, "Median intensity; not a density label."),
        FeatureDefinition("intensity_p75", "first_order", "quantile(x, 0.75)", "normalized_intensity_0_1", "finite image pixels inside ROI", {"quantile_method": "numpy_linear"}, "Depends on image representation and normalization."),
        FeatureDefinition("intensity_p95", "first_order", "quantile(x, 0.95)", "normalized_intensity_0_1", "finite image pixels inside ROI", {"quantile_method": "numpy_linear"}, "Depends on image representation and normalization."),
        FeatureDefinition("intensity_skewness", "first_order", "third standardized central moment", "dimensionless", "finite image pixels inside ROI", {"bias": True}, "Undefined for constant arrays; no distributional tissue interpretation."),
        FeatureDefinition("intensity_excess_kurtosis", "first_order", "fourth standardized central moment minus 3", "dimensionless", "finite image pixels inside ROI", {"fisher": True, "bias": True}, "Undefined for constant arrays; not pathology."),
        FeatureDefinition("intensity_energy_mean_square", "first_order", "mean(x_i^2)", "normalized_intensity_squared", "finite image pixels inside ROI", {}, "Depends on selected intensity transform."),
        FeatureDefinition("intensity_entropy", "first_order", "-sum(p_b*log2(p_b))", "bits", "finite ROI intensities histogram", {"bins": histogram_bins, "range": [0.0, 1.0], "normalization": "fixed_range"}, "Histogram entropy; not calibrated uncertainty."),
        FeatureDefinition("local_std_mean_7px", "local_texture", "mean(sqrt(E[x^2]-E[x]^2)) over ROI", "normalized_intensity_0_1", "7x7 pixel uniform-filter window", {"window_px": 7, "boundary": "scipy_reflect"}, "Pixel-scale dependent; not mm-scale texture."),
        FeatureDefinition("local_std_p90_7px", "local_texture", "p90(sqrt(E[x^2]-E[x]^2)) over ROI", "normalized_intensity_0_1", "7x7 pixel uniform-filter window", {"window_px": 7, "boundary": "scipy_reflect", "quantile_method": "numpy_linear"}, "Pixel-scale dependent; not mm-scale texture."),
        FeatureDefinition("gradient_mean", "local_texture", "mean(sqrt((dx/dcol)^2+(dx/drow)^2)) over ROI", "normalized_intensity_per_pixel", "finite ROI pixels", {"gradient": "numpy.gradient"}, "Pixel-scale dependent; not calibrated physical gradient."),
        FeatureDefinition("gradient_p90", "local_texture", "p90(sqrt((dx/dcol)^2+(dx/drow)^2)) over ROI", "normalized_intensity_per_pixel", "finite ROI pixels", {"gradient": "numpy.gradient", "quantile_method": "numpy_linear"}, "Pixel-scale dependent; not calibrated physical gradient."),
    ]
    if cluster_count is not None:
        for idx in range(cluster_count):
            definitions.append(FeatureDefinition(
                f"fcm_cluster_{idx:02d}_intensity_rank_fraction", "unsupervised_partition",
                f"count(cluster_map == {idx}) / count(ROI)", "fraction_0_1",
                "FCM B0 partition within ROI", {"cluster_order": "ascending_normalized_intensity"},
                "Unsupervised partition occupancy; never an anatomical tissue fraction.",
            ))
        highest_cluster = cluster_count - 1
        for r in range(rows):
            for c in range(cols):
                definitions.append(FeatureDefinition(
                    f"fcm_cluster_{highest_cluster:02d}_fraction_grid_r{r+1}_c{c+1}", "spatial_partition",
                    f"count(cluster_map == {highest_cluster} within grid-cell ROI) / count(grid-cell ROI)",
                    "fraction_0_1", "FCM B0 partition inside fixed image-coordinate grid cell",
                    {"grid_rows": rows, "grid_cols": cols, "cell_index_1_based": [r+1, c+1],
                     "cluster_count": cluster_count},
                    "Highest intensity-rank cluster occupancy; not fibroglandular tissue.",
                ))
    return definitions


def catalog_payload(
    grid: tuple[int, int] = (6, 6),
    histogram_bins: int = 64,
    cluster_count: int | None = 3,
) -> dict[str, Any]:
    definitions = [asdict(x) for x in feature_catalog(grid, histogram_bins, cluster_count)]
    canonical = json.dumps(definitions, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return {
        "schema_id": NVCE_SCHEMA_ID,
        "version": "1.0.0",
        "feature_count": len(definitions),
        "grid": {"rows": int(grid[0]), "columns": int(grid[1])},
        "histogram_bins": int(histogram_bins),
        "definitions": definitions,
        "catalog_sha256": hashlib.sha256(canonical).hexdigest(),
        "semantic_boundary": "Descriptors and FCM partition occupancy only; no anatomical or histopathologic truth is implied.",
    }


def extract_nvce_features(signal: np.ndarray, roi_mask: np.ndarray,
                          cluster_map: np.ndarray | None = None,
                          grid: tuple[int, int] = (6, 6),
                          histogram_bins: int = 64) -> dict[str, Any]:
    x = np.asarray(signal, dtype=np.float64)
    roi = np.asarray(roi_mask, dtype=bool)
    if x.ndim != 2 or roi.shape != x.shape:
        raise ValueError("signal y roi_mask deben ser matrices 2D de igual forma.")
    valid = roi & np.isfinite(x)
    vals = x[valid]
    if vals.size < 2:
        raise ValueError("Se requieren al menos dos píxeles finitos dentro de ROI.")
    if np.any((vals < -1e-6) | (vals > 1.0 + 1e-6)):
        raise ValueError("NVCE schema 1.0.0 requiere señal normalizada dentro de [0,1].")
    vals = np.clip(vals, 0.0, 1.0)
    mean = float(np.mean(vals))
    std = float(np.std(vals, ddof=0))
    centered = vals - mean
    if std > 0:
        skew_value = float(np.mean((centered / std) ** 3))
        kurt_value = float(np.mean((centered / std) ** 4) - 3.0)
    else:
        skew_value = 0.0
        kurt_value = 0.0
    hist, _ = np.histogram(vals, bins=histogram_bins, range=(0.0, 1.0))
    prob = hist.astype(np.float64)
    prob = prob[prob > 0] / max(float(hist.sum()), 1.0)
    entropy = float(-np.sum(prob * np.log2(prob)))
    local_mean = ndi.uniform_filter(np.where(np.isfinite(x), x, 0.0), size=7)
    local_mean_sq = ndi.uniform_filter(np.where(np.isfinite(x), x*x, 0.0), size=7)
    local_std = np.sqrt(np.maximum(local_mean_sq - local_mean**2, 0.0))
    grad_row, grad_col = np.gradient(np.where(np.isfinite(x), x, 0.0))
    grad = np.hypot(grad_row, grad_col)

    features: dict[str, float | None] = {
        "intensity_mean": mean,
        "intensity_std_population": std,
        "intensity_p05": float(np.quantile(vals, .05)),
        "intensity_p25": float(np.quantile(vals, .25)),
        "intensity_p50": float(np.quantile(vals, .50)),
        "intensity_p75": float(np.quantile(vals, .75)),
        "intensity_p95": float(np.quantile(vals, .95)),
        "intensity_skewness": skew_value,
        "intensity_excess_kurtosis": kurt_value,
        "intensity_energy_mean_square": float(np.mean(vals**2)),
        "intensity_entropy": entropy,
        "local_std_mean_7px": float(np.mean(local_std[valid])),
        "local_std_p90_7px": float(np.quantile(local_std[valid], .90)),
        "gradient_mean": float(np.mean(grad[valid])),
        "gradient_p90": float(np.quantile(grad[valid], .90)),
    }
    if cluster_map is not None:
        clusters = np.asarray(cluster_map)
        if clusters.shape != x.shape or clusters.ndim != 2:
            raise ValueError("cluster_map debe compartir la forma de la imagen.")
        if not np.issubdtype(clusters.dtype, np.integer):
            raise ValueError("FCM cluster_map debe contener índices enteros.")
        unique_clusters = np.unique(clusters[valid])
        if (
            unique_clusters.size < 2
            or not np.array_equal(unique_clusters, np.arange(int(unique_clusters[-1]) + 1))
        ):
            raise ValueError("FCM cluster_map debe contener índices contiguos desde cero y al menos dos clústeres.")
        cluster_count = int(unique_clusters.size)
        n_roi = int(valid.sum())
        for idx in range(cluster_count):
            features[f"fcm_cluster_{idx:02d}_intensity_rank_fraction"] = float(np.sum((clusters == idx) & valid) / n_roi)
        rows, cols = map(int, grid)
        if rows < 1 or cols < 1:
            raise ValueError("grid debe ser positivo.")
        h, w = x.shape
        for r in range(rows):
            y0, y1 = round(r*h/rows), round((r+1)*h/rows)
            for c in range(cols):
                x0, x1 = round(c*w/cols), round((c+1)*w/cols)
                local_valid = valid[y0:y1, x0:x1]
                denom = int(local_valid.sum())
                highest_cluster = cluster_count - 1
                frac = float(np.sum((clusters[y0:y1, x0:x1] == highest_cluster) & local_valid) / denom) if denom else 0.0
                features[f"fcm_cluster_{highest_cluster:02d}_fraction_grid_r{r+1}_c{c+1}"] = frac
    else:
        cluster_count = None
    catalog = catalog_payload(grid, histogram_bins, cluster_count)
    selected_definitions = {d["feature_id"]: d for d in catalog["definitions"] if d["feature_id"] in features}
    return {
        "feature_schema_id": NVCE_SCHEMA_ID,
        "catalog_sha256": catalog["catalog_sha256"],
        "features": features,
        "feature_names": list(features),
        "feature_vector": np.asarray(list(features.values()), dtype=np.float64),
        "feature_definitions": selected_definitions,
        "feature_semantics": "Quantitative image descriptors plus intensity-ranked FCM occupancy; not anatomical classes or diagnosis.",
    }


def evaluate_nvce_perturbation_stability(signal: np.ndarray, roi_mask: np.ndarray,
                                         cluster_map: np.ndarray | None = None,
                                         noise_levels: tuple[float, ...] = (0.001, 0.003, 0.005),
                                         random_state: int = 42,
                                         minimum_reference_magnitude: float = 1e-6) -> dict[str, Any]:
    """Single-image robustness diagnostics; never calls these test-retest reliability."""
    x = np.asarray(signal, dtype=np.float64)
    roi = np.asarray(roi_mask, dtype=bool)
    if x.ndim != 2 or roi.shape != x.shape or not roi.any():
        raise ValueError("Imagen/ROI inválidas.")
    if not noise_levels or any((not np.isfinite(v) or v < 0) for v in noise_levels):
        raise ValueError("noise_levels debe contener desviaciones no negativas.")
    baseline = extract_nvce_features(x, roi, cluster_map)["features"]
    rng = np.random.default_rng(int(random_state))
    variants = []
    perturbation_specs = []
    for sigma in noise_levels:
        noise = rng.normal(0.0, float(sigma), int(roi.sum()))
        perturbed = x.copy()
        perturbed[roi] = np.clip(perturbed[roi] + noise, 0.0, 1.0)
        # Do not reuse the baseline FCM map after changing intensities. A
        # perturbed cluster-occupancy metric is only valid after re-segmentation.
        variants.append(extract_nvce_features(perturbed, roi, cluster_map=None)["features"])
        perturbation_specs.append({"type": "additive_gaussian_intensity_noise", "sigma_normalized": float(sigma),
                                   "partition_features": "NOT_EVALUATED_REQUIRES_RESEGMENTATION"})
    eroded = ndi.binary_erosion(roi, iterations=1, border_value=0)
    if eroded.sum() >= 2:
        variants.append(extract_nvce_features(x, eroded, cluster_map=None)["features"])
        perturbation_specs.append({"type": "roi_erosion", "iterations": 1,
                                   "partition_features": "NOT_EVALUATED_REQUIRES_RESEGMENTATION"})
    dilated = ndi.binary_dilation(roi, iterations=1)
    # Do not extrapolate FCM cluster IDs into newly included pixels. Image-only
    # descriptors are evaluated for ROI dilation; partition features are not.
    variants.append(extract_nvce_features(x, dilated, cluster_map=None)["features"])
    perturbation_specs.append({"type": "roi_dilation", "iterations": 1,
                               "partition_features": "NOT_EVALUATED_REQUIRES_RESEGMENTATION"})
    stability = {}
    for name, reference in baseline.items():
        values = np.asarray([v[name] for v in variants if name in v], dtype=np.float64)
        ref = float(reference)
        if values.size == 0:
            stability[name] = {
                "reference_value": ref,
                "status": "NOT_EVALUATED_REQUIRES_RESEGMENTATION",
                "reason": "FCM cluster map is not defined outside the original ROI.",
                "n_perturbations": 0,
            }
            continue
        denom = max(abs(ref), float(minimum_reference_magnitude))
        delta = values - ref
        stability[name] = {
            "reference_value": ref,
            "status": "EVALUATED_SINGLE_IMAGE_PERTURBATION_ONLY",
            "mean_absolute_change": float(np.mean(np.abs(delta))),
            "max_absolute_change": float(np.max(np.abs(delta))),
            "median_absolute_relative_change": float(np.median(np.abs(delta)) / denom),
            "max_absolute_relative_change": float(np.max(np.abs(delta)) / denom),
            "n_perturbations": int(len(values)),
        }
    return {
        "protocol_id": NVCE_STABILITY_PROTOCOL_ID,
        "evidence_type": "SINGLE_IMAGE_CONTROLLED_PERTURBATION_ONLY",
        "not_test_retest": True,
        "random_state": int(random_state),
        "perturbations": perturbation_specs,
        "feature_stability": stability,
        "warning": "Single-image perturbation sensitivity does not establish population-level repeatability, test-retest reliability, biological validity, or clinical utility.",
    }


def icc_absolute_agreement_two_way_random(feature_matrix: np.ndarray) -> dict[str, float | int | str]:
    """ICC(2,1) across subjects x repeated measurements/perturbations.

    Rows are independent subjects; columns are repeated measurements under the
    same prespecified protocol. Do not pass multiple views of one subject as
    independent subjects. The metric is not meaningful for fewer than 3 rows
    or 2 repeats, and perturbation repeats are not clinical test-retest data.
    """
    x = np.asarray(feature_matrix, dtype=np.float64)
    if x.ndim != 2 or x.shape[0] < 3 or x.shape[1] < 2 or not np.isfinite(x).all():
        raise ValueError("ICC requiere matriz finita subjects x repeats, al menos 3 sujetos y 2 repeticiones.")
    n, k = x.shape
    grand = float(x.mean())
    row_means = x.mean(axis=1)
    col_means = x.mean(axis=0)
    ss_rows = k * float(np.sum((row_means - grand)**2))
    ss_cols = n * float(np.sum((col_means - grand)**2))
    ss_total = float(np.sum((x-grand)**2))
    ss_error = max(0.0, ss_total - ss_rows - ss_cols)
    ms_rows = ss_rows / max(n-1,1)
    ms_cols = ss_cols / max(k-1,1)
    ms_error = ss_error / max((n-1)*(k-1),1)
    denominator = ms_rows + (k-1)*ms_error + k*(ms_cols-ms_error)/n
    icc = (ms_rows-ms_error)/denominator if abs(denominator)>1e-12 else float("nan")
    return {
        "metric": "ICC(2,1)_absolute_agreement",
        "icc": float(icc),
        "n_subjects": int(n),
        "n_repeats": int(k),
        "design": "two_way_random_single_measure_absolute_agreement",
    }
