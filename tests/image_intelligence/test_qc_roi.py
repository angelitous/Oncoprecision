from __future__ import annotations

import numpy as np

from oncoprecision.image_intelligence.models import ImageFrame, ImageMetadata, ImageProvenance
from oncoprecision.image_intelligence.pipeline import inspect_image
from oncoprecision.image_intelligence.qc import ImageQCPolicy, evaluate_image_qc
from oncoprecision.image_intelligence.roi import segment_breast_roi


def synthetic_frame(view="MLO"):
    rows, columns = 320, 360
    y, x = np.mgrid[:rows, :columns]
    pixels = np.zeros((rows, columns), dtype=np.uint16)
    tissue = ((x - 150) / 130) ** 2 + ((y - 165) / 145) ** 2 < 1
    pixels[tissue] = (700 + 3 * x[tissue] + 2 * y[tissue]).astype(np.uint16)
    pixels[8, 8] = 65535
    metadata = ImageMetadata(
        modality="MG",
        rows=rows,
        columns=columns,
        photometric_interpretation="MONOCHROME2",
        bits_stored=16,
        pixel_spacing_mm=(0.1, 0.1),
        laterality="R",
        view_position=view,
    )
    return ImageFrame(
        pixels,
        metadata,
        ImageProvenance("synthetic", "unit_test_fixture"),
    )


def test_qc_outputs_policy_scoped_metrics_and_synthetic_label():
    frame = synthetic_frame()
    result = evaluate_image_qc(frame, ImageQCPolicy(minimum_rows=32, minimum_columns=32))
    assert result["evidence_class"] == "SYNTHETIC"
    assert result["synthetic_data"] is True
    assert result["clinical_acceptance"] == "NOT_ASSESSED"
    assert "saturated_fraction" in result["metrics"]


def test_roi_produces_breast_mask_and_review_only_pectoral_candidate():
    result = segment_breast_roi(synthetic_frame("MLO"))
    assert result.breast_mask.shape == (320, 360)
    assert np.count_nonzero(result.breast_mask) > 1000
    assert result.summary["status"] == "HEURISTIC_REQUIRES_REVIEW"
    assert result.summary["pectoral_candidate"]["automatically_excluded"] is False


def test_pectoral_candidate_is_not_run_for_cc_view():
    result = segment_breast_roi(synthetic_frame("CC"))
    assert result.pectoral_candidate_mask is None
    assert result.summary["pectoral_candidate"]["status"] == "NOT_APPLICABLE"


def test_pipeline_emits_downstream_references_without_claiming_acceptance():
    result = inspect_image(
        synthetic_frame(),
        qc_policy=ImageQCPolicy(minimum_rows=32, minimum_columns=32),
    )
    assert result.status == "RESEARCH_OUTPUT_REQUIRES_REVIEW"
    assert result.downstream_references["native_pixel_matrix_preserved"] is True
    assert result.qc["clinical_acceptance"] == "NOT_ASSESSED"
