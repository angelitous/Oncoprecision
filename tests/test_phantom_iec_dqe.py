import json
import math
from dataclasses import replace

import numpy as np
import pytest
from scipy.special import erf

from oncoprecision.contracts import ImageMetadata, QCStatus
from oncoprecision.phantom.dqe import DQEAirKermaAtDetector, DQEFrequencyAxis
from oncoprecision.phantom.iec_dqe import (
    IEC_DQE_FORMULA,
    IEC_DQE_METHOD_ID,
    IEC_DQE_UNCERTAINTY_MODEL_COVARIANCE,
    IEC_DQE_UNCERTAINTY_MODEL_INDEPENDENT,
    IECOutputNPSUncertainty,
    IECDQERelativeCovariance,
    IECDQESettings,
    IECDQEState,
    analyze_iec_mammography_dqe,
    analyze_iec_mammography_mtf,
    analyze_iec_nps_level,
)
from oncoprecision.phantom.iec_stp import (
    DM_PROCESSING,
    IECSignalTransferConfig,
    IECSignalTransferExposure,
    IECSTPState,
    apply_iec_inverse_conversion,
    calibrate_iec_signal_transfer,
)
from oncoprecision.phantom.mtf import (
    MTFAnalysisState,
    MTFAxis,
    MammographyMTFConfig,
    MammographyMTFExposure,
    analyze_iaea_mammography_mtf,
)
from oncoprecision.phantom.nps import (
    NPSAnalysisState,
    NPSTrendRemovalMethod,
    MammographyNPSConfig,
    MammographyNPSExposure,
)
from oncoprecision.phantom.nps_series import (
    NPSMultiLevelState,
    MammographyNPSLevelInput,
    MammographyNPSMultiLevelConfig,
    analyze_mammography_nps_multi_level,
)
from oncoprecision.phantom.response_noise import KermaKind, KermaSource


PIPELINE = "iec-for-processing-linearization-pipeline-v1"
CALIBRATION_STATE = "detector-calibration-state-iec-01"
FFC_REFERENCE = "flat-field-correction-record-v1"
SCANNER_PROFILE = "scanner-profile-iec-dqe-test"
MANUFACTURER = "Hologic"
MODEL = "Selenia Dimensions"
KVP = 28.0
REFERENCE_KERMA = 80.0
SNR_IN_SQUARED = 1200.0
PIXEL_SPACING = (1.5625, 1.5625)
ROWS = COLUMNS = 64


def make_metadata(*, exposure_mas=10.0):
    return ImageMetadata(
        modality="MG",
        sop_class_uid=DM_PROCESSING,
        image_type=("ORIGINAL", "PRIMARY"),
        rows=ROWS,
        columns=COLUMNS,
        number_of_frames=1,
        samples_per_pixel=1,
        photometric_interpretation="MONOCHROME2",
        imager_pixel_spacing_mm=PIXEL_SPACING,
        manufacturer=MANUFACTURER,
        manufacturer_model_name=MODEL,
        kvp=KVP,
        exposure_mas=exposure_mas,
        anode_target_material="W",
        filter_type="Rh",
        filter_materials=("Rh",),
        exposure_control_mode="MANUAL",
        detector_type="DIRECT",
        detector_configuration="FULL_FIELD",
        bits_allocated=16,
        bits_stored=14,
        high_bit=13,
        pixel_representation=0,
    )


def make_stp_calibration():
    row, column = np.indices((ROWS, COLUMNS), dtype=np.float64)
    spatial_residual = (
        0.025 * np.sin(row * 0.7 + column * 0.2)
        + 0.018 * np.cos(row * 0.11 - column * 0.43)
    )
    roi = spatial_residual[10:50, 10:50]
    spatial_residual -= float(np.mean(roi))
    exposures = []
    for index, kerma in enumerate((10.0, 20.0, 40.0, 80.0)):
        pixels = (100.0 + 5.0 * kerma + spatial_residual).astype(np.float32)
        exposures.append(IECSignalTransferExposure(
            pixels=pixels,
            metadata=make_metadata(exposure_mas=kerma / 2.0),
            air_kerma_at_detector_ugy=kerma,
            kerma_source=KermaSource.CALIBRATED_DOSIMETER,
            kerma_kind=KermaKind.INCIDENT_AIR_KERMA,
            kerma_reference=f"stp-kerma-reference-{index}",
            dosimeter_calibration_reference="dosimeter-certificate-iec-01",
            measurement_position_reference="detector-plane-position-iec-01",
            detector_plane_correction_reference="detector-plane-correction-iec-v1",
            detector_plane_correction_applied=True,
            exposure_setting_reference=f"stp-setting-{index}",
            image_artifact_reference=f"artifact://stp-calibration-{index}",
            image_artifact_sha256=f"{index + 1:064x}",
            image_pipeline_id=PIPELINE,
            flat_field_correction_reference=FFC_REFERENCE,
            flat_field_correction_applied=True,
            detector_calibration_state_reference=CALIBRATION_STATE,
            environment_reference=f"stp-environment-{index}",
        ))
    config = IECSignalTransferConfig(
        study_id="iec-stp-study-01",
        calibration_reference="iec-stp-calibration-v1",
        scanner_profile_id=SCANNER_PROFILE,
        detector_calibration_state_reference=CALIBRATION_STATE,
        flat_field_correction_reference=FFC_REFERENCE,
        flat_field_correction_applied=True,
        image_pipeline_id=PIPELINE,
        operator_reference="operator-pseudonym-01",
        analysis_roi_row_start_px=10,
        analysis_roi_column_start_px=10,
        analysis_roi_height_px=40,
        analysis_roi_width_px=40,
        analysis_roi_reviewed=True,
        snr_in_squared_per_mm2_per_ugy=SNR_IN_SQUARED,
        snr_in_squared_manufacturer=MANUFACTURER,
        snr_in_squared_manufacturer_model_name=MODEL,
        snr_in_squared_kvp=KVP,
        snr_in_squared_anode_target_material="W",
        snr_in_squared_filter_type="Rh",
        snr_in_squared_filter_materials=("Rh",),
        beam_quality_reference="beam-quality-W-Rh-28kVp-record",
        spectrum_reference="measured-spectrum-W-Rh-28kVp-record",
        snr_in_squared_calculation_reference="IEC-Annex-B-SNRin2-calculation-v1",
        snr_in_squared_uncertainty_reference="SNRin2-uncertainty-budget-01",
        snr_in_squared_relative_standard_uncertainty=0.04,
        first_hvl_mm_al=0.74,
        hvl_measurement_reference="first-HVL-measurement-01",
    )
    result = calibrate_iec_signal_transfer(exposures, config)
    assert result.state is IECSTPState.CALIBRATED
    assert result.response_r_squared >= 0.99
    return result


