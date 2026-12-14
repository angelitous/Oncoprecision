import hashlib
import json
import sys

import oncoprecision.cli as cli
from oncoprecision.cli import main


TYPE_A_COVARIANCE = [
    [0.0004, 0.00002, 0.0, 0.00001],
    [0.00002, 0.0009, 0.00001, 0.0],
    [0.0, 0.00001, 0.0001, 0.00001],
    [0.00001, 0.0, 0.00001, 0.0006]
]


def make_type_a_result():
    return {
        "schema_version": 1,
        "analysis": {
            "state": "ESTIMATED",
            "study_id": "gum-cli-primary",
            "component_order": ["MTF", "SNR_IN_SQUARED", "K_AD", "NPS_OUT"],
            "independent_block_count": 12,
            "curves": [
                {
                    "exposure_multiplier": 1.0,
                    "axis": "HORIZONTAL",
                    "bins": [
                        {
                            "frequency_cycles_per_mm": 2.0,
                            "component_mean_values": [0.55, 1200.0, 80.0, 950.0],
                            "relative_covariance_matrix": TYPE_A_COVARIANCE
                        }
                    ]
                }
            ]
        }
    }


def make_manifest(type_a_sha256, design_plan_sha256):
    return {
        "schema_version": 1,
        "config": {
            "study_id": "gum-cli-primary",
            "evaluation_reference": "analysis://horizontal-1x-2cycles-mm",
            "axis": "HORIZONTAL",
            "exposure_multiplier": 1.0,
            "frequency_cycles_per_mm": 2.0,
            "type_a_independent_block_count": 12,
            "type_a_estimator": "MEAN_OF_INDEPENDENT_BLOCKS",
            "type_a_covariance_reference": "empirical://repeat-study/bin-17",
            "type_a_result_sha256": type_a_sha256,
            "type_b_sources": [
                {
                    "source_id": "dosimeter-cal",
                    "category": "DOSIMETER_CALIBRATION",
                    "reference": "certificate://dosimeter-2026",
                    "distribution": "RECTANGULAR",
                    "standard_uncertainty": 0.01,
                    "relative_sensitivity_coefficients": [0.0, 0.0, 1.0, 0.0],
                    "degrees_of_freedom": None,
                    "evaluation_note": "Expanded certificate uncertainty converted to standard uncertainty."
                }
            ],
            "type_b_inventory_complete": True,
            "type_a_type_b_independent": True,
            "type_b_sources_independent": True,
            "dependence_assessment_reference": "assessment://type-a-type-b-independence-v1",
            "analysis_stage": "CONFIRMATORY",
            "planned_independent_block_count": 12,
            "design_plan_reference": "design://gum-cli-primary",
            "design_plan_sha256": design_plan_sha256,
            "monte_carlo_draws": 12000,
            "random_seed": 24680,
            "coverage_probability": 0.95,
            "first_order_comparison_tolerance_percent": 10.0,
            "monte_carlo_stability_tolerance_percent": 10.0
        }
    }


def test_cli_analyzes_gum_budget_and_checks_inventory_provenance(
    tmp_path, monkeypatch, capsys
):
    type_a_path = tmp_path / "iec_dqe_empirical_uncertainty.json"
    type_a_raw = json.dumps(make_type_a_result(), allow_nan=False).encode("utf-8")
    type_a_path.write_bytes(type_a_raw)
    type_a_sha256 = hashlib.sha256(type_a_raw).hexdigest()

    design_plan_path = tmp_path / "study-design.json"
    design_plan_raw = json.dumps({
        "study_id": "gum-cli-primary",
        "estimable": True,
        "planned_independent_blocks": 12,
        "algebraic_full_rank_floor": 5,
    }, allow_nan=False).encode("utf-8")
    design_plan_path.write_bytes(design_plan_raw)
    design_plan_sha256 = hashlib.sha256(design_plan_raw).hexdigest()

    manifest_path = tmp_path / "budget.json"
    raw = json.dumps(
        make_manifest(type_a_sha256, design_plan_sha256), allow_nan=False
    ).encode("utf-8")
    manifest_path.write_bytes(raw)
    kit_dir = tmp_path / "capture-kit"
    kit_dir.mkdir()
    repeat_manifest_path = tmp_path / "repeat-study.json"
    inventory_provenance_path = tmp_path / "budget.json.inventory-provenance.json"
    output_dir = tmp_path / "output"
    expected_verification = {
        "verification_state": "VERIFIED",
        "inventory_provenance_sha256": "b" * 64,
        "gum_manifest_sha256": hashlib.sha256(raw).hexdigest(),
    }
    captured = {}

    def fake_verify(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return expected_verification

    monkeypatch.setattr(
        cli,
        "verify_iec_dqe_gum_inventory_provenance",
        fake_verify,
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "analyze-iec-dqe-gum-budget",
            "--manifest",
            str(manifest_path),
            "--inventory-provenance",
            str(inventory_provenance_path),
            "--kit-dir",
            str(kit_dir),
            "--repeat-manifest",
            str(repeat_manifest_path),
            "--type-a-analysis",
            str(type_a_path),
            "--design-plan",
            str(design_plan_path),
            "--output-dir",
            str(output_dir),
        ],
    )

    assert main() == 0
    summary = json.loads(capsys.readouterr().out)
    payload = json.loads(
        (output_dir / "iec_dqe_gum_budget.json").read_text(encoding="utf-8")
    )

    assert captured["args"] == (
        manifest_path,
        inventory_provenance_path,
    )
    assert captured["kwargs"]["repeat_manifest_path"] == repeat_manifest_path
    assert payload["inventory_provenance"]["verification_state"] == "VERIFIED"
    assert summary["inventory_provenance_sha256"] == "b" * 64


