import numpy as np
from oncoprecision.contracts import ImageMetadata, QCStatus
from oncoprecision.pipeline import analyze_pixels


def test_array_path_profiles_and_returns_roi_candidate_for_review():
    image = np.zeros((64, 64), dtype=np.uint8)
    image[12:54, 18:50] = 180
    result = analyze_pixels(image, ImageMetadata(modality="MG"), "bright")
    summary = result.to_summary()
    assert result.profile is not None
    assert result.roi_candidate is not None
    assert result.qc_report.status == QCStatus.REVIEW_REQUIRED
    assert summary["clinical_interpretation"] is False
    assert summary["roi"]["review_required"] is True
