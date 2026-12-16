from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINT = ROOT / "scripts" / "windows" / "Start-OncoPrecision.ps1"
EXAMPLE_CONFIG = ROOT / "examples" / "mammo-mx-cohort-run.config.example.json"


def test_mammo_mx_run_example_uses_canonical_task_and_dataset_ids() -> None:
    config = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    assert config["task"] == "bcqe-unsupervised-composition"
    assert config["dataset"] == "mammo-mx-17740027"
    assert config["experiment_id"]
    assert config["experiment_bundle"]
    assert config["experiment_run_root"]


def test_windows_entrypoint_delegates_to_existing_runtime_owners() -> None:
    content = ENTRYPOINT.read_text(encoding="utf-8")
    assert "scripts\\training_orchestrator.py" in content
    assert "oncoprecision.datasets.streaming_cli" in content
    assert "Install-OncoPrecisionAutonomousWorker.ps1" in content
    assert "ONCOPRECISION_IDENTITY_KEY" in content
    assert "bcqe-unsupervised-composition" in content
    assert "mammo-mx-17740027" in content


def test_windows_entrypoint_exposes_metadata_only_acquisition() -> None:
    content = ENTRYPOINT.read_text(encoding="utf-8")
    assert '"AcquireMetadata"' in content
    assert '"scripts/acquire_mammo_mx.py"' in content
    assert '"--metadata-only"' in content


def test_windows_entrypoint_exposes_fail_closed_admission_preparation() -> None:
    content = ENTRYPOINT.read_text(encoding="utf-8")
    assert '"PrepareAdmission"' in content
    assert '"scripts/prepare_mammo_mx_admission.py"' in content
    assert '"--data-root"' in content


def test_example_config_does_not_embed_credentials_or_identity_key() -> None:
    config = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    forbidden = {"password", "token", "api_key", "secret", "identity_key", "oncoPrecision_identity_key"}
    assert forbidden.isdisjoint({key.lower() for key in config})


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell parser validation runs on Windows CI.")
def test_windows_entrypoint_parses_with_windows_powershell() -> None:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        pytest.skip("Windows PowerShell is unavailable on this runner.")

    env = os.environ.copy()
    env["ONCOPRECISION_TEST_SCRIPT_PATH"] = str(ENTRYPOINT)
    command = (
        "$tokens=$null; $errors=$null; "
        "[System.Management.Automation.Language.Parser]::ParseFile("
        "$env:ONCOPRECISION_TEST_SCRIPT_PATH,[ref]$tokens,[ref]$errors) | Out-Null; "
        "if ($errors.Count -gt 0) { $errors | ForEach-Object { Write-Error $_ }; exit 1 }"
    )
    result = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", command],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell parser validation runs on Windows CI.")
@pytest.mark.parametrize(
    "relative_script",
    [
        "scripts/windows/Run-MammoMxSecureDerivation.ps1",
        "scripts/windows/Publish-MammoMxPixelReview.ps1",
        "scripts/windows/Run-MammoMxCodedContextAudit.ps1",
    ],
)
def test_aime_windows_scripts_parse_with_windows_powershell(relative_script: str) -> None:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        pytest.skip("Windows PowerShell is unavailable on this runner.")

    script_path = ROOT / relative_script
    assert script_path.is_file()

    env = os.environ.copy()
    env["ONCOPRECISION_TEST_SCRIPT_PATH"] = str(script_path)
    command = (
        "$tokens=$null; $errors=$null; "
        "[System.Management.Automation.Language.Parser]::ParseFile("
        "$env:ONCOPRECISION_TEST_SCRIPT_PATH,[ref]$tokens,[ref]$errors) | Out-Null; "
        "if ($errors.Count -gt 0) { $errors | ForEach-Object { Write-Error $_ }; exit 1 }"
    )
    result = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", command],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr

def test_aime_secure_derivation_runner_auto_acquires_only_b0_when_missing() -> None:
    runner = (ROOT / "scripts" / "windows" / "Run-MammoMxSecureDerivation.ps1").read_text(
        encoding="utf-8"
    )
    assert "scripts\\acquire_mammo_mx.py" in runner
    assert '"--cohorts", "B0"' in runner
    assert "$NeedsB0Acquisition" in runner
    assert "B0_SOURCE_MISSING" in runner
    assert "EXPLICIT_METADATA_CSV_MISSING" in runner
    assert "MAMMO_MX_B0_ACQUISITION_FAILED" in runner




def test_windows_entrypoint_exposes_sequential_dataset_campaign_actions() -> None:
    content = ENTRYPOINT.read_text(encoding="utf-8")
    assert '"PlanDatasetCampaign"' in content
    assert '"RunDatasetCampaign"' in content
    assert 'Join-Path $root "scripts\\dataset_campaign.py"' in content
    assert '"plan"' in content
    assert '"run"' in content
    assert '"--config"' in content
    assert '"--output-json"' in content


def test_windows_campaign_config_must_remain_outside_repository() -> None:
    content = ENTRYPOINT.read_text(encoding="utf-8")
    assert 'Assert-PrivateConfigPath -Path $DatasetCampaignConfigPath' in content
    assert '$DatasetCampaignConfigPath' in content
    assert 'DatasetCampaignConfigPath' in content


def test_windows_campaign_requires_explicit_exploratory_opt_in() -> None:
    content = ENTRYPOINT.read_text(encoding="utf-8")
    assert '[switch]$AllowExploratory' in content
    assert 'if ($AllowExploratory)' in content
    assert '$arguments += "--allow-exploratory"' in content


def test_mammo_mx_density_evidence_template_is_fail_closed() -> None:
    template = ROOT / "examples" / "mammo-mx-density-evidence.example.json"
    evidence = json.loads(template.read_text(encoding="utf-8"))
    assert set(evidence) == {
        "source_integrity_verified",
        "rights_and_license_reviewed",
        "local_authorization_approved",
        "privacy_and_deidentification_reviewed",
        "patient_linkage_verified",
        "density_label_semantics_verified",
        "patient_grouped_partition_verified",
    }
    assert all(value is False for value in evidence.values())


def test_windows_entrypoint_exposes_governed_mammo_mx_density_path() -> None:
    content = ENTRYPOINT.read_text(encoding="utf-8")
    for action in (
        "PrepareMammoMXDensity",
        "AcquireMammoMXFullCohort",
        "AuditMammoMXDensity",
        "SplitMammoMXDensity",
        "TrainMammoMXDensity",
    ):
        assert f'"{action}"' in content
    assert '[switch]$ConfirmFullCohortDownload' in content
    assert 'if (-not $ConfirmFullCohortDownload)' in content
    assert '"--all-cohorts"' in content
    assert '"scripts/bcqe_density.py", "audit"' in content
    assert '"scripts/bcqe_density.py", "make-splits"' in content
    assert '"scripts/training_orchestrator.py", "run"' in content
    assert '"bcqe-reader-density-agreement"' in content
    assert '"ONCOPRECISION_IDENTITY_KEY"' in content
