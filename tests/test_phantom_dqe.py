import math
from dataclasses import replace

import numpy as np
import pytest

from oncoprecision.contracts import ImageMetadata, QCCheck, QCStatus
from oncoprecision.phantom.dqe import (
    DQEAirKermaAtDetector,
    DQEAnalysisState,
    DQEInputFluenceCalibration,
    DQEDirectionalMTFInput,
    DQELevelUncertaintyInput,
    DQEFrequencyAxis,
    MammographyDQEConfig,
    analyze_mammography_dqe,
)
from oncoprecision.phantom.mtf import (
    MTFAnalysisState,
    MTFAxis,
    MammographyMTFConfig,
    MammographyMTFExposure,
    analyze_iaea_mammography_mtf,
)
from oncoprecision.phantom.nps import (
    IEC_NPS_SOURCE_REFERENCE,
    MAMMOGRAPHY_NPS_METHOD_ID,
    MAMMOGRAPHY_NPS_METHOD_VERSION,
    MammographyNPSProvenance,
    MammographyNPSResult,
    NPSAnalysisState,
)
from oncoprecision.phantom.nps_series import (
    NPS_MULTI_LEVEL_METHOD_ID,
    NPS_MULTI_LEVEL_METHOD_VERSION,
    NPS_REQUIRED_EXPOSURE_MULTIPLIERS,
    MammographyNPSLevelInput,
    MammographyNPSMultiLevelResult,
    NPSExposureLevelSummary,
    NPSMultiLevelState,
)
from oncoprecision.phantom.response_noise import KermaSource
from oncoprecision.qc.engine import build_qc_report


FREQUENCIES = tuple(index / (256 * 0.05) for index in range(129))
NPS_VALUE = 0.001
NNPS_VALUE = 0.01
Q0 = 1_000.0
KAD_1X = 50.0
CALIBRATION_STATE = "detector-calibration-state-v1"
PIPELINE = "linearized-clinical-pipeline-v1"
LINEARIZATION = "inverse-response-curve-v1"
FFC_REFERENCE = "clinical-flat-field-correction-v1"


