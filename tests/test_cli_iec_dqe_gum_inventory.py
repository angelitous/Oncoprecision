import json
import sys

import oncoprecision.cli as cli
from oncoprecision.cli import main


def test_cli_builds_gum_manifest_from_reviewed_type_b_inventory(
    tmp_path, monkeypatch, capsys
):
    manifest_path = tmp_path / "gum.json"
    expected = {
        "study_id": "IEC-PILOT-CLI-01",
        "gum_manifest_path": str(manifest_path),
        "gum_manifest_sha256": "a" * 64,
        "provenance_sidecar": "gum.json.inventory-provenance.json",
        "provenance_sha256": "b" * 64,
        "included_type_b_source_count": 1,
        "included_type_b_source_ids": ["dosimeter-calibration-01"],
        "excluded_inventory_source_ids": {
            "not_applicable_source_ids": ["unused-source-01"],
            "type_a_only_source_ids": ["stp-repeatability-01"],
        },
        "type_a_block_count": 5,
        "planned_independent_block_count": 173,
        "evaluation_point": {
            "axis": "HORIZONTAL",
            "exposure_multiplier": 1.0,
            "frequency_cycles_per_mm": 1.0,
        },
        "use": "research_only",
    }
    captured = {}

    def fake_builder(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return expected

    monkeypatch.setattr(
        cli,
        "build_iec_dqe_gum_budget_manifest_from_inventory",
        fake_builder,
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "build-iec-dqe-gum-budget-from-inventory",
            "--kit-dir",
            str(tmp_path / "kit"),
            "--repeat-manifest",
            str(tmp_path / "repeat.json"),
            "--type-a-analysis",
            str(tmp_path / "type-a.json"),
            "--design-plan",
            str(tmp_path / "design.json"),
            "--output-manifest",
            str(manifest_path),
            "--evaluation-reference",
            "analysis://horizontal-1x-1cycle-per-mm",
            "--axis",
            "HORIZONTAL",
            "--exposure-multiplier",
            "1",
            "--frequency-cycles-per-mm",
            "1",
            "--type-a-estimator",
            "MEAN_OF_INDEPENDENT_BLOCKS",
            "--dependence-assessment-reference",
            "assessment://IEC-PILOT-CLI-01/dependence-v1",
            "--monte-carlo-draws",
            "12000",
            "--random-seed",
            "4321",
        ],
    )

    assert main() == 0
    summary = json.loads(capsys.readouterr().out)

    assert captured["kwargs"]["type_a_estimator"] == "MEAN_OF_INDEPENDENT_BLOCKS"
    assert captured["kwargs"]["monte_carlo_draws"] == 12000
    assert summary["gum_manifest_sha256"] == "a" * 64
    assert summary["included_type_b_source_count"] == 1
    assert summary["excluded_inventory_source_ids"]["type_a_only_source_ids"] == [
        "stp-repeatability-01"
    ]
