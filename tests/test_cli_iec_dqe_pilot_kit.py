import csv
import json
import sys
from types import SimpleNamespace

import oncoprecision.cli as cli
from oncoprecision.cli import main
from oncoprecision.phantom.iec_dqe_pilot_kit import assemble_iec_dqe_pilot_capture
from tests.test_iec_dqe_pilot_kit import (
    BLOCK_FIELDS,
    complete_capture_kit,
    read_csv,
    write_csv,
)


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


def test_cli_pilot_preflight_verifies_sidecar_and_writes_manifest_hash(
    tmp_path, monkeypatch, capsys
):
    manifest_path = tmp_path / "iec-dqe-repeat-study.json"
    kit_dir = tmp_path / "iec-dqe-pilot-kit"
    output_path = tmp_path / "pilot-preflight.json"
    manifest_sha = "a" * 64
    provenance_sha = "b" * 64

    monkeypatch.setattr(
        cli,
        "verify_iec_dqe_pilot_capture_provenance",
        lambda manifest, kit: {
            "verification_state": "VERIFIED",
            "capture_provenance_sha256": provenance_sha,
        },
    )
    monkeypatch.setattr(
        cli,
        "load_iec_dqe_repeat_manifest",
        lambda path: SimpleNamespace(
            blocks=(),
            config=object(),
            input_manifest_sha256=manifest_sha,
        ),
    )

    class FakePreflightResult:
        study_id = "IEC-PILOT-CLI-01"
        study_status = "READY_FOR_PILOT_ANALYSIS"
        submitted_block_count = 5
        accepted_block_count = 5
        quarantined_block_count = 0
        rejected_block_count = 0

        def to_dict(self):
            return {
                "study_id": self.study_id,
                "study_status": self.study_status,
                "submitted_block_count": self.submitted_block_count,
            }

    monkeypatch.setattr(
        cli,
        "assess_iec_dqe_pilot_blocks",
        lambda blocks, config: FakePreflightResult(),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "preflight-iec-dqe-pilot",
            "--manifest",
            str(manifest_path),
            "--kit-dir",
            str(kit_dir),
            "--output-json",
            str(output_path),
        ],
    )

    assert main() == 0
    summary = json.loads(capsys.readouterr().out)
    payload = json.loads(output_path.read_text(encoding="utf-8"))

    assert summary["study_status"] == "READY_FOR_PILOT_ANALYSIS"
    assert summary["input_manifest_sha256"] == manifest_sha
    assert summary["capture_provenance_sha256"] == provenance_sha
    assert payload["input_manifest_sha256"] == manifest_sha
    assert payload["capture_provenance"]["verification_state"] == "VERIFIED"


def _run_pilot_analysis_cli(manifest_path, kit_dir, output_dir, monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "analyze-iec-dqe-pilot-repeat-study",
            "--manifest",
            str(manifest_path),
            "--kit-dir",
            str(kit_dir),
            "--output-dir",
            str(output_dir),
        ],
    )


def test_cli_pilot_analysis_rechecks_provenance_and_preflight_before_empirical_run(
    tmp_path, monkeypatch, capsys
):
    kit_dir = complete_capture_kit(tmp_path)
    manifest_path = tmp_path / "iec-dqe-repeat-study.json"
    assemble_iec_dqe_pilot_capture(kit_dir, manifest_path)
    output_dir = tmp_path / "analysis-output"

    _run_pilot_analysis_cli(manifest_path, kit_dir, output_dir, monkeypatch)

    assert main() == 0
    summary = json.loads(capsys.readouterr().out)
    payload = json.loads(
        (output_dir / "iec_dqe_empirical_uncertainty.json").read_text(
            encoding="utf-8"
        )
    )

    assert summary["pilot_status"] == "READY_FOR_PILOT_ANALYSIS"
    assert payload["pilot_preflight"]["study_status"] == "READY_FOR_PILOT_ANALYSIS"
    assert payload["capture_provenance"]["verification_state"] == "VERIFIED"
    assert payload["analysis"]["state"] == "ESTIMATED"


def test_cli_pilot_analysis_stops_before_empirical_estimator_when_preflight_holds(
    tmp_path, monkeypatch, capsys
):
    kit_dir = complete_capture_kit(tmp_path)
    block_rows = read_csv(kit_dir / "block_register.csv")
    block_rows[0]["first_hvl_mm_al"] = "0.60"
    write_csv(kit_dir / "block_register.csv", BLOCK_FIELDS, block_rows)

    manifest_path = tmp_path / "iec-dqe-repeat-study.json"
    assemble_iec_dqe_pilot_capture(kit_dir, manifest_path)
    output_dir = tmp_path / "analysis-output"

    _run_pilot_analysis_cli(manifest_path, kit_dir, output_dir, monkeypatch)

    assert main() == 2
    summary = json.loads(capsys.readouterr().out)
    preflight_path = output_dir / "iec_dqe_pilot_preflight.json"
    preflight = json.loads(preflight_path.read_text(encoding="utf-8"))

    assert summary["study_status"] == "HOLD"
    assert preflight["rejected_block_count"] == 1
    assert not (output_dir / "iec_dqe_empirical_uncertainty.json").exists()
