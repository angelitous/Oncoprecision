import numpy as np
import pytest

from oncoprecision.contracts import ImageMetadata, QCStatus
from oncoprecision.phantom.uniformity import (
    IAEA_UNIFORMITY_PROTOCOL_ID,
    UniformityAnalysisConfig,
    UniformityAnalysisState,
    analyze_iaea_mammography_uniformity,
)


DM_PRESENTATION = "1.2.840.10008.5.1.4.1.1.1.2"


def make_metadata(
    *,
    imager_spacing=(0.1, 0.1),
    pixel_spacing=(0.1, 0.1),
    rows=400,
    columns=400,
    frames=1,
    sop_class=DM_PRESENTATION,
):
    return ImageMetadata(
        modality="MG",
        sop_class_uid=sop_class,
        rows=rows,
        columns=columns,
        number_of_frames=frames,
        photometric_interpretation="MONOCHROME2",
        imager_pixel_spacing_mm=imager_spacing,
        pixel_spacing_mm=pixel_spacing,
    )


def make_config(**overrides):
    values = {
        "phantom_internal_id": "phantom-site-ref-01",
        "aec_mode": "STANDARD",
        "most_frequently_used_aec_confirmed": True,
        "pmma_homogeneity_inspected": True,
        "full_receptor_coverage_confirmed": True,
        "flat_field_correction_applied": True,
        "pmma_nominal_thickness_mm": 45.0,
        "roi_area_mm2": 100.0,
        "minimum_roi_mask_coverage": 1.0,
        "analysis_region_reviewed": True,
    }
    values.update(overrides)
    return UniformityAnalysisConfig(**values)


def test_uniform_image_has_zero_local_and_global_uniformity():
    image = np.full((400, 400), 1000, dtype=np.uint16)
    mask = np.ones(image.shape, dtype=bool)
    result = analyze_iaea_mammography_uniformity(
        image, make_metadata(), make_config(), mask
    )
    assert result.state is UniformityAnalysisState.MEASURED
    assert result.protocol_id == IAEA_UNIFORMITY_PROTOCOL_ID
    assert result.spacing_source == "IMAGER_PIXEL_SPACING"
    assert result.grid_shape == (4, 4)
    assert result.roi_count == 16
    assert result.local_uniformity_percent == 0.0
    assert result.global_uniformity_percent == 0.0
    assert result.qc_report.status is QCStatus.PASS


def test_single_roi_perturbation_is_detected_by_local_and_global_metrics():
    image = np.full((400, 400), 1000, dtype=np.uint16)
    image[100:200, 100:200] = 1100
    result = analyze_iaea_mammography_uniformity(
        image, make_metadata(), make_config(), np.ones(image.shape, dtype=bool)
    )
    assert result.local_uniformity_percent == pytest.approx(10.0)
    assert result.global_uniformity_percent > 9.0
    assert result.local_worst_comparison is not None
    assert result.global_worst_roi_id == "r001c001"


def test_imager_pixel_spacing_is_preferred_over_patient_plane_pixel_spacing():
    image = np.full((400, 400), 1000, dtype=np.uint16)
    metadata = make_metadata(imager_spacing=(0.1, 0.1), pixel_spacing=(0.2, 0.2))
    result = analyze_iaea_mammography_uniformity(
        image, metadata, make_config(), np.ones(image.shape, dtype=bool)
    )
    assert result.spacing_source == "IMAGER_PIXEL_SPACING"
    assert result.rois[0].width_px == 100
    assert result.rois[0].height_px == 100


def test_pixel_spacing_fallback_requires_explicit_enable_and_emits_warning():
    image = np.full((400, 400), 1000, dtype=np.uint16)
    metadata = make_metadata(imager_spacing=None)
    denied = analyze_iaea_mammography_uniformity(
        image, metadata, make_config(), np.ones(image.shape, dtype=bool)
    )
    assert denied.state is UniformityAnalysisState.NOT_EVALUABLE
    assert denied.qc_report.status is QCStatus.ABSTAIN

    allowed = analyze_iaea_mammography_uniformity(
        image,
        metadata,
        make_config(allow_pixel_spacing_fallback=True),
        np.ones(image.shape, dtype=bool),
    )
    checks = {item.name: item.status for item in allowed.qc_report.checks}
    assert allowed.state is UniformityAnalysisState.MEASURED
    assert allowed.spacing_source == "PIXEL_SPACING_EXPLICIT_FALLBACK"
    assert checks["detector_plane_pixel_spacing"] is QCStatus.WARNING


