import hashlib
import json

import numpy as np
import pytest

from oncoprecision.phantom.iec_gum_uncertainty import (
    IECDQEGUMBudgetConfig,
    IECDQEGUMState,
    IECDQETypeBDistribution,
    IECDQETypeBSource,
    analyze_iec_dqe_gum_budget,
)
from oncoprecision.phantom.iec_gum_uncertainty_io import (
    load_iec_dqe_gum_budget_manifest,
)


def make_source(**overrides):
    values = {
        "source_id": "dosimeter-cal",
        "category": "DOSIMETER_CALIBRATION",
        "reference": "certificate://dosimeter-2026",
        "distribution": IECDQETypeBDistribution.RECTANGULAR,
        "standard_uncertainty": 0.01,
        "relative_sensitivity_coefficients": (0.0, 0.0, 1.0, 0.0),
        "degrees_of_freedom": None,
        "evaluation_note": "Certificate expanded uncertainty divided by its stated k.",
    }
    values.update(overrides)
    return IECDQETypeBSource(**values)


def make_config(**overrides):
    values = {
        "study_id": "gum-primary-01",
        "evaluation_reference": "analysis://horizontal-1x-2cycles-mm",
        "axis": "HORIZONTAL",
        "exposure_multiplier": 1.0,
        "frequency_cycles_per_mm": 2.0,
        "mtf": 0.55,
        "snr_in_squared": 1200.0,
        "kad_ugy": 80.0,
        "nps_out": 950.0,
        "type_a_relative_covariance": (
            (0.0004, 0.00002, 0.0, 0.00001),
            (0.00002, 0.0009, 0.00001, 0.0),
            (0.0, 0.00001, 0.0001, 0.00001),
            (0.00001, 0.0, 0.00001, 0.0006),
        ),
        "type_a_independent_block_count": 12,
        "type_a_estimator": "MEAN_OF_INDEPENDENT_BLOCKS",
        "type_a_covariance_reference": "empirical://repeat-study/bin-17",
        "type_a_result_sha256": "a" * 64,
        "type_b_sources": (make_source(),),
        "type_b_inventory_complete": True,
        "type_a_type_b_independent": True,
        "type_b_sources_independent": True,
        "dependence_assessment_reference": "assessment://type-a-type-b-independence-v1",
        "analysis_stage": "CONFIRMATORY",
        "planned_independent_block_count": 12,
        "design_plan_reference": "design://repeat-study-plan-v1",
        "design_plan_sha256": "b" * 64,
        "monte_carlo_draws": 20000,
        "random_seed": 424242,
        "coverage_probability": 0.95,
        "first_order_comparison_tolerance_percent": 5.0,
        "monte_carlo_stability_tolerance_percent": 5.0,
    }
    values.update(overrides)
    return IECDQEGUMBudgetConfig(**values)


def test_gum_budget_combines_type_a_and_type_b_and_runs_exact_dqe_monte_carlo():
    result = analyze_iec_dqe_gum_budget(make_config())

    assert result.state is IECDQEGUMState.EVALUATED
    assert result.qc_report.status.value == "REVIEW_REQUIRED"
    data = result.to_dict()["analysis"]
    assert data["combined_gum_first_order"]["combined_standard_uncertainty"] > 0
    assert data["jcgm101_monte_carlo"]["standard_uncertainty"] > 0
    assert data["jcgm101_monte_carlo"]["equal_tail_coverage_interval"]["lower"] < (
        data["jcgm101_monte_carlo"]["equal_tail_coverage_interval"]["upper"]
    )
    assert data["type_b"]["sources"][0]["reference"] == "certificate://dosimeter-2026"
    assert data["model_assumptions"]["dqe_equation_evaluated_exactly_per_draw"] is True


def test_common_type_b_source_induces_correlated_input_effects():
    source = make_source(
        relative_sensitivity_coefficients=(1.0, 0.0, 1.0, 0.0)
    )
    data = analyze_iec_dqe_gum_budget(
        make_config(type_b_sources=(source,))
    ).to_dict()["analysis"]

    covariance = np.asarray(data["type_b"]["relative_covariance_matrix"])
    assert covariance[0, 2] == pytest.approx(0.0001)