def make_raw_nps_exposures(multiplier, calibration):
    kerma = REFERENCE_KERMA * multiplier
    exposures = []
    for index in range(4):
        rng = np.random.default_rng(2000 + int(multiplier * 100) * 10 + index)
        pixels = (
            100.0 + 5.0 * kerma + rng.normal(0.0, 0.03, (ROWS, COLUMNS))
        ).astype(np.float32)
        exposures.append(MammographyNPSExposure(
            pixels=pixels,
            metadata=make_metadata(exposure_mas=10.0 * multiplier),
            air_kerma_ugy=kerma,
            kerma_source=KermaSource.CALIBRATED_DOSIMETER,
            kerma_kind=KermaKind.INCIDENT_AIR_KERMA,
            kerma_reference=f"nps-kerma-{multiplier:g}-{index}",
            exposure_setting_reference=f"iec-nps-acquisition-{multiplier:g}",
            image_artifact_reference=f"artifact://iec-nps-{multiplier:g}-{index}",
            image_artifact_sha256=f"{int(multiplier * 10000) + index + 1000:064x}",
            image_pipeline_id=calibration.image_pipeline_id,
            linearized_pixels=False,
            linearization_reference="",
            environment_reference=f"nps-environment-{multiplier:g}-{index}",
        ))
    return exposures


def make_nps_config(multiplier):
    return MammographyNPSConfig(
        scanner_profile_id=SCANNER_PROFILE,
        exposure_level_reference=f"iec-nps-level-{multiplier:g}",
        acquisition_setting_reference=f"iec-nps-acquisition-{multiplier:g}",
        detector_calibration_state_reference=CALIBRATION_STATE,
        flat_field_review_reference=f"flat-field-review-{multiplier:g}",
        flat_field_correction_reference=FFC_REFERENCE,
        flat_field_correction_applied=True,
        linearized_signal_unit="photons/mm2",
        operator_reference="operator-pseudonym-01",
        analysis_roi_row_start_px=16,
        analysis_roi_column_start_px=16,
        relative_kerma_tolerance_percent=0.5,
        window_size_px=16,
        overlap_px=8,
        minimum_source_pixel_count=10_000,
        trend_removal_method=NPSTrendRemovalMethod.QUADRATIC_2D,
    )


def make_seven_level_nps_series(calibration):
    levels = []
    for multiplier in (0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0):
        exposures = make_raw_nps_exposures(multiplier, calibration)
        result = analyze_iec_nps_level(
            exposures,
            make_nps_config(multiplier),
            calibration,
        )
        assert result.state is NPSAnalysisState.MEASURED
        assert result.linearized_signal_unit == "photons/mm2"
        assert result.nps_unit == "photons^2/mm^2"
        assert all(
            item.linearization_reference == calibration.calibration_reference
            for item in result.provenance
        )
        levels.append(MammographyNPSLevelInput(multiplier, result))

    series = analyze_mammography_nps_multi_level(
        levels,
        MammographyNPSMultiLevelConfig(
            study_id="iec-dqe-seven-level-nps-study",
            scanner_profile_id=SCANNER_PROFILE,
            reference_exposure_level_reference="iec-nps-level-1",
            reference_incident_air_kerma_ugy=REFERENCE_KERMA,
            relative_kerma_tolerance_percent=0.5,
        ),
    )
    assert series.state is NPSMultiLevelState.MEASURED
    return series


