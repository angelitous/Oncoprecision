import json
from dataclasses import replace

import numpy as np
import pytest

from oncoprecision.contracts import ImageMetadata, QCStatus
from oncoprecision.phantom.nps import (
    DM_PROCESSING,
    NPSAnalysisState,
    NPSTrendRemovalMethod,
    MammographyNPSConfig,
    MammographyNPSExposure,
    analyze_mammography_nps,
)
from oncoprecision.phantom.nps_series import (
    NPS_REQUIRED_EXPOSURE_MULTIPLIERS,
    NPSMultiLevelState,
    MammographyNPSLevelInput,
    MammographyNPSMultiLevelConfig,
    analyze_mammography_nps_multi_level,
)
from oncoprecision.phantom.response_noise import KermaKind, KermaSource


REFERENCE_KERMA_UGY = 80.0


def make_config(multiplier, calibration_state="calibration-state-01", **overrides):
    values = {
        "scanner_profile_id": "scanner-class-series-test",
        "exposure_level_reference": f"level-{multiplier:g}",
        "acquisition_setting_reference": f"acquisition-{multiplier:g}",
        "detector_calibration_state_reference": calibration_state,
        "flat_field_review_reference": "flatfield-review-reference",
        "flat_field_correction_reference": "flatfield-correction-v1",
        "flat_field_correction_applied": True,
        "linearized_signal_unit": "uGy",
        "operator_reference": "operator-pseudonym",
        "analysis_roi_row_start_px": 10,
        "analysis_roi_column_start_px": 10,
        "relative_kerma_tolerance_percent": 2.0,
        "window_size_px": 32,
        "overlap_px": 16,
        "minimum_source_pixel_count": 40_000,
        "trend_removal_method": NPSTrendRemovalMethod.QUADRATIC_2D,
    }
    values.update(overrides)
    return MammographyNPSConfig(**values)


def make_nps_result(
    multiplier,
    *,
    measured_kerma=None,
    calibration_state="calibration-state-01",
    offset_event_reference=None,
    offset_only_attested=False,
    filter_type="Rh",
    kvp=28.0,
    pipeline="clinical-flatfield-pipeline-v1",
    linearization="inverse-response-v1",
):
    target_kerma = (
        REFERENCE_KERMA_UGY * multiplier
        if measured_kerma is None else measured_kerma
    )
    rows = columns = 100
    kerma_values = (target_kerma,) * 4
    exposures = []
    for index in range(4):
        rng = np.random.default_rng(9100 + index)
        pixels = 100.0 + rng.normal(0.0, 2.0, (rows, columns))
        metadata = ImageMetadata(
            modality="MG",
            sop_class_uid=DM_PROCESSING,
            image_type=("ORIGINAL", "PRIMARY"),
            rows=rows,
            columns=columns,
            number_of_frames=1,
            samples_per_pixel=1,
            photometric_interpretation="MONOCHROME2",
            imager_pixel_spacing_mm=(1.0, 1.0),
            manufacturer="Hologic",
            manufacturer_model_name="Selenia Dimensions",
            kvp=kvp,
            exposure_mas=8.0 * multiplier,
            anode_target_material="W",
            filter_type=filter_type,
            filter_materials=("Rh",),
            exposure_control_mode="MANUAL",
            detector_type="DIRECT",
            detector_configuration="FULL_FIELD",
        )
        exposures.append(MammographyNPSExposure(
            pixels=pixels.astype(np.float32),
            metadata=metadata,
            air_kerma_ugy=kerma_values[index],
            kerma_source=KermaSource.CALIBRATED_DOSIMETER,
            kerma_kind=KermaKind.INCIDENT_AIR_KERMA,
            kerma_reference=f"kerma-{multiplier:g}-{index}",
            exposure_setting_reference=f"acquisition-{multiplier:g}",
            image_artifact_reference=f"nps-{multiplier:g}-image-{index}",
            image_artifact_sha256=f"{int(multiplier * 1000) + index + 1:064x}",
            image_pipeline_id=pipeline,
            linearized_pixels=True,
            linearization_reference=linearization,
            environment_reference=f"environment-{multiplier:g}-{index}",
        ))
    result = analyze_mammography_nps(
        exposures,
        make_config(
            multiplier,
            calibration_state,
            offset_calibration_event_reference=offset_event_reference,
            offset_calibration_only_attested=offset_only_attested,
        ),
    )
    assert result.state is NPSAnalysisState.MEASURED
    return result


