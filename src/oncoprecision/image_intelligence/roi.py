from __future__ import annotations

from dataclasses import dataclass
import numpy as np
from scipy import ndimage

from .models import ImageFrame


@dataclass(frozen=True)
class ROIResult:
    breast_mask: np.ndarray
    pectoral_candidate_mask: np.ndarray | None
    summary: dict[str, object]

    def __post_init__(self) -> None:
        breast = np.array(self.breast_mask, dtype=bool, copy=True)
        breast.setflags(write=False)
        object.__setattr__(self, "breast_mask", breast)
        if self.pectoral_candidate_mask is not None:
            pectoral = np.array(self.pectoral_candidate_mask, dtype=bool, copy=True)
            pectoral.setflags(write=False)
            object.__setattr__(self, "pectoral_candidate_mask", pectoral)


def _otsu_threshold(values: np.ndarray, bins: int = 256) -> float:
    finite = values[np.isfinite(values)]
    low, high = np.percentile(finite, [0.5, 99.5])
    if not np.isfinite(low) or not np.isfinite(high) or high <= low:
        raise ValueError("Image has insufficient intensity variation for ROI thresholding")
    histogram, edges = np.histogram(finite, bins=bins, range=(low, high))
    probabilities = histogram.astype(np.float64)
    probabilities /= max(float(probabilities.sum()), 1.0)
    centers = (edges[:-1] + edges[1:]) / 2.0
    cumulative = np.cumsum(probabilities)
    cumulative_mean = np.cumsum(probabilities * centers)
    total_mean = cumulative_mean[-1]
    denominator = cumulative * (1.0 - cumulative)
    between_class = np.zeros_like(denominator)
    valid = denominator > 0
    between_class[valid] = (
        (total_mean * cumulative[valid] - cumulative_mean[valid]) ** 2 / denominator[valid]
    )
    return float(centers[int(np.argmax(between_class))])


def segment_breast_roi(frame: ImageFrame) -> ROIResult:
    """Create a deterministic breast-field mask and, for MLO, a review-only muscle candidate.

    The pectoral output is a geometric candidate region only. It is never subtracted from
    the breast mask and must not be treated as a validated muscle segmentation.
    """
    image = np.asarray(frame.pixels, dtype=np.float64)
    if not np.isfinite(image).all():
        raise ValueError("ROI segmentation requires finite pixels")
    threshold = _otsu_threshold(image)

    border = max(1, min(image.shape) // 20)
    border_values = np.concatenate(
        [
            image[:border, :].ravel(),
            image[-border:, :].ravel(),
            image[:, :border].ravel(),
            image[:, -border:].ravel(),
        ]
    )
    center = image[
        image.shape[0] // 4 : max(image.shape[0] // 4 + 1, 3 * image.shape[0] // 4),
        image.shape[1] // 4 : max(image.shape[1] // 4 + 1, 3 * image.shape[1] // 4),
    ]
    tissue_is_bright = float(np.median(center)) >= float(np.median(border_values))
    mask = image > threshold if tissue_is_bright else image < threshold

    structure = np.ones((5, 5), dtype=bool)
    mask = ndimage.binary_closing(mask, structure=structure, iterations=1)
    labels, count = ndimage.label(mask)
    if count == 0:
        raise ValueError("No candidate breast foreground could be segmented")
    component_sizes = np.bincount(labels.ravel())
    component_sizes[0] = 0
    largest_label = int(np.argmax(component_sizes))
    mask = ndimage.binary_fill_holes(labels == largest_label)

    y_indices, x_indices = np.where(mask)
    if y_indices.size == 0:
        raise ValueError("Breast candidate mask is empty")
    y0, y1 = int(y_indices.min()), int(y_indices.max()) + 1
    x0, x1 = int(x_indices.min()), int(x_indices.max()) + 1
    rows, columns = image.shape
    fraction = float(np.mean(mask))
    warnings: list[str] = []
    if fraction < 0.05 or fraction > 0.95:
        warnings.append("BREAST_MASK_AREA_FRACTION_IMPLAUSIBLE")
    warnings.append("BREAST_MASK_HEURISTIC_REQUIRES_VISUAL_REVIEW")

    pectoral_mask: np.ndarray | None = None
    pectoral_status = "NOT_APPLICABLE"
    pectoral_method = "not_run"
    view = (frame.metadata.view_position or "").upper()
    if "MLO" in view:
        pectoral_status = "UNAVAILABLE_ORIENTATION"
        pectoral_method = "review_only_posterior_superior_candidate_v0"
        left_strip = max(1, columns // 20)
        left_touch = bool(np.any(mask[:, :left_strip]))
        right_touch = bool(np.any(mask[:, -left_strip:]))
        if left_touch != right_touch:
            side = "left" if left_touch else "right"
            pectoral_mask = np.zeros_like(mask, dtype=bool)
            height = max(1, int((y1 - y0) * 0.38))
            width = max(1, int((x1 - x0) * 0.38))
            for y in range(y0, min(y1, y0 + height)):
                remaining = 1.0 - (y - y0) / max(height, 1)
                span = max(1, int(width * remaining))
                if side == "left":
                    pectoral_mask[y, x0 : min(x1, x0 + span)] = True
                else:
                    pectoral_mask[y, max(x0, x1 - span) : x1] = True
            pectoral_mask &= mask
            if np.any(pectoral_mask):
                pectoral_status = "CANDIDATE_REVIEW_REQUIRED"
            else:
                pectoral_status = "CANDIDATE_EMPTY"
            pectoral_method += ":" + side
        warnings.append("PECTORAL_CANDIDATE_IS_NOT_A_MUSCLE_SEGMENTATION_OR_EXCLUSION")

    spacing = frame.metadata.pixel_spacing_mm
    area_mm2 = None
    if spacing is not None:
        area_mm2 = float(np.count_nonzero(mask) * spacing[0] * spacing[1])

    summary = {
        "schema_version": "1.0",
        "evidence_class": frame.evidence_class,
        "synthetic_data": frame.evidence_class == "SYNTHETIC",
        "method": "otsu_foreground_largest_component_closing_fill_v0",
        "status": "HEURISTIC_REQUIRES_REVIEW",
        "breast_mask": {
            "pixels": int(np.count_nonzero(mask)),
            "area_fraction": fraction,
            "area_mm2": area_mm2,
            "bounding_box_yx": [y0, x0, y1, x1],
            "centroid_yx": [float(np.mean(y_indices)), float(np.mean(x_indices))],
        },
        "pectoral_candidate": {
            "status": pectoral_status,
            "method": pectoral_method,
            "pixels": int(np.count_nonzero(pectoral_mask)) if pectoral_mask is not None else 0,
            "automatically_excluded": False,
            "review_required": pectoral_status == "CANDIDATE_REVIEW_REQUIRED",
        },
        "warnings": warnings,
        "limits": [
            "Otsu foreground segmentation is not a validated breast-boundary model.",
            "The pectoral region is only a geometric review candidate for MLO images.",
            "No ROI is considered ground truth without expert annotations and external validation.",
        ],
    }
    return ROIResult(mask, pectoral_mask, summary)
