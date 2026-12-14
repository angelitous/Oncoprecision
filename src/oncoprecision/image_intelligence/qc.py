from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json

import numpy as np
from scipy.ndimage import median_filter

from .models import ImageFrame


@dataclass(frozen=True)
class ImageQCPolicy:
    minimum_rows: int = 256
    minimum_columns: int = 256
    minimum_p95_p5_dynamic_range: float = 40.0
    maximum_saturated_fraction: float = 0.005
    maximum_isolated_outlier_fraction: float = 0.01


def evaluate_image_qc(
    frame: ImageFrame,
    policy: ImageQCPolicy | None = None,
) -> dict[str, object]:
    """Calculate engineering QC descriptors; this is not diagnostic-quality scoring."""
    policy = policy or ImageQCPolicy()
    pixels = np.asarray(frame.pixels, dtype=np.float64)
    if not np.isfinite(pixels).all():
        raise ValueError("QC requires a finite pixel matrix")

    p1, p5, p50, p95, p99 = (float(x) for x in np.percentile(pixels, [1, 5, 50, 95, 99]))
    dynamic_range = p95 - p5
    mean = float(np.mean(pixels))
    standard_deviation = float(np.std(pixels, ddof=1)) if pixels.size > 1 else 0.0

    saturated_fraction = 0.0
    if np.issubdtype(frame.pixels.dtype, np.integer):
        limits = np.iinfo(frame.pixels.dtype)
        saturated_fraction = float(
            np.count_nonzero((frame.pixels == limits.min) | (frame.pixels == limits.max))
            / frame.pixels.size
        )

    local_median = median_filter(pixels, size=3, mode="reflect")
    residual = pixels - local_median
    residual_center = float(np.median(residual))
    residual_mad = float(np.median(np.abs(residual - residual_center)))
    robust_sigma = 1.4826 * residual_mad
    if robust_sigma > 0:
        threshold = 8.0 * robust_sigma
        isolated_outlier_fraction = float(np.mean(np.abs(residual - residual_center) > threshold))
    else:
        isolated_outlier_fraction = float(np.mean(np.abs(residual - residual_center) > 0))

    warnings = list(frame.source_warnings)
    failures: list[str] = []
    if frame.metadata.rows < policy.minimum_rows or frame.metadata.columns < policy.minimum_columns:
        failures.append("IMAGE_DIMENSIONS_BELOW_POLICY")
    if dynamic_range < policy.minimum_p95_p5_dynamic_range:
        failures.append("LOW_ROBUST_DYNAMIC_RANGE")
    if saturated_fraction > policy.maximum_saturated_fraction:
        failures.append("SATURATION_FRACTION_ABOVE_POLICY")
    if isolated_outlier_fraction > policy.maximum_isolated_outlier_fraction:
        warnings.append("ISOLATED_OUTLIER_FRACTION_ABOVE_POLICY")
    if standard_deviation == 0:
        failures.append("CONSTANT_IMAGE")

    if frame.metadata.pixel_spacing_mm is None:
        warnings.append("PHYSICAL_SCALE_UNAVAILABLE")
    if frame.metadata.exposure_mas is None and frame.metadata.exposure_time_ms is None:
        warnings.append("EXPOSURE_METADATA_NOT_AVAILABLE")

    exposure_assessment = (
        "METADATA_PRESENT_NOT_CALIBRATED"
        if frame.metadata.exposure_mas is not None or frame.metadata.exposure_time_ms is not None
        else "NOT_ASSESSED"
    )
    status = "FAIL" if failures else ("WARN" if warnings else "PASS")

    identity = {
        "pixel_fingerprint": frame.fingerprint_sha256,
        "policy": asdict(policy),
        "status": status,
        "metrics": {
            "mean_raw_pixel_value": mean,
            "standard_deviation_raw_pixel_value": standard_deviation,
            "p1": p1,
            "p5": p5,
            "p50": p50,
            "p95": p95,
            "p99": p99,
            "p95_p5_dynamic_range": dynamic_range,
            "saturated_fraction": saturated_fraction,
            "isolated_outlier_fraction": isolated_outlier_fraction,
        },
    }
    qc_id = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    return {
        "schema_version": "1.0",
        "qc_id": qc_id,
        "status": status,
        "evidence_class": frame.evidence_class,
        "synthetic_data": frame.evidence_class == "SYNTHETIC",
        "metrics": identity["metrics"],
        "exposure_assessment": exposure_assessment,
        "warnings": sorted(set(warnings)),
        "failures": failures,
        "clinical_acceptance": "NOT_ASSESSED",
        "policy": asdict(policy),
        "limits": [
            "Raw pixel statistics are not detector exposure calibration.",
            "The outlier fraction is a screening heuristic, not an artifact classifier.",
            "No clinical image-quality acceptance or diagnostic adequacy is inferred.",
        ],
    }