def test_mean_of_independent_blocks_scales_type_a_covariance_by_n():
    single = analyze_iec_dqe_gum_budget(
        make_config(type_a_estimator="SINGLE_BLOCK")
    ).to_dict()["analysis"]["type_a"]["relative_covariance_matrix"]
    mean = analyze_iec_dqe_gum_budget(
        make_config(type_a_estimator="MEAN_OF_INDEPENDENT_BLOCKS")
    ).to_dict()["analysis"]["type_a"]["relative_covariance_matrix"]

    assert np.allclose(np.asarray(single) / 12, np.asarray(mean))


def test_non_positive_monte_carlo_input_abstains_without_discarding_draws():
    source = make_source(
        standard_uncertainty=2.0,
        relative_sensitivity_coefficients=(0.0, 0.0, 0.0, 1.0),
        distribution=IECDQETypeBDistribution.RECTANGULAR,
    )
    result = analyze_iec_dqe_gum_budget(make_config(type_b_sources=(source,)))

    assert result.state is IECDQEGUMState.NOT_EVALUABLE
    assert any("non-positive DQE input" in item for item in result.blockers)


def test_type_b_inventory_or_cross_category_independence_must_be_explicit():
    missing = analyze_iec_dqe_gum_budget(
        make_config(type_b_inventory_complete=False)
    )
    correlated = analyze_iec_dqe_gum_budget(
        make_config(type_b_sources_independent=False)
    )

    assert missing.state is IECDQEGUMState.NOT_EVALUABLE
    assert correlated.state is IECDQEGUMState.NOT_EVALUABLE


def test_boolean_type_b_sensitivity_coefficients_are_rejected():
    source = make_source(
        relative_sensitivity_coefficients=(True, 0.0, 1.0, 0.0)
    )
    result = analyze_iec_dqe_gum_budget(make_config(type_b_sources=(source,)))

    assert result.state is IECDQEGUMState.NOT_EVALUABLE
    assert any("numeric relative sensitivity coefficients" in item for item in result.blockers)


def test_non_positive_semidefinite_type_a_covariance_abstains():
    covariance = (
        (0.01, 0.02, 0.0, 0.0),
        (0.02, 0.01, 0.0, 0.0),
        (0.0, 0.0, 0.01, 0.0),
        (0.0, 0.0, 0.0, 0.01),
    )
    result = analyze_iec_dqe_gum_budget(
        make_config(type_a_relative_covariance=covariance)
    )

    assert result.state is IECDQEGUMState.NOT_EVALUABLE
    assert any("positive semidefinite" in item for item in result.blockers)


def manifest_payload():
    config = make_config()
    source = config.type_b_sources[0]
    return {
        "schema_version": 1,
        "config": {
            **{
                field: getattr(config, field)
                for field in (
                    "study_id", "evaluation_reference", "axis", "exposure_multiplier",
                    "frequency_cycles_per_mm", "mtf", "snr_in_squared", "kad_ugy",
                    "nps_out", "type_a_relative_covariance",
                    "type_a_independent_block_count", "type_a_estimator",
                    "type_a_covariance_reference", "type_a_result_sha256",
                    "type_b_inventory_complete", "type_a_type_b_independent",
                    "type_b_sources_independent", "dependence_assessment_reference",
                    "analysis_stage", "planned_independent_block_count",
                    "design_plan_reference", "design_plan_sha256",
                    "monte_carlo_draws", "random_seed",
                    "coverage_probability", "first_order_comparison_tolerance_percent",
                    "monte_carlo_stability_tolerance_percent",
                )
            },
            "type_b_sources": [{
                "source_id": source.source_id,
                "category": source.category,
                "reference": source.reference,
                "distribution": source.distribution.value,
                "standard_uncertainty": source.standard_uncertainty,
                "relative_sensitivity_coefficients": list(
                    source.relative_sensitivity_coefficients
                ),
                "degrees_of_freedom": source.degrees_of_freedom,
                "evaluation_note": source.evaluation_note,
            }],
        },
    }


