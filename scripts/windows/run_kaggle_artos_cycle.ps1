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
    [string]$WorkDirectory = "$env:LOCALAPPDATA\OncoPrecision\ARTOS\Kaggle",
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
    "--work-directory", $WorkRoot
)
if ($Bootstrap) { $WorkerArgs += "--bootstrap" }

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