def test_cli_analyzes_gum_budget_and_hashes_exact_manifest_bytes(
    tmp_path, monkeypatch, capsys
):
    type_a_path = tmp_path / "iec_dqe_empirical_uncertainty.json"
    type_a_raw = json.dumps(make_type_a_result(), allow_nan=False).encode("utf-8")
    type_a_path.write_bytes(type_a_raw)
    type_a_sha256 = hashlib.sha256(type_a_raw).hexdigest()

    design_plan_path = tmp_path / "study-design.json"
    design_plan_raw = json.dumps({
        "study_id": "gum-cli-primary",
        "estimable": True,
        "planned_independent_blocks": 12,
        "algebraic_full_rank_floor": 5,
    }, allow_nan=False).encode("utf-8")
    design_plan_path.write_bytes(design_plan_raw)
    design_plan_sha256 = hashlib.sha256(design_plan_raw).hexdigest()

    manifest_path = tmp_path / "budget.json"
    raw = json.dumps(
        make_manifest(type_a_sha256, design_plan_sha256), allow_nan=False
    ).encode("utf-8")
    manifest_path.write_bytes(raw)
    (tmp_path / "capture-kit").mkdir()
    output_dir = tmp_path / "output"
    monkeypatch.setattr(
        cli,
        "verify_iec_dqe_gum_inventory_provenance",
        lambda *args, **kwargs: {
            "verification_state": "VERIFIED",
            "inventory_provenance_sha256": "b" * 64,
        },
    )

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "analyze-iec-dqe-gum-budget",
            "--manifest",
            str(manifest_path),
            "--inventory-provenance",
            str(manifest_path.with_name(manifest_path.name + ".inventory-provenance.json")),
            "--kit-dir",
            str(tmp_path / "capture-kit"),
            "--repeat-manifest",
            str(tmp_path / "repeat-study.json"),
            "--type-a-analysis",
            str(type_a_path),
            "--design-plan",
            str(design_plan_path),
            "--output-dir",
            str(output_dir),
        ],
    )

    assert main() == 0
    stdout = capsys.readouterr().out
    artifact_path = output_dir / "iec_dqe_gum_budget.json"
    payload = json.loads(artifact_path.read_text(encoding="utf-8"))

    assert payload["input_manifest_sha256"] == hashlib.sha256(raw).hexdigest()
    assert payload["inventory_provenance"]["verification_state"] == "VERIFIED"
    assert payload["analysis"]["state"] == "EVALUATED"
    assert payload["analysis"]["qc"]["status"] == "REVIEW_REQUIRED"
    assert payload["analysis"]["analysis"]["type_a"]["result_sha256"] == type_a_sha256
    assert payload["analysis"]["analysis"]["inputs"]["mtf"] == 0.55
    assert payload["analysis"]["analysis"]["inputs"]["snr_in_squared"] == 1200.0
    assert payload["analysis"]["analysis"]["inputs"]["kad_ugy"] == 80.0
    assert payload["analysis"]["analysis"]["inputs"]["nps_out"] == 950.0
    assert artifact_path.read_text(encoding="utf-8").endswith("\n")
    assert str(tmp_path) not in stdout
    assert str(tmp_path) not in artifact_path.read_text(encoding="utf-8")