def test_local_uniformity_requires_eight_neighbours_and_global_scope_is_conditional():
    image = np.full((200, 200), 1000, dtype=np.uint16)
    not_flat_field_corrected = analyze_iaea_mammography_uniformity(
        image, make_metadata(rows=200, columns=200),
        make_config(flat_field_correction_applied=False),
        np.ones(image.shape, dtype=bool),
    )
    assert not_flat_field_corrected.local_uniformity_percent is None
    assert not_flat_field_corrected.global_uniformity_percent is None
    assert not_flat_field_corrected.state is UniformityAnalysisState.NOT_EVALUABLE

    unknown_flat_field = analyze_iaea_mammography_uniformity(
        np.full((400, 400), 1000, dtype=np.uint16),
        make_metadata(),
        make_config(flat_field_correction_applied=None),
        np.ones((400, 400), dtype=bool),
    )
    assert unknown_flat_field.local_uniformity_percent == 0.0
    assert unknown_flat_field.global_uniformity_percent is None
    checks = {item.name: item.status for item in unknown_flat_field.qc_report.checks}
    assert checks["global_uniformity"] is QCStatus.REVIEW_REQUIRED


def test_unreviewed_or_missing_analysis_mask_requires_review():
    image = np.full((400, 400), 1000, dtype=np.uint16)
    result = analyze_iaea_mammography_uniformity(
        image, make_metadata(), make_config(analysis_region_reviewed=False), None
    )
    assert result.state is UniformityAnalysisState.MEASURED
    assert result.local_uniformity_percent == 0.0
    assert result.qc_report.status is QCStatus.REVIEW_REQUIRED


def test_invalid_procedure_attestation_abstains():
    image = np.full((400, 400), 1000, dtype=np.uint16)
    result = analyze_iaea_mammography_uniformity(
        image,
        make_metadata(),
        make_config(full_receptor_coverage_confirmed=False),
        np.ones(image.shape, dtype=bool),
    )
    assert result.state is UniformityAnalysisState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN


def test_rejects_non_2d_non_mammography_or_mismatched_metadata():
    image = np.full((400, 400), 1000, dtype=np.uint16)
    multi = analyze_iaea_mammography_uniformity(
        image, make_metadata(frames=2), make_config(), np.ones(image.shape, dtype=bool)
    )
    other_sop = analyze_iaea_mammography_uniformity(
        image,
        make_metadata(sop_class="1.2.840.10008.5.1.4.1.1.7"),
        make_config(),
        np.ones(image.shape, dtype=bool),
    )
    mismatch = analyze_iaea_mammography_uniformity(
        image,
        make_metadata(rows=200),
        make_config(),
        np.ones(image.shape, dtype=bool),
    )
    assert multi.state is UniformityAnalysisState.NOT_EVALUABLE
    assert other_sop.state is UniformityAnalysisState.NOT_EVALUABLE
    assert mismatch.state is UniformityAnalysisState.NOT_EVALUABLE


def test_non_positive_mean_and_bad_mask_abstain():
    negative = np.full((400, 400), -5, dtype=np.int16)
    result = analyze_iaea_mammography_uniformity(
        negative, make_metadata(), make_config(), np.ones(negative.shape, dtype=bool)
    )
    assert result.state is UniformityAnalysisState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN

    bad_mask = analyze_iaea_mammography_uniformity(
        np.full((400, 400), 1000, dtype=np.uint16),
        make_metadata(),
        make_config(),
        np.ones((10, 10), dtype=bool),
    )
    assert bad_mask.state is UniformityAnalysisState.NOT_EVALUABLE
    assert bad_mask.qc_report.status is QCStatus.ABSTAIN


def test_roi_area_must_meet_protocol_minimum():
    image = np.full((400, 400), 1000, dtype=np.uint16)
    result = analyze_iaea_mammography_uniformity(
        image, make_metadata(), make_config(roi_area_mm2=9.99),
        np.ones(image.shape, dtype=bool),
    )
    assert result.state is UniformityAnalysisState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN


def test_continuous_metrics_convert_into_equipment_qa_measurements():
    result = analyze_iaea_mammography_uniformity(
        np.full((400, 400), 1000, dtype=np.uint16),
        make_metadata(),
        make_config(),
        np.ones((400, 400), dtype=bool),
    )
    measurements = result.to_qa_measurements()
    assert [item.metric_name for item in measurements] == [
        "local_uniformity", "global_uniformity"
    ]
    assert all(item.unit == "%" for item in measurements)
    assert all(item.standard_uncertainty is None for item in measurements)
