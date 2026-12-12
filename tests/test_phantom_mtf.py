import json
import math
from dataclasses import replace

import numpy as np
import pytest
from scipy.special import erf

from oncoprecision.contracts import ImageMetadata, QCStatus
from oncoprecision.phantom.mtf import (
    DM_PROCESSING,
    MTFAnalysisState,
    MTFAxis,
    MammographyMTFConfig,
    MammographyMTFExposure,
    analyze_iaea_mammography_mtf,
)


def make_case(
    *,
    angle_deg=3.0,
    sigma_mm=0.06,
    edge_axis=MTFAxis.ROW,
    noise_sd=0.0,
    imager_spacing=(0.05, 0.05),
    pixel_spacing=(0.05, 0.05),
):
    rows, columns = 180, 250
    spacing_row, spacing_column = 0.05, 0.05
    row, column = np.indices((rows, columns), dtype=np.float64)
    x = (column + 0.5) * spacing_column
    y = (row + 0.5) * spacing_row
    angle = math.radians(angle_deg)

    if edge_axis is MTFAxis.ROW:
        line = 4.5 + math.tan(angle) * (x - 6.0)
        distance = (y - line) / math.sqrt(1.0 + math.tan(angle) ** 2)
        chest_wall_axis = 0.0
    else:
        line = 6.0 + math.tan(angle) * (y - 4.5)
        distance = (x - line) / math.sqrt(1.0 + math.tan(angle) ** 2)
        chest_wall_axis = 90.0

    pixels = 0.5 * (1.0 + erf(distance / (math.sqrt(2.0) * sigma_mm)))
    if noise_sd:
        rng = np.random.default_rng(741)
        pixels = pixels + rng.normal(0.0, noise_sd, pixels.shape)
    pixels = pixels.astype(np.float32)

    metadata = ImageMetadata(
        modality="MG",
        sop_class_uid=DM_PROCESSING,
        rows=rows,
        columns=columns,
        number_of_frames=1,
        photometric_interpretation="MONOCHROME2",
        imager_pixel_spacing_mm=imager_spacing,
        pixel_spacing_mm=pixel_spacing,
        manufacturer="Hologic",
        manufacturer_model_name="Selenia Dimensions",
        kvp=28.0,
        exposure_mas=16.0,
        anode_target_material="W",
        filter_type="Rh",
        filter_materials=("Rh",),
        exposure_control_mode="MANUAL",
        detector_type="DIRECT",
        detector_configuration="FULL_FIELD",
    )
    exposure = MammographyMTFExposure(
        pixels=pixels,
        metadata=metadata,
        image_artifact_reference="artifact://synthetic-mtf-edge-001",
        image_artifact_sha256="a" * 64,
        image_pipeline_id="synthetic-linearized-processing-v1",
        linearized_pixels=True,
        linearization_reference="synthetic Gaussian edge signal; known linear detector response",
        exposure_setting_reference="synthetic average-breast manual exposure",
    )
    config = MammographyMTFConfig(
        scanner_profile_id="scanner-class-test",
        phantom_internal_id="phantom-test",
        mtf_tool_internal_id="edge-tool-test",
        mtf_tool_material="tungsten",
        attenuator_thickness_mm=0.1,
        pmma_equivalent_thickness_mm=45.0,
        tool_height_above_support_mm=45.0,
        iaea_45mm_geometry_confirmed=True,
        manual_average_breast_technique_confirmed=True,
        chest_wall_axis_angle_deg=chest_wall_axis,
        edge_axis=edge_axis,
        roi_row_start_px=20,
        roi_column_start_px=10,
        roi_height_px=140,
        roi_width_px=230,
        edge_location_reviewed=True,
        edge_orientation_reviewed=True,
        esf_half_width_mm=0.6,
        oversampling_factor=4,
        minimum_pixels_per_bin=4,
        minimum_profile_fraction=0.7,
    )
    return exposure, config, sigma_mm