def make_nps_series(**overrides):
    levels = []
    summaries = []
    for index, multiplier in enumerate(NPS_REQUIRED_EXPOSURE_MULTIPLIERS):
        manufacturer = overrides.get("manufacturer", "Hologic")
        model = overrides.get("manufacturer_model_name", "Selenia Dimensions")
        kvp = overrides.get("kvp", 28.0)
        filter_type = overrides.get("filter_type", "Rh")
        detector_state = overrides.get("detector_calibration_state_reference", CALIBRATION_STATE)
        flat_field_ref = overrides.get("flat_field_correction_reference", FFC_REFERENCE)
        flat_field_applied = overrides.get("flat_field_correction_applied", True)
        pipeline = overrides.get("image_pipeline_id", PIPELINE)
        linearization = overrides.get("linearization_reference", LINEARIZATION)
        nnps_horizontal = tuple(
            overrides.get("nnps_horizontal", (NNPS_VALUE,) * len(FREQUENCIES))
        )
        nnps_vertical = tuple(
            overrides.get("nnps_vertical", (NNPS_VALUE,) * len(FREQUENCIES))
        )
        frequency_horizontal = tuple(
            overrides.get("frequency_horizontal_cycles_per_mm", FREQUENCIES)
        )
        frequency_vertical = tuple(
            overrides.get("frequency_vertical_cycles_per_mm", FREQUENCIES)
        )
        frequency_row = tuple(
            (index - 128) / (256 * 0.05) for index in range(256)
        )
        frequency_column = frequency_row
        matrix = tuple(tuple(NPS_VALUE for _ in range(256)) for _ in range(256))
        kerma = 80.0 * multiplier
        provenance = tuple(
            MammographyNPSProvenance(
                exposure_index=exposure_index,
                image_artifact_reference=f"flatfield://level-{multiplier:g}-{exposure_index}",
                image_artifact_sha256=f"{int(multiplier * 1000) + exposure_index + 1:064x}",
                image_pipeline_id=pipeline,
                linearization_reference=linearization,
                exposure_setting_reference=f"acquisition-{multiplier:g}",
                air_kerma_ugy=kerma,
                kerma_source=KermaSource.CALIBRATED_DOSIMETER.value,
                kerma_kind="INCIDENT_AIR_KERMA",
                kerma_reference=f"flatfield-kerma-{multiplier:g}-{exposure_index}",
                environment_reference=f"environment-{multiplier:g}-{exposure_index}",
            )
            for exposure_index in range(2)
        )
        result = MammographyNPSResult(
            method_id=MAMMOGRAPHY_NPS_METHOD_ID,
            method_version=MAMMOGRAPHY_NPS_METHOD_VERSION,
            standard_reference=IEC_NPS_SOURCE_REFERENCE,
            state=NPSAnalysisState.MEASURED,
            qc_report=build_qc_report(
                "test_nps",
                [QCCheck("synthetic", QCStatus.PASS, "synthetic NPS result")],
            ),
            scanner_profile_id="scanner-profile-dqe-test",
            exposure_level_reference=f"nps-level-{multiplier:g}",
            acquisition_setting_reference=f"acquisition-{multiplier:g}",
            detector_calibration_state_reference=detector_state,
            flat_field_review_reference="flatfield-review-record",
            flat_field_correction_reference=flat_field_ref,
            flat_field_correction_applied=flat_field_applied,
            operator_reference="operator-pseudonym",
            manufacturer=manufacturer,
            manufacturer_model_name=model,
            kvp=kvp,
            anode_target_material="W",
            filter_type=filter_type,
            filter_materials=(filter_type,),
            exposure_control_mode="MANUAL",
            detector_type="DIRECT",
            detector_configuration="FULL_FIELD",
            offset_calibration_event_reference=None,
            offset_calibration_only_attested=False,
            linearized_signal_unit="linearized-detector-count",
            nps_unit="linearized-detector-count^2 mm^2",
            nnps_unit="mm^2",
            spacing_source="IMAGER_PIXEL_SPACING",
            pixel_spacing_row_mm=0.05,
            pixel_spacing_column_mm=0.05,
            analysis_roi_bounds_px=(200, 200, 1000, 1000),
            analysis_region_width_mm=50.0,
            analysis_region_height_mm=50.0,
            trend_removal_method="QUADRATIC_2D",
            window_size_px=256,
            overlap_px=128,
            exposure_count=2,
            source_pixel_count=8_000_000,
            roi_count=72,
            linearized_signal_mean=100.0,
            air_kerma_mean_ugy=kerma,
            air_kerma_standard_deviation_ugy=0.2,
            air_kerma_max_relative_deviation_percent=0.2,
            air_kerma_source=KermaSource.CALIBRATED_DOSIMETER.value,
            air_kerma_kind="INCIDENT_AIR_KERMA",
            frequency_row_cycles_per_mm=frequency_row,
            frequency_column_cycles_per_mm=frequency_column,
            nps_2d=matrix,
            nnps_2d=matrix,
            frequency_horizontal_cycles_per_mm=frequency_horizontal,
            nps_horizontal=(NPS_VALUE,) * len(frequency_horizontal),
            nnps_horizontal=nnps_horizontal,
            frequency_vertical_cycles_per_mm=frequency_vertical,
            nps_vertical=(NPS_VALUE,) * len(frequency_vertical),
            nnps_vertical=nnps_vertical,
            provenance=provenance,
            limitations=("Synthetic test data.",),
        )
        levels.append(MammographyNPSLevelInput(multiplier, result))
        summaries.append(NPSExposureLevelSummary(
            exposure_multiplier=multiplier,
            exposure_level_reference=result.exposure_level_reference,
            acquisition_setting_reference=result.acquisition_setting_reference,
            target_incident_air_kerma_ugy=kerma,
            measured_incident_air_kerma_ugy=kerma,
            relative_kerma_deviation_percent=0.0,
            detector_calibration_state_reference=detector_state,
            offset_calibration_event_reference=None,
            offset_calibration_only_attested=False,
            image_count=2,
            source_pixel_count=8_000_000,
            roi_count=72,
            nps_unit=result.nps_unit,
            nnps_available=True,
        ))
    return MammographyNPSMultiLevelResult(
        method_id=NPS_MULTI_LEVEL_METHOD_ID,
        method_version=NPS_MULTI_LEVEL_METHOD_VERSION,
        study_id="nps-seven-level-study",
        state=NPSMultiLevelState.MEASURED,
        qc_report=build_qc_report(
            "nps_series",
            [QCCheck("synthetic", QCStatus.PASS, "synthetic seven-level series")],
        ),
        scanner_profile_id="scanner-profile-dqe-test",
        reference_exposure_level_reference="nps-level-1",
        reference_incident_air_kerma_ugy=80.0,
        relative_kerma_tolerance_percent=2.0,
        offset_calibration_exception_used=False,
        offset_calibration_policy_reference=None,
        level_summaries=tuple(summaries),
        nps_levels=tuple(levels),
        limitations=("Synthetic test data.",),
    )


