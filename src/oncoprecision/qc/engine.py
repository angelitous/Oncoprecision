"""Deterministic technical checks; these are not diagnostic quality claims."""
from collections.abc import Iterable
import numpy as np
from oncoprecision.contracts import QCCheck, QCReport, QCStatus

_RANK = {QCStatus.PASS: 0, QCStatus.WARNING: 1,
         QCStatus.REVIEW_REQUIRED: 2, QCStatus.ABSTAIN: 3}


def build_qc_report(stage: str, checks: Iterable[QCCheck]) -> QCReport:
    items = tuple(checks)
    status = max((c.status for c in items), key=lambda s: _RANK[s], default=QCStatus.PASS)
    return QCReport(stage=stage, status=status, checks=items)


def evaluate_image_array(pixels: np.ndarray,
                         pixel_spacing_mm: tuple[float, float] | None = None) -> QCReport:
    array = np.asarray(pixels)
    if array.ndim != 2:
        return build_qc_report("image_input", [
            QCCheck("two_dimensional", QCStatus.ABSTAIN,
                    "Only single-frame 2D images are supported.", {"ndim": int(array.ndim)})
        ])
    if array.size == 0:
        return build_qc_report("image_input", [
            QCCheck("non_empty", QCStatus.ABSTAIN, "Pixel matrix is empty.")
        ])
    try:
        finite = np.isfinite(array)
    except TypeError:
        return build_qc_report("image_input", [
            QCCheck("numeric", QCStatus.ABSTAIN, "Pixel matrix must be numeric.")
        ])
    checks = []
    if not finite.all():
        checks.append(QCCheck("finite_values", QCStatus.ABSTAIN,
                              "Pixel matrix contains NaN or infinity.",
                              {"finite_fraction": float(finite.mean())}))
    else:
        checks.append(QCCheck("finite_values", QCStatus.PASS, "All pixel values are finite."))
        if float(np.max(array)) == float(np.min(array)):
            checks.append(QCCheck("signal_variation", QCStatus.REVIEW_REQUIRED,
                                  "No intensity variation; verify decoding/acquisition."))
        else:
            checks.append(QCCheck("signal_variation", QCStatus.PASS,
                                  "Image contains intensity variation."))
    if pixel_spacing_mm is None:
        checks.append(QCCheck("pixel_spacing", QCStatus.WARNING,
                              "PixelSpacing unavailable; physical measurements are prohibited."))
    else:
        valid = (len(pixel_spacing_mm) == 2 and
                 all(np.isfinite(v) and v > 0 for v in pixel_spacing_mm))
        checks.append(QCCheck("pixel_spacing", QCStatus.PASS if valid else QCStatus.ABSTAIN,
                              "PixelSpacing valid." if valid else "PixelSpacing invalid."))
    return build_qc_report("image_input", checks)


def evaluate_roi_mask(mask: np.ndarray, image_shape: tuple[int, int]) -> QCReport:
    array = np.asarray(mask)
    if array.ndim != 2 or tuple(array.shape) != tuple(image_shape):
        return build_qc_report("roi_integrity", [
            QCCheck("shape_match", QCStatus.ABSTAIN, "ROI shape must match source image.",
                    {"mask_shape": tuple(array.shape), "image_shape": tuple(image_shape)})
        ])
    if array.dtype != np.bool_ and not np.isin(np.unique(array), [0, 1]).all():
        return build_qc_report("roi_integrity", [
            QCCheck("binary_mask", QCStatus.ABSTAIN, "ROI must contain only boolean/0/1 values.")
        ])
    binary = array.astype(bool, copy=False)
    area = int(binary.sum())
    fraction = float(binary.mean())
    status = QCStatus.ABSTAIN if area == 0 or area == binary.size else QCStatus.PASS
    structural = QCCheck("non_degenerate_mask", status,
                         "ROI empty/full." if status == QCStatus.ABSTAIN
                         else "ROI structurally non-degenerate.",
                         {"area_pixels": area, "area_fraction": fraction})
    anatomical = QCCheck("anatomical_reference", QCStatus.REVIEW_REQUIRED,
                         "Structural validity does not establish anatomical correctness.",
                         {"reference_available": False})
    return build_qc_report("roi_integrity", [structural, anatomical])