def gaussian_mtf(frequency, sigma):
    return math.exp(-2.0 * math.pi**2 * sigma**2 * frequency**2)


def test_slanted_edge_recovers_gaussian_presampling_mtf():
    exposure, config, sigma = make_case()
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.MEASURED
    assert result.edge_tilt_relative_to_chest_wall_deg == pytest.approx(3.0, abs=0.15)
    assert result.edge_fit_r_squared > 0.999
    normal_angle = math.radians(result.mtf_normal_axis_angle_deg)
    expected_nyquist = min(
        1.0 / (2.0 * 0.05 * abs(math.cos(normal_angle))),
        1.0 / (2.0 * 0.05 * abs(math.sin(normal_angle))),
    )
    assert result.nyquist_frequency_cycles_per_mm == pytest.approx(expected_nyquist)
    expected_50 = math.sqrt(math.log(2.0) / (2.0 * math.pi**2 * sigma**2))
    expected_20 = math.sqrt(math.log(5.0) / (2.0 * math.pi**2 * sigma**2))
    assert result.mtf50_cycles_per_mm == pytest.approx(expected_50, rel=0.12)
    assert result.mtf20_cycles_per_mm == pytest.approx(expected_20, rel=0.12)
    assert result.mtf_at_2_5_cycles_per_mm == pytest.approx(gaussian_mtf(2.5, sigma), rel=0.12)
    assert result.mtf_at_5_cycles_per_mm == pytest.approx(gaussian_mtf(5.0, sigma), rel=0.12)
    assert result.mtf_at_7_5_cycles_per_mm == pytest.approx(gaussian_mtf(7.5, sigma), rel=0.18)
    assert result.mtf_normal_axis_angle_deg == pytest.approx(93.0, abs=0.15)


def test_vertical_edge_axis_is_supported():
    exposure, config, _ = make_case(edge_axis=MTFAxis.COLUMN)
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.MEASURED
    assert result.edge_tilt_relative_to_chest_wall_deg == pytest.approx(3.0, abs=0.15)
    assert result.edge_angle_deg == pytest.approx(87.0, abs=0.15)
    assert result.mtf_normal_axis_angle_deg == pytest.approx(177.0, abs=0.15)


def test_measurements_transfer_to_equipment_qa():
    exposure, config, _ = make_case()
    result = analyze_iaea_mammography_mtf(exposure, config)
    measurements = {item.metric_name: item for item in result.to_qa_measurements()}

    assert measurements["mtf50_frequency"].unit == "cycles/mm"
    assert measurements["mtf_at_5_cycles_per_mm"].unit == "dimensionless"
    assert measurements["mtf50_frequency"].value == pytest.approx(result.mtf50_cycles_per_mm)


def test_serialization_has_curve_and_source_provenance_but_not_pixels():
    exposure, config, _ = make_case()
    result = analyze_iaea_mammography_mtf(exposure, config)
    payload = json.loads(json.dumps(result.to_dict()))

    assert payload["interpretation"] == "CONTINUOUS_MTF_MEASUREMENTS_ONLY_NO_AUTOMATIC_ACCEPTANCE"
    assert payload["clinical_interpretation"] is False
    assert payload["image_artifact_sha256"] == "a" * 64
    assert payload["linearization_reference"].startswith("synthetic")
    assert len(payload["frequency_samples_cycles_per_mm"]) == len(payload["mtf_samples"])
    assert "pixels" not in payload


def test_edge_angle_outside_iaea_placement_range_is_reviewed_not_accepted():
    exposure, config, _ = make_case(angle_deg=8.0)
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.MEASURED
    assert result.qc_report.status is QCStatus.REVIEW_REQUIRED
    check = next(item for item in result.qc_report.checks if item.name == "edge_fit_and_sampling")
    assert "outside" in check.details["review_items"][0]