def make_mtf(axis, artifact_reference, artifact_hash):
    rows, columns = 180, 250
    row, column = np.indices((rows, columns), dtype=np.float64)
    spacing = 0.05
    x = (column + 0.5) * spacing
    y = (row + 0.5) * spacing
    angle = math.radians(3.0)
    if axis is MTFAxis.ROW:
        line = 4.5 + math.tan(angle) * (x - 6.0)
        distance = (y - line) / math.sqrt(1.0 + math.tan(angle) ** 2)
        chest_axis = 0.0
    else:
        line = 6.0 + math.tan(angle) * (y - 4.5)
        distance = (x - line) / math.sqrt(1.0 + math.tan(angle) ** 2)
        chest_axis = 90.0
    sigma = 0.06
    from scipy.special import erf

    pixels = (
        0.5 * (1.0 + erf(distance / (math.sqrt(2.0) * sigma)))
    ).astype(np.float32)
    metadata = ImageMetadata(
        modality="MG",
        sop_class_uid="1.2.840.10008.5.1.4.1.1.1.2.1",
        image_type=("ORIGINAL", "PRIMARY"),
        rows=rows,
        columns=columns,
        number_of_frames=1,
        samples_per_pixel=1,
        photometric_interpretation="MONOCHROME2",
        imager_pixel_spacing_mm=(spacing, spacing),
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
        image_artifact_reference=artifact_reference,
        image_artifact_sha256=artifact_hash,
        image_pipeline_id=PIPELINE,
        linearized_pixels=True,
        linearization_reference=LINEARIZATION,
        exposure_setting_reference="mtf-manual-setting-reference",
    )
    config = MammographyMTFConfig(
        scanner_profile_id="scanner-profile-dqe-test",
        phantom_internal_id="phantom-dqe-test",
        mtf_tool_internal_id="mtf-edge-tool-test",
        mtf_tool_material="tungsten",
        attenuator_thickness_mm=0.1,
        pmma_equivalent_thickness_mm=45.0,
        tool_height_above_support_mm=45.0,
        iaea_45mm_geometry_confirmed=True,
        manual_average_breast_technique_confirmed=True,
        chest_wall_axis_angle_deg=chest_axis,
        edge_axis=axis,
        roi_row_start_px=20,
        roi_column_start_px=10,
        roi_height_px=140,
        roi_width_px=230,
        edge_location_reviewed=True,
        edge_orientation_reviewed=True,
        detector_calibration_state_reference=CALIBRATION_STATE,
        flat_field_correction_reference=FFC_REFERENCE,
        flat_field_correction_applied=True,
    )
    result = analyze_iaea_mammography_mtf(exposure, config)
    assert result.state is MTFAnalysisState.MEASURED
    return DQEDirectionalMTFInput(
        axis=(
            DQEFrequencyAxis.HORIZONTAL
            if axis is MTFAxis.COLUMN
            else DQEFrequencyAxis.VERTICAL
        ),
        mtf_result=result,
        relative_standard_uncertainty=(0.02,) * len(result.mtf_samples),
        uncertainty_reference=f"mtf-relative-uncertainty-{axis.value.lower()}",
    )