def make_series(level_overrides=None):
    level_overrides = level_overrides or {}
    levels = []
    for multiplier in NPS_REQUIRED_EXPOSURE_MULTIPLIERS:
        kwargs = level_overrides.get(multiplier, {})
        result = make_nps_result(multiplier, **kwargs)
        levels.append(MammographyNPSLevelInput(
            exposure_multiplier=multiplier,
            nps_result=result,
        ))
    return levels


def make_series_config(**overrides):
    values = {
        "study_id": "nps-seven-level-study-01",
        "scanner_profile_id": "scanner-class-series-test",
        "reference_exposure_level_reference": "level-1",
        "reference_incident_air_kerma_ugy": REFERENCE_KERMA_UGY,
        "relative_kerma_tolerance_percent": 2.0,
    }
    values.update(overrides)
    return MammographyNPSMultiLevelConfig(**values)


def test_valid_seven_level_series_checks_actual_kerma_ratios_and_sorts_levels():
    levels = list(reversed(make_series()))
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.MEASURED
    assert result.qc_report.status is QCStatus.REVIEW_REQUIRED
    assert tuple(item.exposure_multiplier for item in result.level_summaries) == (
        0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0
    )
    assert all(
        item.measured_incident_air_kerma_ugy == pytest.approx(
            item.target_incident_air_kerma_ugy
        )
        for item in result.level_summaries
    )
    assert result.offset_calibration_exception_used is False


def test_series_serialization_preserves_all_seven_level_results_without_nan():
    result = analyze_mammography_nps_multi_level(
        make_series(),
        make_series_config(),
    )
    summary = json.loads(json.dumps(result.to_dict(), allow_nan=False))
    complete = json.loads(
        json.dumps(result.to_dict(include_level_curves=True), allow_nan=False)
    )

    assert len(summary["level_summaries"]) == 7
    assert summary["nps_level_analyses"] is None
    assert len(complete["nps_level_analyses"]) == 7
    assert complete["dqe_calculated"] is False
    assert complete["equipment_acceptance"] is False


def test_missing_exposure_level_abstains():
    result = analyze_mammography_nps_multi_level(
        make_series()[:-1],
        make_series_config(),
    )

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN


def test_duplicate_exposure_multiplier_abstains():
    levels = make_series()
    levels[-1] = replace(levels[-1], exposure_multiplier=4.0)
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "exactly once" in item or "Missing prescribed" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_unprescribed_exposure_multiplier_abstains():
    levels = make_series()
    levels[-1] = replace(levels[-1], exposure_multiplier=6.0)
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE


def test_measured_air_kerma_outside_target_tolerance_abstains():
    levels = make_series({
        2.0: {"measured_kerma": REFERENCE_KERMA_UGY * 2.0 * 1.10}
    })
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "relative kerma tolerance" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_reference_level_reference_must_identify_one_times_level():
    result = analyze_mammography_nps_multi_level(
        make_series(),
        make_series_config(reference_exposure_level_reference="wrong-reference"),
    )

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "1x level" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_scanner_profile_must_match_study_scope():
    result = analyze_mammography_nps_multi_level(
        make_series(),
        make_series_config(scanner_profile_id="other-scanner"),
    )

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE


