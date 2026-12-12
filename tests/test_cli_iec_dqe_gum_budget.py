import hashlib
import json
import sys

from oncoprecision.cli import main


def make_manifest():
    return {
        "schema_version": 1,
        "config": {
            "study_id": "gum-cli-primary",
            "evaluation_reference": "analysis://horizontal-1x-2cycles-mm",
            "axis": "HORIZONTAL",
            "exposure_multiplier": 1.0,
            "frequency_cycles_per_mm": 2.0,
            "mtf": 0.55,
            "snr_in_squared": 1200.0,
            "kad_ugy": 80.0,
            "nps_out": 950.0,
            "type_a_relative_covariance": [
                [0.0004, 0.00002, 0.0, 0.00001],
                [0.00002, 0.0009, 0.00001, 0.0],
                [0.0, 0.00001, 0.0001, 0.00001],
                [0.00001, 0.0, 0.00001, 0.0006]
            ],
            "type_a_independent_block_count": 12,
            "type_a_estimator": "MEAN_OF_INDEPENDENT_BLOCKS",
            "type_a_covariance_reference": "empirical://repeat-study/bin-17",
            "type_a_result_sha256": "a" * 64,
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
            "monte_carlo_draws": 12000,
            "random_seed": 24680,
            "coverage_probability": 0.95,
            "first_order_comparison_tolerance_percent": 10.0,
            "monte_carlo_stability_tolerance_percent": 10.0
        }
    }


def test_cli_analyzes_gum_budget_and_hashes_exact_manifest_bytes(
    tmp_path, monkeypatch, capsys
):
    manifest_path = tmp_path / "budget.json"
    raw = json.dumps(make_manifest(), allow_nan=False).encode("utf-8")
    manifest_path.write_bytes(raw)
    output_dir = tmp_path / "output"

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "analyze-iec-dqe-gum-budget",
            "--manifest",
            str(manifest_path),
            "--output-dir",
            str(output_dir),
        ],
    )

    assert main() == 0
    stdout = capsys.readouterr().out
    artifact_path = output_dir / "iec_dqe_gum_budget.json"
    payload = json.loads(artifact_path.read_text(encoding="utf-8"))

    assert payload["input_manifest_sha256"] == hashlib.sha256(raw).hexdigest()
    assert payload["analysis"]["state"] == "EVALUATED"
    assert payload["analysis"]["qc"]["status"] == "REVIEW_REQUIRED"
    assert artifact_path.read_text(encoding="utf-8").endswith("\n")
    assert str(tmp_path) not in stdout
    assert str(tmp_path) not in artifact_path.read_text(encoding="utf-8")