def make_fluence(**overrides):
    values = {
        "q0_photons_per_mm2_per_ugy": Q0,
        "spectrum_reference": "spectrum://hologic-w-rh-28kv",
        "fluence_calculation_reference": "spectrum-integration-method-v1",
        "q0_calibration_reference": "q0-calibration-record-01",
        "beam_quality_reference": "beam-quality-record-28kv-w-rh-01",
        "first_hvl_mm_al": 0.55,
        "hvl_measurement_reference": "first-hvl-measurement-01",
        "manufacturer": "Hologic",
        "manufacturer_model_name": "Selenia Dimensions",
        "kvp": 28.0,
        "anode_target_material": "W",
        "filter_type": "Rh",
        "filter_materials": ("Rh",),
        "relative_standard_uncertainty": 0.04,
        "uncertainty_reference": "spectrum-q0-uncertainty-budget-01",
    }
    values.update(overrides)
    return DQEInputFluenceCalibration(**values)


def make_detector_plane_kerma(overrides=None):
    overrides = overrides or {}
    values = []
    series = make_nps_series()
    result_by_multiplier = {
        item.exposure_multiplier: item.nps_result
        for item in series.nps_levels
    }
    for multiplier in NPS_REQUIRED_EXPOSURE_MULTIPLIERS:
        nps_level = result_by_multiplier[multiplier]
        values.append(DQEAirKermaAtDetector(
            exposure_multiplier=multiplier,
            exposure_level_reference=nps_level.exposure_level_reference,
            acquisition_setting_reference=nps_level.acquisition_setting_reference,
            kerma_at_detector_ugy=KAD_1X * multiplier,
            kerma_source=KermaSource.CALIBRATED_DOSIMETER,
            kerma_reference=f"detector-plane-kerma-{multiplier:g}",
            dosimeter_calibration_reference="dosimeter-calibration-certificate-01",
            measurement_position_reference="detector-plane-measurement-position-01",
            detector_plane_correction_reference="inverse-square-correction-procedure-v1",
            detector_plane_correction_applied=True,
            relative_standard_uncertainty=0.03,
            uncertainty_reference=f"detector-plane-kerma-uncertainty-{multiplier:g}",
        ))
    for index, replacement in overrides.items():
        values[index] = replace(values[index], **replacement)
    return tuple(values)


def make_nnps_uncertainty(**overrides):
    values = []
    for multiplier in NPS_REQUIRED_EXPOSURE_MULTIPLIERS:
        values.append(DQELevelUncertaintyInput(
            exposure_multiplier=multiplier,
            horizontal_nnps_relative_standard_uncertainty=(0.05,) * len(FREQUENCIES),
            vertical_nnps_relative_standard_uncertainty=(0.05,) * len(FREQUENCIES),
            uncertainty_reference=f"nnps-uncertainty-{multiplier:g}",
        ))
    for index, replacement in overrides.items():
        values[index] = replace(values[index], **replacement)
    return tuple(values)


def make_config(**overrides):
    values = {
        "study_id": "dqe-study-01",
        "scanner_profile_id": "scanner-profile-dqe-test",
        "reference_exposure_level_reference": "nps-level-1",
        "relative_detector_plane_kerma_tolerance_percent": 2.0,
        "direction_alignment_tolerance_deg": 5.0,
        "minimum_frequency_bins": 8,
        "expanded_uncertainty_coverage_factor": 2.0,
        "uncertainty_independence_attested": True,
        "uncertainty_independence_reference": "uncertainty-independence-review-01",
    }
    values.update(overrides)
    return MammographyDQEConfig(**values)


def make_dqe_inputs():
    series = make_nps_series()
    horizontal = make_mtf(
        MTFAxis.COLUMN,
        "artifact://mtf-horizontal-edge",
        "b" * 64,
    )
    vertical = make_mtf(
        MTFAxis.ROW,
        "artifact://mtf-vertical-edge",
        "c" * 64,
    )
    return (
        series,
        horizontal,
        vertical,
        make_fluence(),
        make_detector_plane_kerma(),
        make_nnps_uncertainty(),
        make_config(),
    )


def run_dqe(*, overrides=None):
    values = make_dqe_inputs()
    config = make_config(**(overrides or {}))
    return analyze_mammography_dqe(
        values[0], values[1], values[2], values[3], values[4], values[5], config
    )


