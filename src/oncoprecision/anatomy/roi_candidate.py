"""Experimental ROI candidate generation; anatomical review is always required."""
from dataclasses import dataclass
from typing import Literal
import numpy as np
from scipy import ndimage
from oncoprecision.contracts import QCCheck, QCReport, QCStatus
from oncoprecision.qc.engine import build_qc_report, evaluate_roi_mask


@dataclass(frozen=True)
class ROICandidate:
    mask: np.ndarray
    threshold: float
    component_count: int
    area_fraction: float
    touches_image_border: bool
    qc_report: QCReport


def otsu_threshold(values: np.ndarray, bins: int = 256) -> float:
    data = np.asarray(values, dtype=np.float64).ravel()
    data = data[np.isfinite(data)]
    if data.size == 0:
        raise ValueError("No finite values available.")
    if float(data.min()) == float(data.max()):
        return float(data.min())
    hist, edges = np.histogram(data, bins=bins)
    centers = (edges[:-1] + edges[1:]) / 2.0
    weights = hist.astype(np.float64)
    w, m = np.cumsum(weights), np.cumsum(weights * centers)
    total_w, total_m = w[-1], m[-1]
    denom = w * (total_w - w)
    numer = np.square(total_m * w - m * total_w)
    variance = np.divide(numer, denom, out=np.zeros_like(numer), where=denom > 0)
    return float(centers[int(np.argmax(variance))])


def generate_roi_candidate(
    pixels: np.ndarray,
    foreground_polarity: Literal["bright", "dark"],
    valid_mask: np.ndarray | None = None,
) -> ROICandidate:
    image = np.asarray(pixels)
    if image.ndim != 2 or image.size == 0:
        raise ValueError("Expected a non-empty 2D image.")
    if not np.issubdtype(image.dtype, np.number) or not np.isfinite(image).all():
        raise ValueError("Image must contain finite numeric values.")
    if foreground_polarity not in {"bright", "dark"}:
        raise ValueError("Specify foreground_polarity as 'bright' or 'dark'.")
    valid = np.ones(image.shape, dtype=bool) if valid_mask is None else np.asarray(valid_mask, dtype=bool)
    if valid.shape != image.shape or not valid.any():
        raise ValueError("valid_mask must match image shape and contain valid pixels.")
    threshold = otsu_threshold(image[valid])
    binary = (image > threshold if foreground_polarity == "bright" else image < threshold) & valid
    labels, count = ndimage.label(binary)
    if count == 0:
        empty = np.zeros(image.shape, dtype=bool)
        report = build_qc_report("roi_candidate", [
            QCCheck("foreground_found", QCStatus.ABSTAIN, "No foreground component found.")
        ])
        return ROICandidate(empty, threshold, 0, 0.0, False, report)
    sizes = np.bincount(labels.ravel())
    sizes[0] = 0
    mask = labels == int(np.argmax(sizes))
    mask = ndimage.binary_closing(mask, structure=np.ones((3, 3), dtype=bool))
    mask = ndimage.binary_fill_holes(mask)
    area_fraction = float(mask.mean())
    border = np.concatenate((mask[0], mask[-1], mask[:, 0], mask[:, -1]))
    touches = bool(border.any())
    checks = list(evaluate_roi_mask(mask, tuple(image.shape)).checks)
    if count > 1:
        checks.append(QCCheck("multiple_components", QCStatus.WARNING,
                              "Largest-component selection may omit smaller anatomy.",
                              {"component_count": int(count)}))
    checks.append(QCCheck(
        "requires_anatomical_reference", QCStatus.REVIEW_REQUIRED,
        "Otsu/largest-component output is a candidate, not an accepted anatomical mask.",
        {"method": "otsu_largest_component_closing_fill",
         "foreground_polarity": foreground_polarity,
         "area_fraction": area_fraction, "touches_image_border": touches},
    ))
    return ROICandidate(mask.astype(bool), threshold, int(count), area_fraction, touches,
                         build_qc_report("roi_candidate", checks))