def test_kvp_must_remain_constant_across_seven_levels():
    levels = make_series({4.0: {"kvp": 30.0}})
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "invariant field 'kvp'" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_filter_and_target_must_remain_constant_across_levels():
    levels = make_series({0.5: {"filter_type": "Ag"}})
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "invariant field 'filter_type'" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_linearization_and_image_pipeline_must_remain_constant():
    levels = make_series({2.0: {"pipeline": "different-pipeline"}})
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "same image-processing pipeline" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )

    levels = make_series({2.0: {"linearization": "different-inverse-response"}})
    result = analyze_mammography_nps_multi_level(levels, make_series_config())
    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "same detector linearization" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_detector_calibration_change_abstains_without_offset_exception():
    levels = make_series({2.0: {"calibration_state": "calibration-state-after-change"}})
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "calibration state changed" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_explicit_offset_only_calibration_change_is_retained_for_review():
    levels = make_series({
        2.0: {
            "calibration_state": "calibration-state-after-offset",
            "offset_event_reference": "offset-event-record-01",
            "offset_only_attested": True,
        }
    })
    result = analyze_mammography_nps_multi_level(
        levels,
        make_series_config(
            allow_offset_calibration_only_changes=True,
            offset_calibration_policy_reference="approved-offset-calibration-procedure-v1",
        ),
    )

import json
from dataclasses import replace

import numpy as np
import pytest

from oncoprecision.contracts import ImageMetadata, QCStatus
from oncoprecision.phantom.nps import (
    DM_PROCESSING,
    NPSAnalysisState,
    NPSTrendRemovalMethod,
    MammographyNPSConfig,
    MammographyNPSExposure,
    analyze_mammography_nps,
)
from oncoprecision.phantom.nps_series import (
    NPS_REQUIRED_EXPOSURE_MULTIPLIERS,
    NPSMultiLevelState,
    MammographyNPSLevelInput,
    MammographyNPSMultiLevelConfig,
    analyze_mammography_nps_multi_level,
)
from oncoprecision.phantom.response_noise import KermaKind, KermaSource


REFERENCE_KERMA_UGY = 80.0


def make_config(multiplier, calibration_state="calibration-state-01", **overrides):
    values = {
        "scanner_profile_id": "scanner-class-series-test",
        "exposure_level_reference": f"level-{multiplier:g}",
        "acquisition_setting_reference": f"acquisition-{multiplier:g}",
        "detector_calibration_state_reference": calibration_state,
        "flat_field_review_reference": "flatfield-review-reference",
        "flat_field_correction_reference": "flatfield-correction-v1",
        "flat_field_correction_applied": True,
        "linearized_signal_unit": "uGy",
        "operator_reference": "operator-pseudonym",
        "analysis_roi_row_start_px": 10,
        "analysis_roi_column_start_px": 10,
        "relative_kerma_tolerance_percent": 2.0,
        "window_size_px": 32,
        "overlap_px": 16,
        "minimum_source_pixel_count": 40_000,
        "trend_removal_method": NPSTrendRemovalMethod.QUADRATIC_2D,
    }
    values.update(overrides)
    return MammographyNPSConfig(**values)


def make_nps_result(
    multiplier,
    *,
    measured_kerma=None,
    calibration_state="calibration-state-01",
    offset_event_reference=None,
    offset_only_attested=False,
    filter_type="Rh",
    kvp=28.0,
    pipeline="clinical-flatfield-pipeline-v1",
    linearization="inverse-response-v1",
):
    target_kerma = (
        REFERENCE_KERMA_UGY * multiplier
        if measured_kerma is None else measured_kerma
    )
    rows = columns = 100
    kerma_values = (target_kerma,) * 4
    exposures = []
    for index in range(4):
        rng = np.random.default_rng(9100 + index)
        pixels = 100.0 + rng.normal(0.0, 2.0, (rows, columns))
        metadata = ImageMetadata(
            modality="MG",
            sop_class_uid=DM_PROCESSING,
            image_type=("ORIGINAL", "PRIMARY"),
            rows=rows,
            columns=columns,
            number_of_frames=1,
            samples_per_pixel=1,
            photometric_interpretation="MONOCHROME2",
            imager_pixel_spacing_mm=(1.0, 1.0),
            manufacturer="Hologic",
            manufacturer_model_name="Selenia Dimensions",
            kvp=kvp,
            exposure_mas=8.0 * multiplier,
            anode_target_material="W",
            filter_type=filter_type,
            filter_materials=("Rh",),
            exposure_control_mode="MANUAL",
            detector_type="DIRECT",
            detector_configuration="FULL_FIELD",
        )
        exposures.append(MammographyNPSExposure(
            pixels=pixels.astype(np.float32),
            metadata=metadata,
            air_kerma_ugy=kerma_values[index],
            kerma_source=KermaSource.CALIBRATED_DOSIMETER,
            kerma_kind=KermaKind.INCIDENT_AIR_KERMA,
            kerma_reference=f"kerma-{multiplier:g}-{index}",
            exposure_setting_reference=f"acquisition-{multiplier:g}",
            image_artifact_reference=f"nps-{multiplier:g}-image-{index}",
            image_artifact_sha256=f"{int(multiplier * 1000) + index + 1:064x}",
            image_pipeline_id=pipeline,
            linearized_pixels=True,
            linearization_reference=linearization,
            environment_reference=f"environment-{multiplier:g}-{index}",
        ))
    result = analyze_mammography_nps(
        exposures,
        make_config(
            multiplier,
            calibration_state,
            offset_calibration_event_reference=offset_event_reference,
            offset_calibration_only_attested=offset_only_attested,
        ),
    )
    assert result.state is NPSAnalysisState.MEASURED
    return result