def test_valid_dqe_produces_fourteen_curves_for_seven_levels_and_two_axes():
    result = run_dqe()

    assert result.state is DQEAnalysisState.CALCULATED
    assert len(result.curves) == 14
    assert sum(curve.axis is DQEFrequencyAxis.HORIZONTAL for curve in result.curves) == 7
    assert sum(curve.axis is DQEFrequencyAxis.VERTICAL for curve in result.curves) == 7
    assert {curve.exposure_multiplier for curve in result.curves} == set(
        NPS_REQUIRED_EXPOSURE_MULTIPLIERS
    )
    assert result.qc_report.status is QCStatus.REVIEW_REQUIRED


def test_dqe_formula_uses_mtf_squared_over_q0_kad_nnps():
    result = run_dqe()
    curve = next(
        item for item in result.curves
        if item.exposure_multiplier == 1.0
        and item.axis is DQEFrequencyAxis.HORIZONTAL
    )
    index = 12
    expected = (
        curve.presampling_mtf[index] ** 2
        / (
            Q0
            * KAD_1X
            * curve.normalized_nps_mm2[index]
        )
    )
    assert curve.dqe[index] == pytest.approx(expected, rel=1e-12)


def test_relative_uncertainty_uses_rss_with_explicit_independence_attestation():
    result = run_dqe()
    curve = next(
        item for item in result.curves
        if item.exposure_multiplier == 1.0
        and item.axis is DQEFrequencyAxis.HORIZONTAL
    )
    expected = math.sqrt((2 * 0.02) ** 2 + 0.04**2 + 0.03**2 + 0.05**2)
    assert curve.relative_standard_uncertainty[10] == pytest.approx(expected)
    assert curve.expanded_uncertainty[10] == pytest.approx(
        2.0 * curve.standard_uncertainty[10]
    )


def test_serialization_preserves_provenance_and_uncertainty_without_pixels():
    result = run_dqe()
    payload = result.to_dict()

    assert payload["equipment_acceptance"] is False
    assert payload["clinical_interpretation"] is False
    assert payload["regulatory_conformity_claim"] is False
    assert payload["method_id"] == "ONCOPRECISION-MAMMOGRAPHY-DQE-NNPS-RESEARCH"
    assert "Marshall et al. (2011)" in payload["formula_reference"]
    assert "not the exact IEC" in payload["formula_reference"]
    assert len(payload["curves"]) == 14
    assert payload["input_fluence_calibration"]["spectrum_reference"].startswith("spectrum://")
    assert payload["input_fluence_calibration"]["first_hvl_mm_al"] == pytest.approx(0.55)
    assert payload["input_fluence_calibration"]["hvl_measurement_reference"] == "first-hvl-measurement-01"
    assert len(payload["dosimetry"]["level_kerma_references"]) == 7
    assert len(payload["dosimetry"]["level_exposure_references"]) == 7
    assert len(payload["dosimetry"]["level_acquisition_setting_references"]) == 7
    assert payload["input_fluence_calibration"]["first_hvl_mm_al"] == pytest.approx(0.55)
    assert payload["scope"]["mtf_exposure_setting_reference"] == "mtf-manual-setting-reference"
    assert "pixels" not in str(payload)


def test_no_mtf_extrapolation_is_performed():
    values = list(make_dqe_inputs())
    mtf_result = values[1].mtf_result
    keep = [
        index for index, frequency in enumerate(mtf_result.frequency_samples_cycles_per_mm)
        if frequency <= 0.80
    ]
    values[1] = replace(
        values[1],
        mtf_result=replace(
            mtf_result,
            frequency_samples_cycles_per_mm=tuple(
                mtf_result.frequency_samples_cycles_per_mm[index] for index in keep
            ),
            mtf_samples=tuple(mtf_result.mtf_samples[index] for index in keep),
        ),
        relative_standard_uncertainty=(0.02,) * len(keep),
    )
    result = analyze_mammography_dqe(*values)
    curve = next(
        item for item in result.curves
        if item.exposure_multiplier == 1.0
        and item.axis is DQEFrequencyAxis.HORIZONTAL
    )

    assert result.state is DQEAnalysisState.CALCULATED
    assert curve.frequency_cycles_per_mm[-1] <= 0.80
    assert curve.omitted_frequency_bin_count > 0


