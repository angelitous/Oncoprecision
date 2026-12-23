from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "windows" / "Run-OncoPrecisionMammoMXRemoteBCQE.ps1"


def test_remote_split_operator_passes_every_aime_audit_sidecar():
    source = SCRIPT.read_text(encoding="utf-8")
    section = source.split("function Invoke-Split", 1)[1].split(
        "function Get-Registry", 1
    )[0]
    for argument in (
        "--acquisition-manifest",
        "--implementation-manifest",
        "--execution-config",
    ):
        assert argument in section
    assert "--audit-output" in section


def test_remote_operator_resumes_only_the_same_active_registry_run():
    source = SCRIPT.read_text(encoding="utf-8")
    section = source.split("function Prepare-Experiment", 1)[1].split(
        "try {", 1
    )[0]
    assert 'last_event_type -eq "RUN_STARTED"' in section
    assert '$entry.run_id -ne "$($script:ExperimentId)-run"' in section
    assert "same active Experiment Registry run" in section
    assert "Automatic campaign resume is not supported" not in section


def test_remote_operator_accepts_the_canonical_registry_success_state():
    source = SCRIPT.read_text(encoding="utf-8")
    assert '("RESULTS_RECORDED","COMPLETED","PASS")' in source
    assert 'last_event_type -ne  "RUN_COMPLETED"' in source
    assert '$entry.results_recorded -ne  $true' in source


def test_remote_operator_defaults_to_the_existing_local_runtime_paths():
    source = SCRIPT.read_text(encoding="utf-8")
    assert 'OncoPrecision\\MammoMXRemote\\governance\\mammo-mx.dataset-record.json' in source
    assert 'OncoPrecision\\MammoMXRemote\\secrets\\mammo-mx-identity-key.bin' in source
    assert 'StateRoot=(Join-Path $env:LOCALAPPDATA "OncoPrecision\\MammoMXRemote")' in source
