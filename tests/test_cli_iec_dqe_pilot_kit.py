import json
import sys

from oncoprecision.cli import main


def test_cli_creates_iec_dqe_pilot_capture_kit(tmp_path, monkeypatch, capsys):
    kit_dir = tmp_path / "iec-dqe-pilot-kit"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "create-iec-dqe-pilot-kit",
            "--study-id",
            "IEC-PILOT-CLI-01",
            "--output-dir",
            str(kit_dir),
            "--randomization-seed",
            "20261212",
        ],
    )

    assert main() == 0
    summary = json.loads(capsys.readouterr().out)

    assert summary["study_id"] == "IEC-PILOT-CLI-01"
    assert summary["pilot_block_count"] == 5
    assert summary["planned_acquisition_count"] == 45
    assert (kit_dir / "study_settings.json").exists()
    assert (kit_dir / "randomization_plan.json").exists()
    assert (kit_dir / "type_b_inventory.csv").exists()