def test_zero_nnps_bins_are_omitted_not_divided_by_zero():
    values = list(make_dqe_inputs())
    series = values[0]
    levels = list(series.nps_levels)
    changed = list(levels[0].nps_result.nnps_horizontal)
    changed[6] = 0.0
    levels[0] = replace(
        levels[0],
        nps_result=replace(
            levels[0].nps_result,
            nnps_horizontal=tuple(changed),
        ),
    )
    values[0] = replace(series, nps_levels=tuple(levels))
    result = analyze_mammography_dqe(*values)
    curve = next(
        item for item in result.curves
        if item.exposure_multiplier == 0.125
        and item.axis is DQEFrequencyAxis.HORIZONTAL
    )

    assert result.state is DQEAnalysisState.CALCULATED
    assert curve.omitted_frequency_bin_count == 1
    assert len(curve.dqe) == len(FREQUENCIES) - 1


def test_dqe_above_unity_is_retained_and_flagged_not_clipped():
    values = list(make_dqe_inputs())
    values[3] = make_fluence(q0_photons_per_mm2_per_ugy=0.0001)
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.CALCULATED
    assert any(
        value > 1.0 for curve in result.curves for value in curve.dqe
    )
    check = next(item for item in result.qc_report.checks if item.name == "dqe_above_unity")
    assert check.status is QCStatus.WARNING