def make_raw_mtf_exposure(axis, calibration, artifact_index):
    row, column = np.indices((ROWS, COLUMNS), dtype=np.float64)
    spacing = PIXEL_SPACING[0]
    x = (column + 0.5) * spacing
    y = (row + 0.5) * spacing
    angle = math.radians(3.0)
    if axis is MTFAxis.COLUMN:
        edge_x = 50.0 + math.tan(angle) * (y - 50.0)
        distance = (x - edge_x) / math.sqrt(1.0 + math.tan(angle) ** 2)
        chest_wall_axis = 90.0
    else:
        edge_y = 50.0 + math.tan(angle) * (x - 50.0)
        distance = (y - edge_y) / math.sqrt(1.0 + math.tan(angle) ** 2)
        chest_wall_axis = 0.0
    sigma_mm = 2.0
    edge_signal = 0.5 * (
        1.0 + erf(distance / (math.sqrt(2.0) * sigma_mm))
    )
    raw_pixels = (100.0 + 5.0 * REFERENCE_KERMA + 20.0 * edge_signal)
    exposure = MammographyMTFExposure(
        pixels=raw_pixels.astype(np.float32),
        metadata=make_metadata(exposure_mas=10.0),
        image_artifact_reference=f"artifact://iec-mtf-edge-{artifact_index}",
        image_artifact_sha256=f"{artifact_index + 5000:064x}",
        image_pipeline_id=calibration.image_pipeline_id,
        linearized_pixels=False,
        linearization_reference="",
        exposure_setting_reference="iec-nps-acquisition-1",
    )
    config = MammographyMTFConfig(
        scanner_profile_id=SCANNER_PROFILE,
        phantom_internal_id="iec-phantom-01",
        mtf_tool_internal_id="iec-mtf-edge-tool-01",
        mtf_tool_material="tungsten",
        attenuator_thickness_mm=0.1,
        pmma_equivalent_thickness_mm=45.0,
        tool_height_above_support_mm=45.0,
        iaea_45mm_geometry_confirmed=True,
        manual_average_breast_technique_confirmed=True,
        chest_wall_axis_angle_deg=chest_wall_axis,
        edge_axis=axis,
        roi_row_start_px=0,
        roi_column_start_px=0,
        roi_height_px=ROWS,
        roi_width_px=COLUMNS,
        edge_location_reviewed=True,
        edge_orientation_reviewed=True,
        esf_half_width_mm=8.0,
        oversampling_factor=4,
        minimum_pixels_per_bin=4,
        minimum_profile_fraction=0.7,
        detector_calibration_state_reference=CALIBRATION_STATE,
        flat_field_correction_reference=FFC_REFERENCE,
        flat_field_correction_applied=True,
    )
    return exposure, config


def make_linearized_mtf_input(axis, calibration, artifact_index):
    exposure, config = make_raw_mtf_exposure(axis, calibration, artifact_index)
    converted = apply_iec_inverse_conversion(
        exposure.pixels,
        exposure.metadata,
        image_artifact_reference=exposure.image_artifact_reference,
        image_artifact_sha256=exposure.image_artifact_sha256,
        image_pipeline_id=exposure.image_pipeline_id,
        detector_calibration_state_reference=CALIBRATION_STATE,
        flat_field_correction_reference=FFC_REFERENCE,
        flat_field_correction_applied=True,
        exposure_setting_reference=exposure.exposure_setting_reference,
        calibration=calibration,
    )
    preview_result = analyze_iaea_mammography_mtf(
        replace(
            exposure,
            pixels=converted.pixels,
            linearized_pixels=True,
            linearization_reference=calibration.calibration_reference,
        ),
        config,
    )
    assert preview_result.state is MTFAnalysisState.MEASURED
    result = analyze_iec_mammography_mtf(
        exposure,
        config,
        calibration,
        axis=(
            DQEFrequencyAxis.HORIZONTAL
            if axis is MTFAxis.COLUMN else DQEFrequencyAxis.VERTICAL
        ),
        detector_calibration_state_reference=CALIBRATION_STATE,
        flat_field_correction_reference=FFC_REFERENCE,
        flat_field_correction_applied=True,
        relative_standard_uncertainty=(
            0.02,
        ) * len(preview_result.frequency_samples_cycles_per_mm),
        uncertainty_reference=f"mtf-uncertainty-budget-{artifact_index}",
    )
    assert result.mtf_result.state is MTFAnalysisState.MEASURED
    assert result.mtf_result.linearization_reference == calibration.calibration_reference
    return result


def make_dqe_inputs(calibration=None):
    calibration = calibration or make_stp_calibration()
    series = make_seven_level_nps_series(calibration)
    horizontal = make_linearized_mtf_input(MTFAxis.COLUMN, calibration, 1)
    vertical = make_linearized_mtf_input(MTFAxis.ROW, calibration, 2)
    kad_records = []
    output_uncertainty = []
    for level in series.nps_levels:
        multiplier = level.exposure_multiplier
        result = level.nps_result
        kerma = REFERENCE_KERMA * multiplier
        kad_records.append(DQEAirKermaAtDetector(
            exposure_multiplier=multiplier,
            exposure_level_reference=result.exposure_level_reference,
            acquisition_setting_reference=result.acquisition_setting_reference,
            kerma_at_detector_ugy=kerma,
            kerma_source=KermaSource.CALIBRATED_DOSIMETER,
            kerma_reference=f"iec-kad-measurement-{multiplier:g}",
            dosimeter_calibration_reference="dosimeter-certificate-iec-01",
            measurement_position_reference="detector-plane-position-iec-01",
            detector_plane_correction_reference="detector-plane-correction-iec-v1",
            detector_plane_correction_applied=True,
            relative_standard_uncertainty=0.02,
            uncertainty_reference=f"kad-uncertainty-{multiplier:g}",
        ))
        output_uncertainty.append(IECOutputNPSUncertainty(
            exposure_multiplier=multiplier,
            horizontal_relative_standard_uncertainty=(
                0.05,
            ) * len(result.nps_horizontal),
            vertical_relative_standard_uncertainty=(
                0.05,
            ) * len(result.nps_vertical),
            uncertainty_reference=f"wout-uncertainty-{multiplier:g}",
        ))
    settings = IECDQESettings(
        study_id="iec-w-in-w-out-dqe-study-01",
        scanner_profile_id=SCANNER_PROFILE,
        reference_exposure_level_reference="iec-nps-level-1",
        reference_detector_plane_kerma_ugy=REFERENCE_KERMA,
        relative_detector_plane_kerma_tolerance_percent=0.5,
        direction_alignment_tolerance_deg=5.0,
        minimum_frequency_bins=2,
        expanded_uncertainty_coverage_factor=2.0,
        uncertainty_independence_attested=True,
        uncertainty_independence_reference="uncertainty-independence-attestation-01",
    )
    return calibration, series, horizontal, vertical, kad_records, output_uncertainty, settings


