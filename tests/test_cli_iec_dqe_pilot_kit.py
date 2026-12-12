import json
import sys
from types import SimpleNamespace

import oncoprecision.cli as cli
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
