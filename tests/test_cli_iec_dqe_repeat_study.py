from dataclasses import asdict
import hashlib
import json
import sys

from oncoprecision.cli import main
from tests.test_phantom_iec_empirical_uncertainty import make_blocks, make_config
from tests.test_phantom_iec_empirical_uncertainty_io import make_manifest


def test_cli_plans_primary_correlation_sample_size_and_writes_json(
    tmp_path,
    monkeypatch,
    capsys,
):
    output_path = tmp_path / "nested" / "study_design.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "plan-iec-dqe-repeat-study",
            "--study-id",
            "primary-condition",
            "--target-correlation-half-width",
            "0.20",
            "--confidence-level",
            "0.95",
            "--curve-count",
            "1",
            "--frequency-bins-per-curve",
            "1",
            "--output-json",
            str(output_path),
        ],
    )

    exit_code = main()
    stdout = capsys.readouterr().out
    payload = json.loads(output_path.read_text(encoding="utf-8"))

    assert exit_code == 0
    assert payload["estimable"] is True
    assert payload["planned_independent_blocks"] > 5
    assert payload["number_of_pairwise_comparisons"] == 6
    assert output_path.read_text(encoding="utf-8").endswith("\n")
    assert str(tmp_path) not in stdout


def test_cli_rejects_underpowered_full_family_when_maximum_is_too_small(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "plan-iec-dqe-repeat-study",
            "--study-id",
            "full-family",
            "--target-correlation-half-width",
            "0.10",
            "--curve-count",
            "14",
            "--frequency-bins-per-curve",
            "128",
            "--maximum-blocks",
            "100",
        ],
    )

    assert main() == 2


def test_cli_analyzes_manifest_and_writes_provenance_linked_result(
    tmp_path,
    monkeypatch,
    capsys,
):
    manifest = make_manifest()
    manifest_path = tmp_path / "input" / "study.json"
    manifest_path.parent.mkdir()
    manifest_path.write_text(json.dumps(manifest, allow_nan=False), encoding="utf-8")
    output_dir = tmp_path / "output"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "analyze-iec-dqe-repeat-study",
            "--manifest",
            str(manifest_path),
            "--output-dir",
            str(output_dir),
        ],
    )

    exit_code = main()
    stdout = capsys.readouterr().out
    artifact = output_dir / "iec_dqe_empirical_uncertainty.json"
    payload = json.loads(artifact.read_text(encoding="utf-8"))

    assert exit_code == 0
    assert payload["schema_version"] == 1
    assert payload["input_manifest_sha256"] == hashlib.sha256(
        manifest_path.read_bytes()
    ).hexdigest()
    assert payload["analysis"]["independent_block_count"] == 5
    assert len(payload["analysis"]["curves"]) == 14
    assert str(tmp_path) not in stdout
    assert str(tmp_path) not in artifact.read_text(encoding="utf-8")
    assert artifact.read_text(encoding="utf-8").endswith("\n")