def make_series(level_overrides=None):
    level_overrides = level_overrides or {}
    levels = []
    for multiplier in NPS_REQUIRED_EXPOSURE_MULTIPLIERS:
        kwargs = level_overrides.get(multiplier, {})
        result = make_nps_result(multiplier, **kwargs)
        levels.append(MammographyNPSLevelInput(
            exposure_multiplier=multiplier,
            nps_result=result,
        ))
    return levels


def make_series_config(**overrides):
    values = {
        "study_id": "nps-seven-level-study-01",
        "scanner_profile_id": "scanner-class-series-test",
        "reference_exposure_level_reference": "level-1",
        "reference_incident_air_kerma_ugy": REFERENCE_KERMA_UGY,
        "relative_kerma_tolerance_percent": 2.0,
    }
    values.update(overrides)
    return MammographyNPSMultiLevelConfig(**values)


def test_valid_seven_level_series_checks_actual_kerma_ratios_and_sorts_levels():
    levels = list(reversed(make_series()))
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.MEASURED, result.qc_report.checks[0].details["blockers"]
    assert result.qc_report.status is QCStatus.REVIEW_REQUIRED
    assert tuple(item.exposure_multiplier for item in result.level_summaries) == (
        0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0
    )
    assert all(
        item.measured_incident_air_kerma_ugy == pytest.approx(
            item.target_incident_air_kerma_ugy
        )
        for item in result.level_summaries
    )
    assert result.offset_calibration_exception_used is False


def test_series_serialization_preserves_all_seven_level_results_without_nan():
    result = analyze_mammography_nps_multi_level(
        make_series(),
        make_series_config(),
    )
    summary = json.loads(json.dumps(result.to_dict(), allow_nan=False))
    complete = json.loads(
        json.dumps(result.to_dict(include_level_curves=True), allow_nan=False)
    )

    assert len(summary["level_summaries"]) == 7
    assert summary["nps_level_analyses"] is None
    assert len(complete["nps_level_analyses"]) == 7
    assert complete["dqe_calculated"] is False
    assert complete["equipment_acceptance"] is False


def test_missing_exposure_level_abstains():
    result = analyze_mammography_nps_multi_level(
        make_series()[:-1],
        make_series_config(),
    )

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN


def test_duplicate_exposure_multiplier_abstains():
    levels = make_series()
    levels[-1] = replace(levels[-1], exposure_multiplier=4.0)
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "exactly once" in item or "Missing prescribed" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_unprescribed_exposure_multiplier_abstains():
    levels = make_series()
    levels[-1] = replace(levels[-1], exposure_multiplier=6.0)
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE


def test_measured_air_kerma_outside_target_tolerance_abstains():
    levels = make_series({
        2.0: {"measured_kerma": REFERENCE_KERMA_UGY * 2.0 * 1.10}
    })
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "relative kerma tolerance" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_reference_level_reference_must_identify_one_times_level():
    result = analyze_mammography_nps_multi_level(
        make_series(),
        make_series_config(reference_exposure_level_reference="wrong-reference"),
    )

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "1x level" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_scanner_profile_must_match_study_scope():
    result = analyze_mammography_nps_multi_level(
        make_series(),
        make_series_config(scanner_profile_id="other-scanner"),
    )

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE


def test_kvp_must_remain_constant_across_seven_levels():
    levels = make_series({4.0: {"kvp": 30.0}})
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "invariant field 'kvp'" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_filter_and_target_must_remain_constant_across_levels():
    levels = make_series({0.5: {"filter_type": "Ag"}})
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "invariant field 'filter_type'" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_linearization_and_image_pipeline_must_remain_constant():
    levels = make_series({2.0: {"pipeline": "different-pipeline"}})
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "same image-processing pipeline" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )

    levels = make_series({2.0: {"linearization": "different-inverse-response"}})
    result = analyze_mammography_nps_multi_level(levels, make_series_config())
    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "same detector linearization" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_detector_calibration_change_abstains_without_offset_exception():
    levels = make_series({2.0: {"calibration_state": "calibration-state-after-change"}})
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "calibration state changed" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_explicit_offset_only_calibration_change_is_retained_for_review():
    levels = make_series({
        2.0: {
            "calibration_state": "calibration-state-after-offset",
            "offset_event_reference": "offset-event-record-01",
            "offset_only_attested": True,
        }
    })
    result = analyze_mammography_nps_multi_level(
        levels,
        make_series_config(
            allow_offset_calibration_only_changes=True,
            offset_calibration_policy_reference="approved-offset-calibration-procedure-v1",
        ),
    )

    assert result.offset_calibration_exception_used is True
    check = next(
        item for item in result.qc_report.checks
        if item.name == "detector_calibration_continuity"
    )
    assert check.status is QCStatus.REVIEW_REQUIRED
    assert result.level_summaries[4].offset_calibration_event_reference == "offset-event-record-01"


def test_offset_event_with_unchanged_calibration_id_still_requires_policy():
    levels = make_series({
        2.0: {
            "offset_event_reference": "offset-event-record-unchanged-state",
            "offset_only_attested": True,
        }
    })
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "offset-calibration event was recorded" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_offset_only_change_requires_event_attestation_and_policy():
    levels = make_series({
        2.0: {
            "calibration_state": "calibration-state-after-offset",
            "offset_only_attested": False,
        }
    })
    result = analyze_mammography_nps_multi_level(
        levels,
        make_series_config(
            allow_offset_calibration_only_changes=True,
            offset_calibration_policy_reference="approved-offset-calibration-procedure-v1",
        ),
    )

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE

    levels = make_series({
        2.0: {
            "calibration_state": "calibration-state-after-offset",
            "offset_event_reference": "offset-event-record-01",
            "offset_only_attested": True,
        }
    })
    result = analyze_mammography_nps_multi_level(
        levels,
        make_series_config(allow_offset_calibration_only_changes=True),
    )
    assert result.state is NPSMultiLevelState.NOT_EVALUABLE


def test_exposure_setting_references_must_be_unique():
    levels = make_series()
    levels[1] = replace(
        levels[1],
        nps_result=replace(
            levels[1].nps_result,
            acquisition_setting_reference="acquisition-0.125",
        ),
    )
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "Acquisition-setting references" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_one_level_not_evaluable_causes_series_abstention():
    levels = make_series()
    levels[2] = replace(
        levels[2],
        nps_result=replace(
            levels[2].nps_result,
            state=NPSAnalysisState.NOT_EVALUABLE,
        ),
    )
    result = analyze_mammography_nps_multi_level(levels, make_series_config())

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert any(
        "not a measured NPS result" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("study_id", ""),
        ("scanner_profile_id", ""),
        ("reference_exposure_level_reference", ""),
        ("reference_incident_air_kerma_ugy", 0.0),
        ("relative_kerma_tolerance_percent", float("nan")),
    ],
)
def test_invalid_multilevel_config_abstains(field, value):
    result = analyze_mammography_nps_multi_level(
        make_series(),
        make_series_config(**{field: value}),
    )

    assert result.state is NPSMultiLevelState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN
