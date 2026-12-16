[CmdletBinding()]
param(
    [ValidateSet(
        "Setup",
        "Status",
        "AcquireMetadata",
        "PrepareAdmission",
        "Check",
        "Catalog",
        "QueueStatus",
        "StorageReport",
        "WorkerOnce",
        "WorkerForeground",
        "InstallWorkerTask",
        "StopWorkerTask",
        "RunMammoMX",
        "PlanDatasetCampaign",
        "RunDatasetCampaign"
    )]
    [string]$Action = "Setup",

    [string]$RepositoryRoot,
    [string]$DataRoot,
    [string]$WorkerConfigPath,
    [string]$MammoMxRunConfigPath,
    [string]$DatasetCampaignConfigPath,
    [string]$TaskName = "OncoPrecision-Autonomous-Image-Worker",

    [switch]$AllowExploratory,
    [switch]$WithRemoteData,
    [switch]$WithDetection,
    [switch]$WithTraining
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

function Write-Section {
    param([string]$Message)
    Write-Host ""
    Write-Host "=== $Message ===" -ForegroundColor Cyan
}

function Resolve-RepositoryRoot {
    param([string]$RequestedRoot)

    if ([string]::IsNullOrWhiteSpace($RequestedRoot)) {
        $RequestedRoot = Join-Path $PSScriptRoot "..\.."
    }

    $root = (Resolve-Path -LiteralPath $RequestedRoot).Path
    if (-not (Test-Path -LiteralPath (Join-Path $root "pyproject.toml"))) {
        throw "RepositoryRoot does not contain pyproject.toml: $root"
    }
    return $root
}

function Assert-PrivateConfigPath {
    param(
        [string]$Path,
        [string]$Label,
        [string]$Root
    )

    if ([string]::IsNullOrWhiteSpace($Path)) {
        throw "$Label is required for this action."
    }

    $resolved = (Resolve-Path -LiteralPath $Path).Path
    $rootPrefix = [System.IO.Path]::GetFullPath($Root).TrimEnd('\') + '\'
    $candidate = [System.IO.Path]::GetFullPath($resolved)
    if ($candidate.StartsWith($rootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "$Label must be outside the Git repository. Keep private paths and governance configuration outside Git."
    }
    return $candidate
}

function Get-VenvPython {
    param([string]$Root)

    $python = Join-Path $Root ".venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $python) {
        return $python
    }

    if (Test-Path -LiteralPath (Join-Path $Root ".venv")) {
        throw "The existing .venv directory has no Scripts\python.exe. It was preserved; refusing to replace it automatically."
    }

    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if (-not $launcher) {
        throw "Python launcher 'py' was not found. Install Python 3.11+ and enable the launcher."
    }

    & $launcher.Source -3.11 -m venv (Join-Path $Root ".venv")
    if ($LASTEXITCODE -ne 0) {
        throw "Could not create .venv with Python 3.11."
    }
    if (-not (Test-Path -LiteralPath $python)) {
        throw "Python virtual environment creation did not produce .venv\Scripts\python.exe."
    }
    return $python
}

function Invoke-Python {
    param(
        [string]$Python,
        [string[]]$Arguments
    )

    & $Python @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Python command failed with exit code ${LASTEXITCODE}: $($Arguments -join ' ')"
    }
}

function Get-PythonVersion {
    param([string]$Python)

    $output = & $Python -c "import sys; print('%d.%d' % sys.version_info[:2])"
    if ($LASTEXITCODE -ne 0) {
        throw "The repository virtual environment Python could not start."
    }
    return [version]$output.Trim()
}

function Read-JsonConfig {
    param(
        [string]$Path,
        [string]$Label
    )

    try {
        $raw = Get-Content -LiteralPath $Path -Raw -Encoding UTF8
        $value = $raw | ConvertFrom-Json
    }
    catch {
        throw "$Label is not valid JSON: $($_.Exception.Message)"
    }
    if ($null -eq $value -or $value -isnot [pscustomobject]) {
        throw "$Label must contain a JSON object."
    }
    return $value
}

function Invoke-StreamingCommand {
    param(
        [string]$Python,
        [string]$Command,
        [string]$Config
    )

    Invoke-Python -Python $Python -Arguments @(
        "-m", "oncoprecision.datasets.streaming_cli",
        $Command, "--config", $Config
    )
}

function Invoke-MammoMxCohort {
    param(
        [string]$Python,
        [string]$Root,
        [string]$ConfigPath
    )

    $configFullPath = Assert-PrivateConfigPath -Path $ConfigPath -Label "MammoMxRunConfigPath" -Root $Root
    $config = Read-JsonConfig -Path $configFullPath -Label "Mammo-MX cohort run configuration"

    $required = @(
        "task", "dataset", "data_root", "dataset_manifest", "dataset_record",
        "output_dir", "evidence", "experiment_id", "experiment_registry",
        "experiment_bundle", "experiment_run_root"
    )
    foreach ($key in $required) {
        $property = $config.PSObject.Properties[$key]
        if ($null -eq $property -or [string]::IsNullOrWhiteSpace([string]$property.Value)) {
            throw "Mammo-MX configuration is missing required field '$key'."
        }
    }

    if ($config.task -ne "bcqe-unsupervised-composition") {
        throw "This action is restricted to the existing BCQE unsupervised-composition adapter."
    }
    if ($config.dataset -ne "mammo-mx-17740027") {
        throw "This action is restricted to the canonical dataset ID mammo-mx-17740027."
    }
    if ([string]::IsNullOrWhiteSpace($env:ONCOPRECISION_IDENTITY_KEY)) {
        throw "ONCOPRECISION_IDENTITY_KEY is not set in this process. Load the same local identity key used by AIME intake; its value is never written to the config or logs."
    }

    foreach ($pathKey in @("data_root", "dataset_manifest", "dataset_record", "evidence", "experiment_registry", "experiment_bundle", "experiment_run_root")) {
        $candidatePath = [string]$config.$pathKey
        if ($pathKey -eq "experiment_bundle" -and -not [System.IO.Path]::IsPathRooted($candidatePath)) {
            $candidatePath = Join-Path $Root $candidatePath
        }
        if (-not (Test-Path -LiteralPath $candidatePath)) {
            throw "Configured path '$pathKey' does not exist: $candidatePath"
        }
    }

    $arguments = @(
        (Join-Path $Root "scripts\training_orchestrator.py"),
        "run",
        "--task", [string]$config.task,
        "--dataset", [string]$config.dataset,
        "--repo-root", $Root,
        "--data-root", [string]$config.data_root,
        "--dataset-manifest", [string]$config.dataset_manifest,
        "--dataset-record", [string]$config.dataset_record,
        "--output-dir", [string]$config.output_dir,
        "--evidence", [string]$config.evidence,
        "--experiment-id", [string]$config.experiment_id,
        "--experiment-registry", [string]$config.experiment_registry,
        "--experiment-bundle", [string]$config.experiment_bundle,
        "--experiment-run-root", [string]$config.experiment_run_root
    )

    $optionalArguments = @{
        "split_manifest" = "--split-manifest"
        "protocol" = "--protocol"
        "device" = "--device"
        "experiment_trust_store" = "--experiment-trust-store"
        "seed" = "--seed"
        "image_size" = "--image-size"
        "batch_size" = "--batch-size"
        "max_epochs" = "--max-epochs"
        "patience" = "--patience"
        "learning_rate" = "--learning-rate"
        "weight_decay" = "--weight-decay"
        "label_smoothing" = "--label-smoothing"
        "bootstrap_draws" = "--bootstrap-draws"
        "samples_per_patient" = "--samples-per-patient"
        "max_iterations" = "--max-iterations"
        "stability_repeats" = "--stability-repeats"
        "map_images_per_split" = "--map-images-per-split"
        "map_side" = "--map-side"
        "minimum_patients" = "--minimum-patients"
        "inference_batch_pixels" = "--inference-batch-pixels"
        "image_batch_size" = "--image-batch-size"
        "uncertain_threshold" = "--uncertain-threshold"
        "resource_cache_dir" = "--resource-cache-dir"
        "resource_cache_max_gb" = "--resource-cache-max-gb"
        "minimum_free_gb" = "--minimum-free-gb"
        "max_run_artifact_gb" = "--max-run-artifact-gb"
    }

    foreach ($key in $optionalArguments.Keys) {
        $property = $config.PSObject.Properties[$key]
        if ($null -ne $property -and $null -ne $property.Value) {
            $arguments += @($optionalArguments[$key], [string]$property.Value)
        }
    }

    Write-Section "RUNNING REGISTERED MAMMO-MX BCQE COHORT"
    Write-Host "Dataset ID : $($config.dataset)"
    Write-Host "Task       : $($config.task)"
    Write-Host "Experiment : $($config.experiment_id)"
    Write-Host "The existing training orchestrator and Experiment Registry remain authoritative."
    Invoke-Python -Python $Python -Arguments $arguments
}

$root = Resolve-RepositoryRoot -RequestedRoot $RepositoryRoot
$pythonPath = Join-Path $root ".venv\Scripts\python.exe"
$workerExe = Join-Path $root ".venv\Scripts\oncoprecision-streaming.exe"
$installer = Join-Path $root "scripts\windows\Install-OncoPrecisionAutonomousWorker.ps1"

switch ($Action) {
    "Status" {
        Write-Section "ONCOPRECISION LOCAL RUNTIME STATUS"
        $git = Get-Command git -ErrorAction SilentlyContinue
        if ($git) {
            $branch = & git -C $root branch --show-current
            $head = & git -C $root rev-parse HEAD
            $status = & git -C $root status --short
            Write-Host "Branch : $branch"
            Write-Host "HEAD   : $head"
            Write-Host "Git    : $(if ([string]::IsNullOrWhiteSpace($status)) { 'CLEAN' } else { 'HAS_LOCAL_CHANGES' })"
        }
        if (Test-Path -LiteralPath $pythonPath) {
            & $pythonPath --version
        }
        else {
            Write-Host "Python : repository .venv not initialized"
        }
        Write-Host "Worker CLI : $(Test-Path -LiteralPath $workerExe)"
        Write-Host "Worker installer : $(Test-Path -LiteralPath $installer)"
        exit 0
    }

    "Setup" {
        Write-Section "PREPARING EXISTING ONCOPRECISION ENVIRONMENT"
        $python = Get-VenvPython -Root $root
        $version = Get-PythonVersion -Python $python
        if ($version -lt [version]"3.11") {
            throw "OncoPrecision requires Python 3.11 or newer; found $version."
        }

        $extras = @("dev")
        if ($WithRemoteData) { $extras += "remote-data" }
        if ($WithTraining) { $extras += "training" }
        if ($WithDetection) {
            if ($version -gt [version]"3.12") {
                throw "The pinned detection extra requires a Python 3.11/3.12 environment (Torch/TorchVision <2.6). Existing .venv is $version; it was not replaced."
            }
            $extras += "detection"
        }

        $installTarget = "$root[$($extras -join ',')]"
        Invoke-Python -Python $python -Arguments @("-m", "pip", "install", "-e", $installTarget)
        Invoke-Python -Python $python -Arguments @("-m", "pip", "check")
        Invoke-Python -Python $python -Arguments @("-m", "oncoprecision", "--version")
        Invoke-Python -Python $python -Arguments @(
            "scripts/training_orchestrator.py", "catalog", "--repo-root", $root
        )
        Write-Host ""
        Write-Host "SETUP COMPLETE. No dataset was downloaded and no training was started." -ForegroundColor Green
        Write-Host "Next: .\scripts\windows\Start-OncoPrecision.ps1 -Action Check"
        exit 0
    }

    "Check" {
        Write-Section "VALIDATING INSTALLED RUNTIME"
        if (-not (Test-Path -LiteralPath $pythonPath)) {
            throw "Repository .venv is missing. Run this script with -Action Setup."
        }
        $python = $pythonPath
        $version = Get-PythonVersion -Python $python
        if ($version -lt [version]"3.11") {
            throw "OncoPrecision requires Python 3.11 or newer; found $version."
        }
        Invoke-Python -Python $python -Arguments @("-m", "pip", "check")
        Invoke-Python -Python $python -Arguments @(
            "-c",
            "import numpy, scipy, pydicom, cryptography, jsonschema, oncoprecision; print('CORE_IMPORTS=PASS'); print('ONCOPRECISION_VERSION=' + oncoprecision.__version__)"
        )
        Invoke-Python -Python $python -Arguments @("-m", "oncoprecision", "--version")
        Invoke-Python -Python $python -Arguments @(
            "scripts/training_orchestrator.py", "catalog", "--repo-root", $root
        )
        Write-Host ""
        Write-Host "RUNTIME CHECK PASSED." -ForegroundColor Green
        exit 0
    }

    "AcquireMetadata" {
        if (-not (Test-Path -LiteralPath $pythonPath)) {
            throw "Repository .venv is missing. Run -Action Setup first."
        }
        if ([string]::IsNullOrWhiteSpace($DataRoot)) {
            $DataRoot = Join-Path $env:LOCALAPPDATA "OncoPrecision\datasets\mammo_mx\17740027"
        }
        $DataRoot = [System.IO.Path]::GetFullPath($DataRoot)
        Write-Section "ACQUIRING VERIFIED MAMMO-MX METADATA ONLY"
        Write-Host "Destination : $DataRoot"
        Write-Host "Payload     : Metadata.csv only; no ZIP archives or DICOM files."
        Invoke-Python -Python $pythonPath -Arguments @(
            "scripts/acquire_mammo_mx.py",
            "--metadata-only",
            "--data-root", $DataRoot
        )
        exit 0
    }

    "PrepareAdmission" {
        if (-not (Test-Path -LiteralPath $pythonPath)) {
            throw "Repository .venv is missing. Run -Action Setup first."
        }
        if ([string]::IsNullOrWhiteSpace($DataRoot)) {
            $DataRoot = Join-Path $env:LOCALAPPDATA "OncoPrecision\datasets\mammo_mx\17740027"
        }
        $DataRoot = [System.IO.Path]::GetFullPath($DataRoot)
        Write-Section "PREPARING FAIL-CLOSED AIME DATASET RECORD"
        Write-Host "Source : verified metadata-only acquisition"
        Write-Host "Output : $DataRoot\dataset_record.local.json"
        Invoke-Python -Python $pythonPath -Arguments @(
            "scripts/prepare_mammo_mx_admission.py",
            "--data-root", $DataRoot
        )
        exit 0
    }

    "Catalog" {
        if (-not (Test-Path -LiteralPath $pythonPath)) {
            throw "Repository .venv is missing. Run -Action Setup first."
        }
        Invoke-Python -Python $pythonPath -Arguments @(
            "scripts/training_orchestrator.py", "catalog", "--repo-root", $root
        )
        exit 0
    }

    "PlanDatasetCampaign" {
        if (-not (Test-Path -LiteralPath $pythonPath)) {
            throw "Repository .venv is missing. Run -Action Setup first."
        }
        $config = Assert-PrivateConfigPath -Path $DatasetCampaignConfigPath -Label "DatasetCampaignConfigPath" -Root $root
        $report = "$config.plan.json"
        Write-Section "PLANNING ALL DATASET-SPECIFIC TASKS"
        $campaignScript = Join-Path $root "scripts\dataset_campaign.py"
        Invoke-Python -Python $pythonPath -Arguments @(
            $campaignScript, "plan",
            "--config", $config,
            "--repo-root", $root,
            "--output-json", $report
        )
        exit 0
    }

    "RunDatasetCampaign" {
        if (-not (Test-Path -LiteralPath $pythonPath)) {
            throw "Repository .venv is missing. Run -Action Setup first."
        }
        $config = Assert-PrivateConfigPath -Path $DatasetCampaignConfigPath -Label "DatasetCampaignConfigPath" -Root $root
        $report = "$config.run.json"
        $campaignScript = Join-Path $root "scripts\dataset_campaign.py"
        $arguments = @(
            $campaignScript, "run",
            "--config", $config,
            "--repo-root", $root,
            "--output-json", $report
        )
        if ($AllowExploratory) {
            $arguments += "--allow-exploratory"
        }
        Write-Section "RUNNING ELIGIBLE DATASET TASKS SEQUENTIALLY"
        Write-Host "Existing task-specific trainers and Experiment Registry remain authoritative."
        Invoke-Python -Python $pythonPath -Arguments $arguments
        Write-Host "Campaign execution finished. Inspect the per-dataset blocker/result report." -ForegroundColor Green
        exit 0
    }

    { $_ -in @("QueueStatus", "StorageReport", "WorkerOnce", "WorkerForeground", "InstallWorkerTask") } {
        $config = Assert-PrivateConfigPath -Path $WorkerConfigPath -Label "WorkerConfigPath" -Root $root
        if (-not (Test-Path -LiteralPath $pythonPath)) {
            throw "Repository .venv is missing. Run -Action Setup first."
        }
        if (-not (Test-Path -LiteralPath $workerExe) -and $Action -eq "InstallWorkerTask") {
            throw "The streaming console entrypoint is missing. Run -Action Setup first."
        }

        switch ($Action) {
            "QueueStatus" {
                Invoke-StreamingCommand -Python $pythonPath -Command "queue-status" -Config $config
            }
            "StorageReport" {
                Invoke-StreamingCommand -Python $pythonPath -Command "storage-report" -Config $config
            }
            "WorkerOnce" {
                Invoke-Python -Python $pythonPath -Arguments @(
                    "-m", "oncoprecision.datasets.streaming_cli",
                    "worker", "--config", $config, "--once"
                )
            }
            "WorkerForeground" {
                Invoke-Python -Python $pythonPath -Arguments @(
                    "-m", "oncoprecision.datasets.streaming_cli",
                    "worker", "--config", $config, "--poll-seconds", "30"
                )
            }
            "InstallWorkerTask" {
                if (-not (Test-Path -LiteralPath $installer)) {
                    throw "Existing worker Task Scheduler installer was not found."
                }
                & $installer -RepositoryRoot $root -WorkerConfigPath $config -TaskName $TaskName -SkipInstall
            }
        }
        exit 0
    }

    "StopWorkerTask" {
        $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        if ($null -eq $task) {
            Write-Host "Scheduled task not found: $TaskName"
            exit 0
        }
        Stop-ScheduledTask -TaskName $TaskName
        Write-Host "Stopped scheduled task: $TaskName"
        exit 0
    }

    "RunMammoMX" {
        if (-not (Test-Path -LiteralPath $pythonPath)) {
            throw "Repository .venv is missing. Run -Action Setup first."
        }
        Invoke-MammoMxCohort -Python $pythonPath -Root $root -ConfigPath $MammoMxRunConfigPath
        exit 0
    }
}

throw "Unsupported action: $Action"
