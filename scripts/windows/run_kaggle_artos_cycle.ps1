param(
    [Parameter(Mandatory = $true)]
    [string]$KernelId,
    [Parameter(Mandatory = $true)]
    [string]$GovernanceDataset,
    [Parameter(Mandatory = $true)]
    [string]$StateDataset,
    [Parameter(Mandatory = $true)]
    [string]$KernelDirectory,
    [Parameter(Mandatory = $true)]
    [string]$StateDatasetMetadata,
    [string]$PythonPath = ".\.venv\Scripts\python.exe",
    [string]$Accelerator = "NvidiaTeslaT4",
    [ValidateSet("auto", "cpu", "cuda")][string]$Device = "cuda",
    [string]$WorkDirectory = "$env:LOCALAPPDATA\OncoPrecision\ARTOS\Kaggle",
    [string]$ImportExperimentId,
    [string]$CanonicalRegistry,
    [string]$CanonicalRunRoot,
    [string]$TrustStore,
    [switch]$Bootstrap
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Python = if ([System.IO.Path]::IsPathRooted($PythonPath)) { $PythonPath } else { Join-Path $RepoRoot $PythonPath }
$KernelDir = (Resolve-Path $KernelDirectory).Path
$StateMetadata = (Resolve-Path $StateDatasetMetadata).Path
$WorkRoot = [System.IO.Path]::GetFullPath($WorkDirectory)
New-Item -ItemType Directory -Force -Path $WorkRoot | Out-Null

if (-not (Test-Path $Python -PathType Leaf)) {
    throw "Python not found: $Python"
}

$WorkerArgs = @(
    (Join-Path $RepoRoot "scripts\kaggle\orchestrate.py"),
    "--kernel-id", $KernelId,
    "--governance-dataset", $GovernanceDataset,
    "--state-dataset", $StateDataset,
    "--kernel-directory", $KernelDir,
    "--state-dataset-metadata", $StateMetadata,
    "--work-directory", $WorkRoot,
    "--accelerator", $Accelerator,
    "--device", $Device
)
if ($Bootstrap) { $WorkerArgs += "--bootstrap" }
$ImportValues = @($ImportExperimentId, $CanonicalRegistry, $CanonicalRunRoot)
if (($ImportValues | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }).Count -gt 0) {
    if (($ImportValues | Where-Object { [string]::IsNullOrWhiteSpace($_) }).Count -gt 0) {
        throw "Import requires ImportExperimentId, CanonicalRegistry and CanonicalRunRoot."
    }
    $WorkerArgs += @("--import-experiment-id", $ImportExperimentId, "--canonical-registry", $CanonicalRegistry, "--canonical-run-root", $CanonicalRunRoot)
    if (-not [string]::IsNullOrWhiteSpace($TrustStore)) {
        $WorkerArgs += @("--trust-store", $TrustStore)
    }
}

Push-Location $RepoRoot
try {
    & $Python @WorkerArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Kaggle ARTOS orchestrator exited with code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}
