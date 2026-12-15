#requires -Version 5.1
<#
.SYNOPSIS
  One-command, fail-closed Mammo-MX workflow for OncoPrecision.

.DESCRIPTION
  Runs tests, acquires the selected Zenodo cohort, creates the local governance
  record when absent, checks the repository DatasetRecord admission gate,
  performs the Mammo-MX source/AIME audit, runs the full AIME intake, verifies
  persisted artifacts, and gates downstream cohort work on full B0-B6 coverage.

  Optional registered BCQE-FCM execution requires an already active, verified
  Experiment Registry run, its exact frozen bundle/split, and evidence JSON.
  The script never fabricates ethics, consent, authorization, de-identification,
  split, endpoint, or experiment evidence.

  Data, logs and run artifacts remain outside the Git checkout.
  Research-only workflow; no clinical use is supported or claimed.
#>
[CmdletBinding()]
param(
    [string]$RepositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path,
    [string]$DataRoot = (Join-Path (Join-Path $env:USERPROFILE "OncoPrecisionData\MammoMX") "pilot\20261215-021118"),
    [ValidateSet("B0", "ALL")][string]$CohortMode = "B0",
    [switch]$ConfirmFullCohort,
    [string]$PythonExecutable = "python",
    [string]$DatasetRecordPath,
    [string]$IdentityKeyEnvironmentVariable = "ONCOPRECISION_IDENTITY_KEY",
    [string]$RunRoot,
    [string]$DatasetRegistryPath,
    [switch]$SkipTests,
    [switch]$RunRegisteredBCQEFCM,
    [string]$TrainingEvidencePath,
    [string]$ExperimentId,
    [string]$ExperimentBundlePath,
    [string]$ExperimentSplitManifestPath,
    [string]$ExperimentRunRoot,
    [string]$ExperimentRegistryPath,
    [string]$ExperimentTrustStorePath,
    [int]$BCQESeed = 20261215,
    [int]$SamplesPerPatient = 64,
    [int]$MaximumFCMIterations = 150,
    [int]$StabilityRepeats = 3,
    [int]$ImageBatchSize = 4,
    [int]$MinimumPatients = 20
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$script:PipelineReport = $null
$script:PipelineReportPath = $null
$script:RunRoot = $null
$script:LogRoot = $null

function Get-FullPath {
    param([Parameter(Mandatory = $true)][string]$Path)
    return [System.IO.Path]::GetFullPath([Environment]::ExpandEnvironmentVariables($Path))
}

function Test-PathInside {
    param([string]$Child, [string]$Parent)
    $childFull = (Get-FullPath $Child).TrimEnd([System.IO.Path]::DirectorySeparatorChar)
    $parentFull = (Get-FullPath $Parent).TrimEnd([System.IO.Path]::DirectorySeparatorChar)
    if ($childFull.Equals($parentFull, [StringComparison]::OrdinalIgnoreCase)) { return $true }
    return $childFull.StartsWith(
        $parentFull + [System.IO.Path]::DirectorySeparatorChar,
        [StringComparison]::OrdinalIgnoreCase
    )
}

function Assert-ExternalPath {
    param([string]$Path, [string]$Name)
    $full = Get-FullPath $Path
    $repo = (Get-FullPath $script:RepositoryRoot).TrimEnd([System.IO.Path]::DirectorySeparatorChar)
    if ($full.Equals($repo, [StringComparison]::OrdinalIgnoreCase) -or
        (Test-PathInside -Child $full -Parent $repo)) {
        throw "$Name must remain outside the Git repository."
    }
    return $full
}

function Write-PipelineReport {
    $json = $script:PipelineReport | ConvertTo-Json -Depth 20
    $encoding = [System.Text.UTF8Encoding]::new($false)
    [System.IO.File]::WriteAllText(
        $script:PipelineReportPath, $json + [Environment]::NewLine, $encoding
    )
}

function Set-Stage {
    param([string]$Name, [string]$Status, [string]$Detail = "")
    $script:PipelineReport["stages"][$Name] = [ordered]@{
        status = $Status
        detail = $Detail
        updated_utc = [DateTime]::UtcNow.ToString("o")
    }
    Write-PipelineReport
}

function Invoke-NativeStage {
    param(
        [string]$Stage,
        [string]$Executable,
        [string[]]$Arguments,
        [int[]]$AllowedExitCodes = @(0)
    )
    $logPath = Join-Path $script:LogRoot ($Stage + ".log")
    Write-Host ""
    Write-Host ("=== " + $Stage + " ===") -ForegroundColor Cyan
    Write-Host ("Log: " + $logPath)
    Push-Location $script:RepositoryRoot
    try {
        $output = & $Executable @Arguments 2>&1
        $exitCode = $LASTEXITCODE
    }
    finally {
        Pop-Location
    }
    $lines = @($output | ForEach-Object { [string]$_ })
    $encoding = [System.Text.UTF8Encoding]::new($false)
    [System.IO.File]::WriteAllText(
        $logPath, (($lines -join [Environment]::NewLine) + [Environment]::NewLine), $encoding
    )
    foreach ($line in $lines) { Write-Host $line }
    if ($AllowedExitCodes -notcontains $exitCode) {
        Set-Stage -Name $Stage -Status "FAILED" -Detail ("Exit code " + $exitCode)
        throw "$Stage failed with exit code $exitCode. See $logPath"
    }
    $status = if ($exitCode -eq 0) { "PASS" } else { "EXPECTED_NONZERO_" + $exitCode }
    Set-Stage -Name $Stage -Status $status -Detail ("Exit code " + $exitCode)
    return $exitCode
}

function Get-DatasetAdmission {
    param([string]$RecordPath)
    $pythonCode = @'
import json, sys
from pathlib import Path
from oncoprecision.governance.contracts import DatasetRecord
record = DatasetRecord.from_dict(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
print(json.dumps({
    "dataset_id": record.dataset_id,
    "admission_status": record.admission_status.value,
    "academic_research_use_gate": record.academic_research_use_gate,
    "validation_status": record.validation_status.value,
    "academic_use": record.academic_use.value,
    "consent_status": record.consent_status.value,
    "ethics_status": record.ethics_status.value,
    "deidentification_status": record.deidentification_status.value
}, sort_keys=True))
'@
    $raw = & $script:PythonExecutable -c $pythonCode $RecordPath 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw ("DatasetRecord validation failed: " + ($raw -join " "))
    }
    return (($raw -join [Environment]::NewLine) | ConvertFrom-Json)
}

function Invoke-MammoMXPipeline {
    try {
        $script:RepositoryRoot = Get-FullPath $RepositoryRoot
        if (-not (Test-Path -LiteralPath $script:RepositoryRoot -PathType Container)) {
            throw "RepositoryRoot does not exist."
        }
        if (-not (Test-Path -LiteralPath (Join-Path $script:RepositoryRoot ".git"))) {
            throw "RepositoryRoot is not a Git checkout."
        }

        $script:DataRoot = Assert-ExternalPath -Path $DataRoot -Name "DataRoot"
        $dicomRoot = Join-Path $script:DataRoot "dicom"
        $acquireScript = Join-Path $script:RepositoryRoot "scripts\acquire_mammo_mx.py"
        $bcqeScript = Join-Path $script:RepositoryRoot "scripts\bcqe_density.py"
        $orchestratorScript = Join-Path $script:RepositoryRoot "scripts\training_orchestrator.py"
        foreach ($requiredFile in @($acquireScript, $bcqeScript, $orchestratorScript)) {
            if (-not (Test-Path -LiteralPath $requiredFile -PathType Leaf)) {
                throw ("Required repository entry point missing: " + $requiredFile)
            }
        }

        if ($CohortMode -eq "ALL" -and -not $ConfirmFullCohort) {
            throw "ALL downloads the 13 B0-B6 archives (about 74.6 GB compressed). Re-run with -ConfirmFullCohort after checking storage."
        }
        if (-not $DatasetRecordPath) {
            $DatasetRecordPath = Join-Path $script:DataRoot "dataset_record.local.json"
        }
        $DatasetRecordPath = Assert-ExternalPath -Path $DatasetRecordPath -Name "DatasetRecordPath"
        if (-not $DatasetRegistryPath) {
            $DatasetRegistryPath = Join-Path $script:DataRoot "dataset-registry.json"
        }
        $DatasetRegistryPath = Assert-ExternalPath -Path $DatasetRegistryPath -Name "DatasetRegistryPath"

        if (-not $RunRoot) {
            $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
            $base = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { $env:USERPROFILE }
            $RunRoot = Join-Path $base ("OncoPrecision\runs\mammo-mx\" + $stamp)
        }
        $script:RunRoot = Assert-ExternalPath -Path $RunRoot -Name "RunRoot"
        if ((Test-PathInside -Child $script:RunRoot -Parent $script:DataRoot) -or
            (Test-PathInside -Child $script:DataRoot -Parent $script:RunRoot)) {
            throw "RunRoot and DataRoot must be separate, non-overlapping trees."
        }
        if (Test-Path -LiteralPath $script:RunRoot) {
            throw "RunRoot already exists. Use a new RunRoot; previous artifacts are never overwritten."
        }

        $script:LogRoot = Join-Path $script:RunRoot "logs"
        $null = New-Item -ItemType Directory -Path $script:LogRoot -Force
        $script:PipelineReportPath = Join-Path $script:RunRoot "pipeline-report.json"
        $script:PipelineReport = [ordered]@{
            schema_version = "1.0"
            workflow = "ONCOPRECISION_MAMMO_MX"
            status = "RUNNING"
            cohort_mode = $CohortMode
            repository_root = $script:RepositoryRoot
            data_root = $script:DataRoot
            run_root = $script:RunRoot
            dataset_record = $DatasetRecordPath
            stages = [ordered]@{}
            created_utc = [DateTime]::UtcNow.ToString("o")
        }
        Write-PipelineReport

        if (-not $SkipTests) {
            Invoke-NativeStage -Stage "tests" -Executable $script:PythonExecutable -Arguments @("-m", "pytest", "-q")
        }
        else {
            Set-Stage -Name "tests" -Status "SKIPPED" -Detail "SkipTests was explicitly requested."
        }

        $acquireArgs = @($acquireScript, "--data-root", $script:DataRoot)
        if ($CohortMode -eq "ALL") {
            $acquireArgs += "--all-cohorts"
        }
        else {
            $acquireArgs += @("--cohorts", "B0")
        }
        Invoke-NativeStage -Stage "acquisition" -Executable $script:PythonExecutable -Arguments $acquireArgs

        $acquisitionManifest = Join-Path $script:DataRoot "mammo_mx_acquisition_manifest.json"
        $metadataPath = Join-Path $script:DataRoot "Metadata.csv"
        if (-not (Test-Path -LiteralPath $acquisitionManifest -PathType Leaf) -or
            -not (Test-Path -LiteralPath $metadataPath -PathType Leaf) -or
            -not (Test-Path -LiteralPath $dicomRoot -PathType Container)) {
            throw "Acquisition did not produce Metadata.csv, acquisition manifest and dicom directory."
        }
        Set-Stage -Name "acquisition_artifacts" -Status "PASS" -Detail "Metadata, source manifest and DICOM directory are present."

        if (-not (Test-Path -LiteralPath $DatasetRecordPath -PathType Leaf)) {
            Invoke-NativeStage -Stage "governance_template" -Executable $script:PythonExecutable -Arguments @(
                $bcqeScript, "create-record-template", "--output", $DatasetRecordPath
            )
        }
        else {
            Set-Stage -Name "governance_template" -Status "EXISTS" -Detail "Existing local DatasetRecord preserved."
        }

        $admission = Get-DatasetAdmission -RecordPath $DatasetRecordPath
        $script:PipelineReport["governance"] = $admission
        Write-PipelineReport
        if ($admission.dataset_id -ne "mammo-mx-17740027") {
            throw "DatasetRecord dataset_id does not match mammo-mx-17740027."
        }
        if ($admission.admission_status -ne "ACCEPTED") {
            Set-Stage -Name "governance_gate" -Status "BLOCKED" -Detail "Admission is not ACCEPTED; no AIME pixel intake or training was run."
            $script:PipelineReport["status"] = "BLOCKED_GOVERNANCE_REVIEW"
            $script:PipelineReport["required_action"] = "Complete and independently verify rights, authorization, ethics/consent and pixel-level de-identification evidence in the local DatasetRecord, then re-run."
            Write-PipelineReport
            Write-Host ""
            Write-Host "Pipeline stopped safely: DatasetRecord is not ACCEPTED." -ForegroundColor Yellow
            Write-Host ("Complete local governance record: " + $DatasetRecordPath)
            Write-Host ("Report: " + $script:PipelineReportPath)
            return 10
        }
        Set-Stage -Name "governance_gate" -Status "PASS" -Detail "Repository DatasetRecord contract returned ACCEPTED."

        $identitySecret = [Environment]::GetEnvironmentVariable($IdentityKeyEnvironmentVariable, "Process")
        if ([string]::IsNullOrWhiteSpace($identitySecret) -or
            [System.Text.Encoding]::UTF8.GetByteCount($identitySecret) -lt 32) {
            Set-Stage -Name "aime_preflight" -Status "BLOCKED" -Detail "Stable identity key environment variable is missing or shorter than 32 UTF-8 bytes."
            $script:PipelineReport["status"] = "BLOCKED_IDENTITY_KEY"
            $script:PipelineReport["required_action"] = "Load the same stable identity key used for patient pseudonymization from a protected local secret store."
            Write-PipelineReport
            Write-Host ("Set " + $IdentityKeyEnvironmentVariable + " from your protected local secret store, then rerun.")
            return 11
        }
        $identitySecret = $null

        # Remove previous source-audit outputs before this run so an error cannot
        # accidentally cause a stale report/manifest to be mistaken for new evidence.
        $sourceAuditPath = Join-Path $script:DataRoot "bcqe_density_audit_report.json"
        $bcqeManifestPath = Join-Path $script:DataRoot "bcqe_density_dataset_manifest.json"
        foreach ($stalePath in @($sourceAuditPath, $bcqeManifestPath)) {
            if (Test-Path -LiteralPath $stalePath) {
                Remove-Item -LiteralPath $stalePath -Force
            }
        }

        # The source-specific audit reconciles source labels, patient tokens, DICOM
        # headers and pixels. Exit 2 is expected for a B0-only PILOT_ONLY audit.
        Invoke-NativeStage -Stage "mammo_mx_aime_source_audit" -Executable $script:PythonExecutable -Arguments @(
            $bcqeScript, "audit", "--data-root", $script:DataRoot,
            "--dataset-record", $DatasetRecordPath,
            "--identity-key-env", $IdentityKeyEnvironmentVariable
        ) -AllowedExitCodes @(0, 2)
        if (-not (Test-Path -LiteralPath $sourceAuditPath -PathType Leaf)) {
            throw "Source audit did not emit bcqe_density_audit_report.json."
        }
        $sourceAudit = Get-Content -LiteralPath $sourceAuditPath -Raw | ConvertFrom-Json
        $script:PipelineReport["source_audit"] = $sourceAudit
        if ($sourceAudit.admission_status -ne "ACCEPTED") {
            throw "The source-specific AIME audit did not confirm dataset admission."
        }
        if (-not (Test-Path -LiteralPath $bcqeManifestPath -PathType Leaf)) {
            throw "Source audit did not emit bcqe_density_dataset_manifest.json."
        }
        Set-Stage -Name "mammo_mx_aime_source_audit" -Status $sourceAudit.status -Detail (
            "Decoded images: " + $sourceAudit.decoded_image_count + "; training eligible: " + $sourceAudit.training_eligible
        )
        Write-PipelineReport

        # Full AIME intake persists pseudonymous identities, QC/provenance,
        # pixel representations, scanner profiles, dossiers and integrity manifests.
        $aimeRunRoot = Join-Path $script:RunRoot "aime-intake"
        Invoke-NativeStage -Stage "aime_full_intake" -Executable $script:PythonExecutable -Arguments @(
            "-m", "oncoprecision", "intake",
            "--input-dir", $dicomRoot,
            "--dataset-record", $DatasetRecordPath,
            "--registry", $DatasetRegistryPath,
            "--output-dir", $aimeRunRoot,
            "--identity-key-env", $IdentityKeyEnvironmentVariable
        )

        $verificationPath = Join-Path $script:RunRoot "aime-verification-report.json"
        Invoke-NativeStage -Stage "aime_verify_run" -Executable $script:PythonExecutable -Arguments @(
            "-m", "oncoprecision", "intake", "verify-run",
            "--run-dir", $aimeRunRoot,
            "--source-dir", $dicomRoot,
            "--output-json", $verificationPath
        )
        $verification = Get-Content -LiteralPath $verificationPath -Raw | ConvertFrom-Json
        $script:PipelineReport["aime_verification"] = $verification
        if ($verification.verification_status -notin @("VERIFIED", "VERIFIED_WITH_WARNINGS")) {
            throw ("AIME run verification returned " + $verification.verification_status)
        }
        Set-Stage -Name "aime_verify_run" -Status $verification.verification_status -Detail "Persisted artifacts and source correspondence were verified."
        Write-PipelineReport

        if ($sourceAudit.training_eligible -eq $true) {
            # Create a candidate split only from the full, admitted source manifest.
            # Registered model execution still consumes the split frozen in its own bundle.
            $candidateSplitPath = Join-Path $script:RunRoot "patient-split-candidate.json"
            Invoke-NativeStage -Stage "patient_splits" -Executable $script:PythonExecutable -Arguments @(
                $bcqeScript, "make-splits",
                "--dataset-manifest", $bcqeManifestPath,
                "--output", $candidateSplitPath,
                "--seed", [string]$BCQESeed
            )
            $script:PipelineReport["candidate_patient_split_manifest"] = $candidateSplitPath
            Set-Stage -Name "patient_splits" -Status "PASS_CANDIDATE_ONLY" -Detail "Created a reproducible patient-grouped candidate split; it is not substituted for a frozen Registry split."
            Write-PipelineReport
        }
        else {
            Set-Stage -Name "patient_splits" -Status "BLOCKED_PARTIAL_COHORT" -Detail "B0-only/partial cohort remains pilot-only. No patient split or cohort training is allowed."
        }

        if ($RunRegisteredBCQEFCM) {
            if ($sourceAudit.training_eligible -ne $true) {
                throw "Registered BCQE-FCM requires a fully admitted B0-B6 cohort."
            }
            foreach ($required in @($TrainingEvidencePath, $ExperimentId, $ExperimentBundlePath,
                                   $ExperimentSplitManifestPath, $ExperimentRunRoot)) {
                if ([string]::IsNullOrWhiteSpace($required)) {
                    throw "RunRegisteredBCQEFCM requires TrainingEvidencePath, ExperimentId, ExperimentBundlePath, ExperimentSplitManifestPath and ExperimentRunRoot."
                }
            }
            foreach ($requiredPath in @($TrainingEvidencePath, $ExperimentBundlePath, $ExperimentSplitManifestPath)) {
                if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
                    throw ("Required frozen experiment input is missing: " + $requiredPath)
                }
            }
            $ExperimentRunRoot = Assert-ExternalPath -Path $ExperimentRunRoot -Name "ExperimentRunRoot"
            if (-not (Test-Path -LiteralPath $ExperimentRunRoot -PathType Container)) {
                throw "ExperimentRunRoot must be an existing active Registry run directory."
            }
            if ((Test-PathInside -Child $ExperimentRunRoot -Parent $script:DataRoot) -or
                (Test-PathInside -Child $ExperimentRunRoot -Parent $script:RepositoryRoot)) {
                throw "ExperimentRunRoot must be outside source data and repository."
            }
            if (-not $ExperimentRegistryPath) {
                $ExperimentRegistryPath = Join-Path $script:DataRoot "experiments.sqlite3"
            }
            $ExperimentRegistryPath = Assert-ExternalPath -Path $ExperimentRegistryPath -Name "ExperimentRegistryPath"
            $fcmOutput = Join-Path $ExperimentRunRoot "bcqe_fcm"
            if (Test-Path -LiteralPath $fcmOutput) {
                throw "BCQE output directory already exists; refusing to overwrite a registered run."
            }

            $trainingArgs = @(
                $orchestratorScript, "run",
                "--task", "bcqe-unsupervised-composition",
                "--dataset", "mammo-mx-17740027",
                "--repo-root", $script:RepositoryRoot,
                "--data-root", $script:DataRoot,
                "--dataset-manifest", $bcqeManifestPath,
                "--dataset-record", $DatasetRecordPath,
                "--split-manifest", $ExperimentSplitManifestPath,
                "--output-dir", $fcmOutput,
                "--evidence", $TrainingEvidencePath,
                "--seed", [string]$BCQESeed,
                "--samples-per-patient", [string]$SamplesPerPatient,
                "--max-iterations", [string]$MaximumFCMIterations,
                "--stability-repeats", [string]$StabilityRepeats,
                "--image-batch-size", [string]$ImageBatchSize,
                "--minimum-patients", [string]$MinimumPatients,
                "--experiment-id", $ExperimentId,
                "--experiment-registry", $ExperimentRegistryPath,
                "--experiment-bundle", $ExperimentBundlePath,
                "--experiment-run-root", $ExperimentRunRoot
            )
            if ($ExperimentTrustStorePath) {
                $trainingArgs += @("--experiment-trust-store", $ExperimentTrustStorePath)
            }
            Invoke-NativeStage -Stage "registered_bcqe_fcm" -Executable $script:PythonExecutable -Arguments $trainingArgs
        }
        else {
            Set-Stage -Name "registered_bcqe_fcm" -Status "NOT_REQUESTED" -Detail "No model execution was started."
        }

        if ($sourceAudit.training_eligible -eq $true -and $RunRegisteredBCQEFCM) {
            $script:PipelineReport["status"] = "COMPLETED_WITH_REGISTERED_BCQE_FCM"
            $script:PipelineReport["model_execution"] = "REGISTERED_BCQE_FCM_COMPLETED"
        }
        elseif ($sourceAudit.training_eligible -eq $true) {
            $script:PipelineReport["status"] = "COMPLETED_FULL_COHORT_READY"
            $script:PipelineReport["model_execution"] = "NOT_REQUESTED"
        }
        else {
            $script:PipelineReport["status"] = "COMPLETED_PILOT_ONLY"
            $script:PipelineReport["model_execution"] = "BLOCKED_PARTIAL_COHORT"
        }
        $script:PipelineReport["completed_utc"] = [DateTime]::UtcNow.ToString("o")
        Write-PipelineReport
        Write-Host ""
        Write-Host "Mammo-MX pipeline completed." -ForegroundColor Green
        Write-Host ("Pipeline report: " + $script:PipelineReportPath)
        Write-Host ("AIME run: " + (Join-Path $script:RunRoot "aime-intake"))
        return 0
    }
    catch {
        $message = $_.Exception.Message
        if ($null -ne $script:PipelineReport) {
            $script:PipelineReport["status"] = "FAILED"
            $script:PipelineReport["failure"] = $message
            $script:PipelineReport["failed_utc"] = [DateTime]::UtcNow.ToString("o")
            try { Write-PipelineReport } catch { }
        }
        Write-Error $message
        if ($script:RunRoot) {
            Write-Host ("Inspect pipeline report/logs: " + $script:RunRoot) -ForegroundColor Yellow
        }
        return 1
    }
}

$script:PythonExecutable = $PythonExecutable
$exitCode = Invoke-MammoMXPipeline
exit $exitCode