def test_non_calibrated_dosimeter_source_abstains():
    values = list(make_dqe_inputs())
    values[4] = make_detector_plane_kerma({
        3: {"kerma_source": KermaSource.CONSOLE_FEEDBACK}
    })
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "calibrated dosimeter" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_detector_plane_geometry_correction_is_mandatory():
    values = list(make_dqe_inputs())
    values[4] = make_detector_plane_kerma({
        0: {"detector_plane_correction_applied": False}
    })
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "corrected to the detector plane" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_detector_plane_kad_must_link_to_exact_nps_exposure_level():
    values = list(make_dqe_inputs())
    levels = list(values[4])
    levels[3] = replace(
        levels[3],
        exposure_level_reference="wrong-nps-exposure-level",
    )
    values[4] = tuple(levels)
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "different NPS exposure-level ID" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_detector_plane_kad_must_link_to_exact_nps_acquisition_setting():
    values = list(make_dqe_inputs())
    levels = list(values[4])
    levels[3] = replace(
        levels[3],
        acquisition_setting_reference="wrong-acquisition-setting",
    )
    values[4] = tuple(levels)
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "different NPS acquisition setting" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_orthogonal_mtf_images_must_share_acquisition_setting_reference():
    values = list(make_dqe_inputs())
    vertical = values[2]
    values[2] = replace(
        vertical,
        mtf_result=replace(
            vertical.mtf_result,
            exposure_setting_reference="different-mtf-setting",
        ),
    )
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "share one documented manual exposure-setting" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_mtf_curve_requires_zero_frequency_and_unity_dc_normalization():
    values = list(make_dqe_inputs())
    horizontal = values[1]
    mtf = list(horizontal.mtf_result.mtf_samples)
    mtf[0] = 0.8
    values[1] = replace(
        horizontal,
        mtf_result=replace(
            horizontal.mtf_result,
            mtf_samples=tuple(mtf),
        ),
    )
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "unity DC normalization" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_detector_plane_kerma_levels_must_follow_reference_multipliers():
    values = list(make_dqe_inputs())
    values[4] = make_detector_plane_kerma({
        5: {"kerma_at_detector_ugy": KAD_1X * 4.0 * 1.1}
    })
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "outside the study-declared exposure multiplier tolerance" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_orientation_mismatch_between_mtf_and_nps_abstains():
    values = list(make_dqe_inputs())
    vertical = values[2]
    values[2] = replace(
        vertical,
        axis=DQEFrequencyAxis.VERTICAL,
        mtf_result=replace(
            vertical.mtf_result,
            mtf_normal_axis_angle_deg=0.0,
        ),
    )
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "not aligned with its NPS frequency axis" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_external_spectrum_q0_beam_quality_must_match_nps():
    values = list(make_dqe_inputs())
    values[3] = make_fluence(kvp=30.0)
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "photon-spectrum/q0 calibration beam quality" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_horizontal_and_vertical_mtf_must_use_distinct_source_images():
    values = list(make_dqe_inputs())
    values[2] = replace(
        values[2],
        mtf_result=replace(
            values[2].mtf_result,
            image_artifact_sha256=values[1].mtf_result.image_artifact_sha256,
            image_artifact_reference=values[1].mtf_result.image_artifact_reference,
        ),
    )
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "two distinct source images" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_duplicate_or_missing_nps_multipliers_abstain():
    values = list(make_dqe_inputs())
    series = values[0]
    duplicate_levels = list(series.nps_levels)
    duplicate_levels[-1] = replace(
        duplicate_levels[-1],
        exposure_multiplier=4.0,
    )
    values[0] = replace(series, nps_levels=tuple(duplicate_levels))
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "prescribed NPS exposure multiplier" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_mtf_pair_requires_same_phantom_and_edge_tool_geometry():
    values = list(make_dqe_inputs())
    values[2] = replace(
        values[2],
        mtf_result=replace(
            values[2].mtf_result,
            mtf_tool_internal_id="different-edge-tool",
        ),
    )
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "same phantom, certified edge tool and physical geometry" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_nps_dosimetry_source_must_be_calibrated():
    values = list(make_dqe_inputs())
    series = values[0]
    levels = list(series.nps_levels)
    levels[2] = replace(
        levels[2],
        nps_result=replace(
            levels[2].nps_result,
            air_kerma_source=KermaSource.CONSOLE_FEEDBACK.value,
        ),
    )
    values[0] = replace(series, nps_levels=tuple(levels))
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "calibrated-dosimeter kerma source" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_offset_calibration_exception_blocks_dqe_without_matching_mtf_state():
    values = list(make_dqe_inputs())
    values[0] = replace(values[0], offset_calibration_exception_used=True)
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "offset-only calibration exception" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_missing_or_non_independent_uncertainty_attestation_abstains():
    result = run_dqe(overrides={"uncertainty_independence_attested": False})

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "independence attestation" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_missing_nnps_uncertainty_reference_abstains():
    values = list(make_dqe_inputs())
    uncertainties = list(values[5])
    uncertainties[2] = replace(uncertainties[2], uncertainty_reference="")
    values[5] = tuple(uncertainties)
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "NNPS uncertainty at" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_mtf_linearization_must_match_nps_linearization():
    values = list(make_dqe_inputs())
    values[1] = replace(
        values[1],
        mtf_result=replace(
            values[1].mtf_result,
            linearization_reference="different-linearization-method",
        ),
    )
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "signal linearization differs from NPS" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_mtf_flat_field_correction_scope_must_match_nps():
    values = list(make_dqe_inputs())
    values[1] = replace(
        values[1],
        mtf_result=replace(
            values[1].mtf_result,
            flat_field_correction_reference="different-ffc",
        ),
    )
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert any(
        "flat-field correction state differs from NPS" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("q0_photons_per_mm2_per_ugy", 0.0),
        ("spectrum_reference", ""),
        ("q0_calibration_reference", ""),
        ("beam_quality_reference", ""),
        ("first_hvl_mm_al", 0.0),
        ("hvl_measurement_reference", ""),
        ("relative_standard_uncertainty", float("nan")),
    ],
)
def test_invalid_input_fluence_calibration_abstains(field, value):
    values = list(make_dqe_inputs())
    values[3] = make_fluence(**{field: value})
    result = analyze_mammography_dqe(*values)

    assert result.state is DQEAnalysisState.NOT_EVALUABLE


def test_invalid_first_hvl_generates_one_clear_blocker():
    values = list(make_dqe_inputs())
    values[3] = make_fluence(first_hvl_mm_al=0.0)
    result = analyze_mammography_dqe(*values)

    blockers = result.qc_report.checks[0].details["blockers"]
    assert result.state is DQEAnalysisState.NOT_EVALUABLE
    assert blockers.count("The first HVL must be positive and finite.") == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("minimum_frequency_bins", 1),
        ("expanded_uncertainty_coverage_factor", 0.0),
        ("direction_alignment_tolerance_deg", 60.0),
        ("relative_detector_plane_kerma_tolerance_percent", -1.0),
    ],
)
def test_invalid_dqe_config_abstains(field, value):
    result = run_dqe(overrides={field: value})

    assert result.state is DQEAnalysisState.NOT_EVALUABLE