def test_strict_loader_hashes_exact_input_bytes_and_rejects_unknown_fields(tmp_path):
    path = tmp_path / "budget.json"
    raw = json.dumps(manifest_payload(), allow_nan=False).encode("utf-8")
    path.write_bytes(raw)

    loaded = load_iec_dqe_gum_budget_manifest(path)

    assert loaded.input_manifest_sha256 == hashlib.sha256(raw).hexdigest()
    assert loaded.config.type_b_sources[0].distribution is (
        IECDQETypeBDistribution.RECTANGULAR
    )

    payload = manifest_payload()
    payload["unexpected"] = True
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="root"):
        load_iec_dqe_gum_budget_manifest(path)


def test_strict_loader_rejects_duplicate_json_keys(tmp_path):
    path = tmp_path / "budget.json"
    path.write_text('{"schema_version":1,"schema_version":1,"config":{}}', encoding="utf-8")

    with pytest.raises(ValueError, match="duplicate"):
        load_iec_dqe_gum_budget_manifest(path)


def test_loader_binds_type_a_covariance_to_sha_selected_curve_and_frequency(tmp_path):
    config = make_config()
    type_a_result = {
        "schema_version": 1,
        "analysis": {
            "state": "ESTIMATED",
            "study_id": config.study_id,
            "component_order": ["MTF", "SNR_IN_SQUARED", "K_AD", "NPS_OUT"],
            "independent_block_count": config.type_a_independent_block_count,
            "curves": [{
                "exposure_multiplier": config.exposure_multiplier,
                "axis": config.axis,
                "bins": [{
                    "frequency_cycles_per_mm": config.frequency_cycles_per_mm,
                    "component_mean_values": [
                        config.mtf, config.snr_in_squared, config.kad_ugy, config.nps_out
                    ],
                    "relative_covariance_matrix": [
                        list(row) for row in config.type_a_relative_covariance
                    ],
                }],
            }],
        },
    }
    type_a_path = tmp_path / "type-a.json"
    type_a_raw = json.dumps(type_a_result, allow_nan=False).encode("utf-8")
    type_a_path.write_bytes(type_a_raw)

    manifest = manifest_payload()
    manifest["config"]["type_a_result_sha256"] = hashlib.sha256(
        type_a_raw
    ).hexdigest()
    manifest_path = tmp_path / "gum.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    loaded = load_iec_dqe_gum_budget_manifest(
        manifest_path,
        type_a_result_path=type_a_path,
    )

    assert loaded.config.type_a_relative_covariance == config.type_a_relative_covariance
    assert (
        loaded.config.mtf,
        loaded.config.snr_in_squared,
        loaded.config.kad_ugy,
        loaded.config.nps_out,
    ) == (
        config.mtf,
        config.snr_in_squared,
        config.kad_ugy,
        config.nps_out,
    )
    assert loaded.config.type_a_result_sha256 == hashlib.sha256(type_a_raw).hexdigest()

    type_a_path.write_bytes(type_a_raw + b" ")
    with pytest.raises(ValueError, match="SHA-256"):
        load_iec_dqe_gum_budget_manifest(
            manifest_path,
            type_a_result_path=type_a_path,
        )


def test_pilot_stage_is_marked_as_non_confirmatory():
    result = analyze_iec_dqe_gum_budget(
        make_config(
            analysis_stage="PILOT",
            type_a_independent_block_count=5,
            planned_independent_block_count=173,
        )
    )

    assert result.state is IECDQEGUMState.PILOT_ONLY
    assert result.to_dict()["claims"]["predeclared_block_target_met"] is False
    assert result.to_dict()["analysis"]["study_design"]["predeclared_block_target_met"] is False


def test_confirmatory_stage_abstains_below_predeclared_block_requirement():
    result = analyze_iec_dqe_gum_budget(
        make_config(type_a_independent_block_count=11, planned_independent_block_count=12)
    )

    assert result.state is IECDQEGUMState.NOT_EVALUABLE
    assert any("below the predeclared design-plan requirement" in item for item in result.blockers)