def test_iec_nps_pipeline_applies_inverse_stp_and_reports_output_nps():
    calibration = make_stp_calibration()
    source_exposures = make_raw_nps_exposures(1.0, calibration)
    result = analyze_iec_nps_level(
        source_exposures,
        make_nps_config(1.0),
        calibration,
    )

    assert result.state is NPSAnalysisState.MEASURED
    assert result.linearized_signal_unit == "photons/mm2"
    assert result.nps_unit == "photons^2/mm^2"
    assert result.nnps_unit == "mm^2"
    assert result.linearized_signal_mean == pytest.approx(
        REFERENCE_KERMA * SNR_IN_SQUARED,
        rel=0.01,
    )
    assert all(
        item.linearization_reference == calibration.calibration_reference
        for item in result.provenance
    )


def test_iec_nps_pipeline_rejects_already_linearized_source_images():
    calibration = make_stp_calibration()
    exposures = make_raw_nps_exposures(1.0, calibration)
    exposures[0] = replace(exposures[0], linearized_pixels=True)

    with pytest.raises(ValueError, match="already marked linearized"):
        analyze_iec_nps_level(exposures, make_nps_config(1.0), calibration)


def test_iec_nps_pipeline_rejects_wrong_signal_unit():
    calibration = make_stp_calibration()

    with pytest.raises(ValueError, match="photon-fluence-equivalent"):
        analyze_iec_nps_level(
            make_raw_nps_exposures(1.0, calibration),
            make_nps_config(1.0).__class__(
                **{
                    **make_nps_config(1.0).__dict__,
                    "linearized_signal_unit": "uGy",
                }
            ),
            calibration,
        )


def test_iec_mtf_pipeline_applies_same_inverse_stp_in_both_directions():
    calibration = make_stp_calibration()
    horizontal = make_linearized_mtf_input(MTFAxis.COLUMN, calibration, 11)
    vertical = make_linearized_mtf_input(MTFAxis.ROW, calibration, 12)

    assert horizontal.mtf_result.state is MTFAnalysisState.MEASURED
    assert vertical.mtf_result.state is MTFAnalysisState.MEASURED
    assert horizontal.stp_calibration_reference == calibration.calibration_reference
    assert vertical.stp_calibration_reference == calibration.calibration_reference
    assert horizontal.mtf_result.linearization_reference == calibration.calibration_reference
    assert vertical.mtf_result.linearization_reference == calibration.calibration_reference
    assert horizontal.axis is DQEFrequencyAxis.HORIZONTAL
    assert vertical.axis is DQEFrequencyAxis.VERTICAL
    assert horizontal.mtf_result.mtf_normal_axis_angle_deg == pytest.approx(177.0, abs=5.0)
    assert vertical.mtf_result.mtf_normal_axis_angle_deg == pytest.approx(90.0, abs=5.0)


def test_iec_w_in_w_out_dqe_calculates_fourteen_curves_from_nps_out():
    (
        calibration,
        series,
        horizontal,
        vertical,
        kad_records,
        output_uncertainty,
        settings,
    ) = make_dqe_inputs()
    result = analyze_iec_mammography_dqe(
        series,
        horizontal,
        vertical,
        calibration,
        kad_records,
        output_uncertainty,
        settings,
    )

    assert result.state is IECDQEState.CALCULATED
    assert result.method_id == IEC_DQE_METHOD_ID
    assert result.formula == IEC_DQE_FORMULA
    assert len(result.curves) == 14
    assert result.qc_report.status is QCStatus.REVIEW_REQUIRED
    assert result.to_dict()["full_iec_62220_1_2_validation"] is False
    assert result.to_dict()["regulatory_conformity_claim"] is False
    assert result.to_dict()["nps"]["output_noise_power"] == "NPS_OUT_NOT_NNPS"

    for curve in result.curves:
        expected = (
            np.square(np.asarray(curve.presampling_mtf))
            * curve.input_noise_power
            / np.asarray(curve.output_noise_power_spectrum)
        )
        assert curve.dqe == pytest.approx(expected)
        assert curve.output_noise_power_unit == "photons^2/mm^2"
        assert curve.valid_frequency_bin_count >= 2
        assert len(curve.relative_standard_uncertainty) == len(curve.dqe)


def test_iec_w_in_w_out_formula_uses_nps_not_nnps():
    (
        calibration,
        series,
        horizontal,
        vertical,
        kad_records,
        output_uncertainty,
        settings,
    ) = make_dqe_inputs()
    result = analyze_iec_mammography_dqe(
        series,
        horizontal,
        vertical,
        calibration,
        kad_records,
        output_uncertainty,
        settings,
    )
    first = result.curves[0]
    expected_w_in = (
        calibration.snr_in_squared_per_mm2_per_ugy
        * kad_records[0].kerma_at_detector_ugy
    )
    assert first.input_noise_power == pytest.approx(expected_w_in)
    assert first.dqe[0] == pytest.approx(
        first.presampling_mtf[0] ** 2
        * expected_w_in
        / first.output_noise_power_spectrum[0]
    )


def test_iec_dqe_serializes_all_curves_as_strict_json():
    inputs = make_dqe_inputs()
    result = analyze_iec_mammography_dqe(
        inputs[1], inputs[2], inputs[3], inputs[0],
        inputs[4], inputs[5], inputs[6],
    )
    payload = json.loads(json.dumps(result.to_dict(), allow_nan=False))

    assert payload["method_id"] == IEC_DQE_METHOD_ID
    assert payload["formula"] == IEC_DQE_FORMULA
    assert len(payload["curves"]) == 14
    assert payload["nps"]["output_noise_power"] == "NPS_OUT_NOT_NNPS"
    assert payload["output_domain"] == "ONE_DIMENSIONAL_HORIZONTAL_AND_VERTICAL_AXIAL_CUTS"
    assert payload["full_2d_dqe_map"] is False
    assert payload["input_noise_power"]["snr_in_squared_per_mm2_per_ugy"] == pytest.approx(
        SNR_IN_SQUARED
    )


def test_iec_dqe_requires_exact_nps_exposure_and_acquisition_references():
    inputs = list(make_dqe_inputs())
    series = inputs[1]
    levels = list(series.nps_levels)
    levels[0] = replace(
        levels[0],
        nps_result=replace(
            levels[0].nps_result,
            acquisition_setting_reference="wrong-acquisition-reference",
        ),
    )
    forged_series = replace(series, nps_levels=tuple(levels))
    result = analyze_iec_mammography_dqe(
        forged_series, inputs[2], inputs[3], inputs[0],
        inputs[4], inputs[5], inputs[6],
    )

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "exact NPS exposure/acquisition IDs" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_rejects_console_feedback_for_detector_plane_kad():
    inputs = list(make_dqe_inputs())
    kad = list(inputs[4])
    kad[0] = replace(kad[0], kerma_source=KermaSource.CONSOLE_FEEDBACK)
    result = analyze_iec_mammography_dqe(
        inputs[1], inputs[2], inputs[3], inputs[0],
        kad, inputs[5], inputs[6],
    )

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "calibrated dosimeter" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_rejects_kad_outside_reference_tolerance():
    inputs = list(make_dqe_inputs())
    kad = list(inputs[4])
    kad[3] = replace(
        kad[3],
        kerma_at_detector_ugy=kad[3].kerma_at_detector_ugy * 1.2,
    )
    result = analyze_iec_mammography_dqe(
        inputs[1], inputs[2], inputs[3], inputs[0],
        kad, inputs[5], inputs[6],
    )

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "outside the declared reference-kerma tolerance" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_rejects_nps_measured_with_non_dosimeter_kerma():
    inputs = list(make_dqe_inputs())
    series = inputs[1]
    levels = list(series.nps_levels)
    levels[0] = replace(
        levels[0],
        nps_result=replace(
            levels[0].nps_result,
            air_kerma_source=KermaSource.CONSOLE_FEEDBACK.value,
        ),
    )
    result = analyze_iec_mammography_dqe(
        replace(series, nps_levels=tuple(levels)),
        inputs[2], inputs[3], inputs[0],
        inputs[4], inputs[5], inputs[6],
    )

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "calibrated dosimeter" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_rejects_wrong_linearization_provenance_on_nps():
    inputs = list(make_dqe_inputs())
    series = inputs[1]
    levels = list(series.nps_levels)
    provenance = list(levels[0].nps_result.provenance)
    provenance[0] = replace(
        provenance[0],
        linearization_reference="other-stp-calibration",
    )
    levels[0] = replace(
        levels[0],
        nps_result=replace(
            levels[0].nps_result,
            provenance=tuple(provenance),
        ),
    )
    result = analyze_iec_mammography_dqe(
        replace(series, nps_levels=tuple(levels)),
        inputs[2], inputs[3], inputs[0],
        inputs[4], inputs[5], inputs[6],
    )

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "selected STP calibration" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_rejects_mtf_direction_mismatch():
    inputs = list(make_dqe_inputs())
    horizontal = replace(inputs[2], axis=DQEFrequencyAxis.VERTICAL)
    result = analyze_iec_mammography_dqe(
        inputs[1], horizontal, inputs[3], inputs[0],
        inputs[4], inputs[5], inputs[6],
    )

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "requires an MTF tagged HORIZONTAL" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_rejects_mtf_acquisition_not_at_reference_level():
    inputs = list(make_dqe_inputs())
    horizontal = replace(
        inputs[2],
        mtf_result=replace(
            inputs[2].mtf_result,
            exposure_setting_reference="other-reference-setting",
        ),
    )
    vertical = replace(
        inputs[3],
        mtf_result=replace(
            inputs[3].mtf_result,
            exposure_setting_reference="other-reference-setting",
        ),
    )
    result = analyze_iec_mammography_dqe(
        inputs[1], horizontal, vertical, inputs[0],
        inputs[4], inputs[5], inputs[6],
    )

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "declared 1x NPS reference acquisition setting" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_rejects_offset_recalibration_exception():
    inputs = list(make_dqe_inputs())
    series = replace(inputs[1], offset_calibration_exception_used=True)
    result = analyze_iec_mammography_dqe(
        series, inputs[2], inputs[3], inputs[0],
        inputs[4], inputs[5], inputs[6],
    )

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "offset-only detector recalibration" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_rejects_mtf_from_different_stp_reference():
    inputs = list(make_dqe_inputs())
    horizontal = replace(
        inputs[2],
        stp_calibration_reference="different-calibration",
    )
    result = analyze_iec_mammography_dqe(
        inputs[1], horizontal, inputs[3], inputs[0],
        inputs[4], inputs[5], inputs[6],
    )

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "not linearized by the selected STP" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_omits_zero_output_nps_bins_without_division_by_zero():
    inputs = list(make_dqe_inputs())
    series = inputs[1]
    levels = list(series.nps_levels)
    first = levels[0].nps_result
    values = list(first.nps_horizontal)
    values[0] = 0.0
    levels[0] = replace(
        levels[0],
        nps_result=replace(first, nps_horizontal=tuple(values)),
    )
    result = analyze_iec_mammography_dqe(
        replace(series, nps_levels=tuple(levels)),
        inputs[2], inputs[3], inputs[0],
        inputs[4], inputs[5], inputs[6],
    )

    assert result.state is IECDQEState.CALCULATED
    first_horizontal = next(
        item for item in result.curves
        if item.exposure_multiplier == 0.125
        and item.axis is DQEFrequencyAxis.HORIZONTAL
    )
    assert first_horizontal.input_frequency_bin_count == 8
    assert first_horizontal.valid_frequency_bin_count == 7
    assert first_horizontal.omitted_frequency_bin_count == 1