def test_for_presentation_sop_class_is_rejected():
    exposure, config, _ = make_case()
    exposure = replace(
        exposure,
        metadata=replace(
            exposure.metadata,
            sop_class_uid="1.2.840.10008.5.1.4.1.1.1.2",
        ),
    )
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN
    assert "For Processing" in result.qc_report.checks[0].details["blockers"][0]


def test_derived_image_is_rejected():
    exposure, config, _ = make_case()
    exposure = replace(
        exposure,
        metadata=replace(exposure.metadata, image_type=("DERIVED", "PRIMARY")),
    )
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN
    assert any(
        "Derived images" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_missing_external_linearization_reference_abstains():
    exposure, config, _ = make_case()
    exposure = replace(exposure, linearized_pixels=False)
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN
    assert result.to_qa_measurements() == ()


def test_spacing_fallback_is_explicit_and_reviewed():
    exposure, config, _ = make_case(imager_spacing=None)
    config = replace(config, allow_pixel_spacing_fallback=True)
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.MEASURED
    assert result.spacing_source == "PIXEL_SPACING_EXPLICIT_FALLBACK"
    assert result.qc_report.status is QCStatus.REVIEW_REQUIRED


def test_missing_detector_spacing_abstains():
    exposure, config, _ = make_case(imager_spacing=None)
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.NOT_EVALUABLE


def test_unreviewed_edge_location_abstains():
    exposure, config, _ = make_case()
    config = replace(config, edge_location_reviewed=False)
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.NOT_EVALUABLE


def test_missing_operator_geometry_confirmation_abstains():
    exposure, config, _ = make_case()
    config = replace(config, iaea_45mm_geometry_confirmed=False)
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.NOT_EVALUABLE


def test_invalid_artifact_hash_abstains():
    exposure, config, _ = make_case()
    exposure = replace(exposure, image_artifact_sha256="bad")
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.NOT_EVALUABLE


def test_multiframe_input_abstains():
    exposure, config, _ = make_case()
    exposure = replace(
        exposure,
        metadata=replace(exposure.metadata, number_of_frames=2),
    )
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.NOT_EVALUABLE


def test_constant_image_abstains():
    exposure, config, _ = make_case()
    exposure = replace(exposure, pixels=np.ones_like(exposure.pixels))
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.NOT_EVALUABLE


def test_complex_pixel_values_abstain():
    exposure, config, _ = make_case()
    exposure = replace(exposure, pixels=exposure.pixels.astype(np.complex64))
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN
    assert any(
        "real numbers" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_roi_outside_image_abstains():
    exposure, config, _ = make_case()
    config = replace(config, roi_row_start_px=50, roi_height_px=500)
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.NOT_EVALUABLE


def test_no_edge_on_both_sides_inside_roi_abstains():
    exposure, config, _ = make_case()
    config = replace(config, roi_row_start_px=0, roi_height_px=20)
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.NOT_EVALUABLE


def test_noise_remains_an_explicit_measurement_limitation():
    exposure, config, _ = make_case(noise_sd=0.01)
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.MEASURED
    assert any("noise" in item.lower() for item in result.limitations)


def test_monotonic_esf_adjustment_is_reported():
    exposure, config, _ = make_case(noise_sd=0.01)
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.MEASURED
    assert result.esf_monotonic_adjustment_rms is not None


@pytest.mark.parametrize(
    "field,value",
    [
        ("attenuator_thickness_mm", -0.1),
        ("pmma_equivalent_thickness_mm", 0.0),
        ("tool_height_above_support_mm", float("nan")),
        ("manual_average_breast_technique_confirmed", False),
        ("edge_orientation_reviewed", False),
        ("esf_half_width_mm", 0.0),
        ("oversampling_factor", 1),
        ("minimum_pixels_per_bin", 0),
        ("minimum_profile_fraction", 1.2),
    ],
)
def test_invalid_protocol_configuration_abstains(field, value):
    exposure, config, _ = make_case()
    config = replace(config, **{field: value})
    result = analyze_iaea_mammography_mtf(exposure, config)

    assert result.state is MTFAnalysisState.NOT_EVALUABLE
