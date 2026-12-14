import numpy as np
from oncoprecision.contracts import QCStatus
from oncoprecision.anatomy.roi_candidate import generate_roi_candidate, otsu_threshold


def test_otsu_handles_constant_image():
    assert otsu_threshold(np.full((5, 5), 7)) == 7.0


def test_roi_is_a_review_required_candidate():
    image = np.zeros((64, 64), dtype=np.uint8)
    image[12:54, 18:50] = 180
    result = generate_roi_candidate(image, "bright")
    assert result.mask.shape == image.shape
    assert result.mask.any()
    assert result.area_fraction > 0
    assert result.qc_report.status == QCStatus.REVIEW_REQUIRED