def test_iec_dqe_rejects_misaligned_output_nps_uncertainty():
    inputs = list(make_dqe_inputs())
    uncertainties = list(inputs[5])
    uncertainties[2] = replace(
        uncertainties[2],
        horizontal_relative_standard_uncertainty=(0.05,),
    )
    result = analyze_iec_mammography_dqe(
        inputs[1], inputs[2], inputs[3], inputs[0],
        inputs[4], uncertainties, inputs[6],
    )

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "must align with the measured NPS profiles" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_needs_explicit_uncertainty_independence_attestation():
    inputs = list(make_dqe_inputs())
    settings = replace(
        inputs[6],
        uncertainty_independence_attested=False,
    )
    result = analyze_iec_mammography_dqe(
        inputs[1], inputs[2], inputs[3], inputs[0],
        inputs[4], inputs[5], settings,
    )

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "independence attestation" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_does_not_extrapolate_mtf_beyond_measured_frequency_range():
    inputs = list(make_dqe_inputs())
    horizontal_result = inputs[2].mtf_result
    cut_frequency = horizontal_result.frequency_samples_cycles_per_mm[20]
    truncated = replace(
        horizontal_result,
        frequency_samples_cycles_per_mm=horizontal_result.frequency_samples_cycles_per_mm[:20],
        mtf_samples=horizontal_result.mtf_samples[:20],
        nyquist_frequency_cycles_per_mm=cut_frequency,
    )
    uncertainty = inputs[2].relative_standard_uncertainty[:20]
    horizontal = replace(
        inputs[2],
        mtf_result=truncated,
        relative_standard_uncertainty=uncertainty,
    )
    result = analyze_iec_mammography_dqe(
        inputs[1], horizontal, inputs[3], inputs[0],
        inputs[4], inputs[5], inputs[6],
    )

    assert result.state is IECDQEState.CALCULATED
    curve = next(
        item for item in result.curves
        if item.exposure_multiplier == 8.0
        and item.axis is DQEFrequencyAxis.HORIZONTAL
    )
    assert curve.omitted_frequency_bin_count > 0
    assert max(curve.frequency_cycles_per_mm) <= cut_frequency


def test_iec_dqe_keeps_values_above_unity_without_clipping():
    inputs = list(make_dqe_inputs())
    levels = list(inputs[1].nps_levels)
    for index, level in enumerate(levels):
        nps = level.nps_result
        tiny_nps = tuple(1e-20 for _ in nps.nps_horizontal)
        tiny_vertical = tuple(1e-20 for _ in nps.nps_vertical)
        levels[index] = replace(
            level,
            nps_result=replace(
                nps,
                nps_horizontal=tiny_nps,
                nps_vertical=tiny_vertical,
            ),
        )
    series = replace(inputs[1], nps_levels=tuple(levels))
    result = analyze_iec_mammography_dqe(
        series, inputs[2], inputs[3], inputs[0],
        inputs[4], inputs[5], inputs[6],
    )

    assert result.state is IECDQEState.CALCULATED
    assert max(value for curve in result.curves for value in curve.dqe) > 1.0
    assert any(
        check.name == "dqe_above_unity" and check.status is QCStatus.WARNING
        for check in result.qc_report.checks
    )


def test_iec_dqe_rejects_missing_or_untraceable_first_hvl_record():
    inputs = list(make_dqe_inputs())
    calibration = replace(
        inputs[0],
        hvl_measurement_reference="",
    )
    result = analyze_iec_mammography_dqe(
        inputs[1], inputs[2], inputs[3], calibration,
        inputs[4], inputs[5], inputs[6],
    )

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "first-HVL" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("study_id", ""),
        ("scanner_profile_id", ""),
        ("reference_exposure_level_reference", ""),
        ("reference_detector_plane_kerma_ugy", 0.0),
        ("relative_detector_plane_kerma_tolerance_percent", float("nan")),
        ("direction_alignment_tolerance_deg", 45.0),
        ("minimum_frequency_bins", 1),
        ("expanded_uncertainty_coverage_factor", 0.0),
        ("uncertainty_independence_reference", ""),
    ],
)
def test_invalid_iec_dqe_settings_abstain(field, value):
    inputs = list(make_dqe_inputs())
    settings = replace(inputs[6], **{field: value})
    result = analyze_iec_mammography_dqe(
        inputs[1], inputs[2], inputs[3], inputs[0],
        inputs[4], inputs[5], settings,
    )

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN


def make_dqe_covariance_records(series, correlation_matrix=None):
    base = (
        np.eye(4, dtype=np.float64)
        if correlation_matrix is None
        else np.asarray(correlation_matrix, dtype=np.float64)
    )
    records = []
    for level in series.nps_levels:
        result = level.nps_result
        for axis, frequency in (
            (DQEFrequencyAxis.HORIZONTAL, result.frequency_horizontal_cycles_per_mm),
            (DQEFrequencyAxis.VERTICAL, result.frequency_vertical_cycles_per_mm),
        ):
            matrix_stack = tuple(
                tuple(
                    tuple(float(value) for value in row)
                    for row in base
                )
                for _ in frequency
            )
            records.append(IECDQERelativeCovariance(
                exposure_multiplier=level.exposure_multiplier,
                axis=axis,
                frequency_cycles_per_mm=tuple(frequency),
                correlation_matrices=matrix_stack,
                uncertainty_reference=(
                    f"correlation-budget-{level.exposure_multiplier:g}-{axis.value.lower()}"
                ),
            ))
    return records


