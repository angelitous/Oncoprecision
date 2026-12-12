import numpy as np
from oncoprecision.contracts import QCStatus
from oncoprecision.qc.engine import evaluate_image_array, evaluate_roi_mask


def test_valid_matrix_passes_when_spacing_is_known():
    assert evaluate_image_array(np.arange(100).reshape(10, 10), (0.1, 0.1)).status == QCStatus.PASS


def test_missing_spacing_warns_without_fabricating():
    assert evaluate_image_array(np.arange(100).reshape(10, 10)).status == QCStatus.WARNING


def test_non_finite_pixels_abstain():
    report = evaluate_image_array(np.array([[1.0, np.nan], [2.0, 3.0]]))
    assert report.status == QCStatus.ABSTAIN


def test_structural_roi_still_requires_anatomical_reference():
    mask = np.zeros((8, 8), dtype=bool)
    mask[2:6, 2:6] = True
    assert evaluate_roi_mask(mask, (8, 8)).status == QCStatus.REVIEW_REQUIRED