def analyze_with_covariance(inputs, covariance_records):
    settings = replace(
        inputs[6],
        uncertainty_independence_attested=False,
        uncertainty_independence_reference="",
    )
    return analyze_iec_mammography_dqe(
        inputs[1],
        inputs[2],
        inputs[3],
        inputs[0],
        inputs[4],
        inputs[5],
        settings,
        uncertainty_covariance=covariance_records,
    )


def test_iec_dqe_correlated_gum_matches_analytic_covariance_propagation():
    inputs = make_dqe_inputs()
    matrix = np.eye(4, dtype=np.float64)
    matrix[0, 1] = matrix[1, 0] = 0.5
    matrix[2, 3] = matrix[3, 2] = -0.25
    covariances = make_dqe_covariance_records(inputs[1], matrix)

    result = analyze_with_covariance(inputs, covariances)

    assert result.state is IECDQEState.CALCULATED
    assert result.uncertainty_model == IEC_DQE_UNCERTAINTY_MODEL_COVARIANCE
    assert result.uncertainty_independence_reference == ""
    assert len(result.uncertainty_covariance_references) == 14
    assert all("correlation-budget" in item for item in result.uncertainty_covariance_references)

    curve = result.curves[0]
    components = np.column_stack((
        2.0 * np.asarray(curve.mtf_relative_standard_uncertainty),
        np.asarray(curve.snr_in_squared_relative_standard_uncertainty),
        np.asarray(curve.kad_relative_standard_uncertainty),
        -np.asarray(curve.nps_out_relative_standard_uncertainty),
    ))
    expected_variance = np.einsum("bi,ij,bj->b", components, matrix, components)
    diagonal_variance = np.square(components).sum(axis=1)

    assert curve.relative_standard_uncertainty == pytest.approx(np.sqrt(expected_variance))
    assert curve.covariance_contribution_relative_variance == pytest.approx(
        expected_variance - diagonal_variance
    )
    assert curve.uncertainty_covariance_reference == "correlation-budget-0.125-horizontal"
    assert curve.relative_uncertainty_correlation_matrices[0] == pytest.approx(matrix)


def test_iec_dqe_identity_correlation_reproduces_attested_rss_result():
    inputs = make_dqe_inputs()
    independent = analyze_iec_mammography_dqe(
        inputs[1], inputs[2], inputs[3], inputs[0],
        inputs[4], inputs[5], inputs[6],
    )
    covariance = analyze_with_covariance(
        inputs,
        make_dqe_covariance_records(inputs[1], np.eye(4)),
    )

    assert independent.state is IECDQEState.CALCULATED
    assert covariance.state is IECDQEState.CALCULATED
    assert independent.uncertainty_model == IEC_DQE_UNCERTAINTY_MODEL_INDEPENDENT
    assert independent.uncertainty_covariance_references == ()
    assert all(not curve.uncertainty_covariance_reference for curve in independent.curves)
    assert covariance.uncertainty_covariance_references
    for first, second in zip(independent.curves, covariance.curves, strict=True):
        assert second.dqe == pytest.approx(first.dqe)
        assert second.relative_standard_uncertainty == pytest.approx(
            first.relative_standard_uncertainty
        )
        assert all(
            math.isclose(value, 0.0, rel_tol=0.0, abs_tol=1e-12)
            for value in second.covariance_contribution_relative_variance
        )


def test_iec_dqe_positive_correlation_increases_and_negative_correlation_reduces_uncertainty():
    inputs = make_dqe_inputs()
    positive = np.eye(4, dtype=np.float64)
    negative = np.eye(4, dtype=np.float64)
    positive[0, 1] = positive[1, 0] = 0.6
    negative[0, 1] = negative[1, 0] = -0.6

    positive_result = analyze_with_covariance(
        inputs, make_dqe_covariance_records(inputs[1], positive)
    )
    negative_result = analyze_with_covariance(
        inputs, make_dqe_covariance_records(inputs[1], negative)
    )

    assert positive_result.state is IECDQEState.CALCULATED
    assert negative_result.state is IECDQEState.CALCULATED
    assert positive_result.curves[0].relative_standard_uncertainty[0] > (
        negative_result.curves[0].relative_standard_uncertainty[0]
    )
    assert positive_result.curves[0].covariance_contribution_relative_variance[0] > 0
    assert negative_result.curves[0].covariance_contribution_relative_variance[0] < 0


def test_iec_dqe_covariance_matrices_are_preserved_in_strict_json():
    inputs = make_dqe_inputs()
    matrix = np.eye(4, dtype=np.float64)
    matrix[0, 3] = matrix[3, 0] = 0.3
    covariances = make_dqe_covariance_records(inputs[1], matrix)
    result = analyze_with_covariance(inputs, covariances)
    payload = json.loads(json.dumps(result.to_dict(), allow_nan=False))

    assert payload["uncertainty_model"]["model"] == IEC_DQE_UNCERTAINTY_MODEL_COVARIANCE
    assert payload["uncertainty_model"]["component_order"] == [
        "MTF", "SNR_IN_SQUARED", "K_AD", "NPS_OUT"
    ]
    assert payload["curves"][0]["relative_uncertainty_correlation_matrices"][0][0][3] == pytest.approx(0.3)
    assert payload["curves"][0]["uncertainty_covariance_reference"]


def test_iec_dqe_covariance_mode_rejects_duplicate_or_missing_level_axis_records():
    inputs = make_dqe_inputs()
    records = make_dqe_covariance_records(inputs[1])
    missing = analyze_with_covariance(inputs, records[:-1])
    duplicate = analyze_with_covariance(inputs, records[:-1] + [records[0]])

    assert missing.state is IECDQEState.NOT_EVALUABLE
    assert duplicate.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "Exactly one per-frequency correlation record" in item
        for item in missing.qc_report.checks[0].details["blockers"]
    )
    assert any(
        "duplicated" in item
        for item in duplicate.qc_report.checks[0].details["blockers"]
    )


@pytest.mark.parametrize(
    "mutation,expected_message",
    [
        ("non_symmetric", "must be symmetric"),
        ("wrong_diagonal", "unit diagonal"),
        ("out_of_bounds", "lie in [-1, 1]"),
        ("not_psd", "not positive semidefinite"),
    ],
)
def test_iec_dqe_covariance_matrix_must_be_valid_correlation_matrix(
    mutation,
    expected_message,
):
    inputs = make_dqe_inputs()
    records = make_dqe_covariance_records(inputs[1])
    matrix = np.eye(4, dtype=np.float64)
    if mutation == "non_symmetric":
        matrix[0, 1] = 0.5
    elif mutation == "wrong_diagonal":
        matrix[0, 0] = 0.9
    elif mutation == "out_of_bounds":
        matrix[0, 1] = matrix[1, 0] = 1.2
    else:
        matrix[:3, :3] = np.asarray([
            [1.0, 0.9, 0.9],
            [0.9, 1.0, -0.9],
            [0.9, -0.9, 1.0],
        ])
    first = records[0]
    mutated_stack = (
        tuple(tuple(float(value) for value in row) for row in matrix),
        *first.correlation_matrices[1:],
    )
    records[0] = replace(first, correlation_matrices=mutated_stack)

    result = analyze_with_covariance(inputs, records)

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        expected_message in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_covariance_requires_exact_frequency_grid_alignment():
    inputs = make_dqe_inputs()
    records = make_dqe_covariance_records(inputs[1])
    first = records[0]
    altered = (first.frequency_cycles_per_mm[0] + 0.001, *first.frequency_cycles_per_mm[1:])
    records[0] = replace(first, frequency_cycles_per_mm=altered)

    result = analyze_with_covariance(inputs, records)

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "exactly match its NPS profile grid" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_covariance_rejects_complex_coefficients():
    inputs = make_dqe_inputs()
    records = make_dqe_covariance_records(inputs[1])
    first = records[0]
    matrix = np.asarray(first.correlation_matrices, dtype=np.complex128)
    matrix[0, 0, 1] = 0.2 + 0.1j
    records[0] = replace(
        first,
        correlation_matrices=tuple(
            tuple(tuple(value for value in row) for row in item)
            for item in matrix
        ),
    )

    result = analyze_with_covariance(inputs, records)

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "real-valued" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_covariance_records_require_source_references():
    inputs = make_dqe_inputs()
    records = make_dqe_covariance_records(inputs[1])
    records[0] = replace(records[0], uncertainty_reference="")

    result = analyze_with_covariance(inputs, records)

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "source reference" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_covariance_uses_negative_sensitivity_for_nps_denominator():
    inputs = make_dqe_inputs()
    positive_raw_correlation = np.eye(4, dtype=np.float64)
    negative_raw_correlation = np.eye(4, dtype=np.float64)
    # Positive correlation between MTF and NPS estimates reduces relative
    # DQE variance because NPS_out enters the denominator (sensitivity -1).
    positive_raw_correlation[0, 3] = positive_raw_correlation[3, 0] = 0.5
    negative_raw_correlation[0, 3] = negative_raw_correlation[3, 0] = -0.5

    positive_result = analyze_with_covariance(
        inputs,
        make_dqe_covariance_records(inputs[1], positive_raw_correlation),
    )
    negative_result = analyze_with_covariance(
        inputs,
        make_dqe_covariance_records(inputs[1], negative_raw_correlation),
    )

    assert positive_result.state is IECDQEState.CALCULATED
    assert negative_result.state is IECDQEState.CALCULATED
    positive_curve = positive_result.curves[0]
    negative_curve = negative_result.curves[0]
    assert positive_curve.relative_standard_uncertainty[0] < (
        negative_curve.relative_standard_uncertainty[0]
    )
    assert positive_curve.covariance_contribution_relative_variance[0] < 0.0
    assert negative_curve.covariance_contribution_relative_variance[0] > 0.0


def test_iec_dqe_covariance_and_independence_attestation_cannot_be_mixed():
    inputs = make_dqe_inputs()
    records = make_dqe_covariance_records(inputs[1])
    result = analyze_iec_mammography_dqe(
        inputs[1], inputs[2], inputs[3], inputs[0],
        inputs[4], inputs[5], inputs[6],
        uncertainty_covariance=records,
    )

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "not both" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_iec_dqe_covariance_matrices_must_have_one_matrix_per_frequency_bin():
    inputs = make_dqe_inputs()
    records = make_dqe_covariance_records(inputs[1])
    first = records[0]
    records[0] = replace(
        first,
        correlation_matrices=first.correlation_matrices[:-1],
    )

    result = analyze_with_covariance(inputs, records)

    assert result.state is IECDQEState.NOT_EVALUABLE
    assert any(
        "one 4x4 correlation matrix for every NPS frequency bin" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )
