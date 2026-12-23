[CmdletBinding()]
param(
    [string]$VenvPath = ".venv",
    [switch]$SkipModelSmokeTests
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$Executable,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$Purpose
    )
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Purpose failed (exit code $LASTEXITCODE)."
    }
}

$repositoryRoot = (& git rev-parse --show-toplevel 2>$null)
if ($LASTEXITCODE -ne 0 -or -not $repositoryRoot) {
    throw "Run this script from inside a cloned OncoPrecision Git repository."
}
$repositoryRoot = (Resolve-Path $repositoryRoot.Trim()).Path
Set-Location $repositoryRoot

if (-not (Test-Path (Join-Path $repositoryRoot "pyproject.toml") -PathType Leaf)) {
    throw "pyproject.toml was not found at the Git repository root."
}

$venvFullPath = if ([System.IO.Path]::IsPathRooted($VenvPath)) {
    [System.IO.Path]::GetFullPath($VenvPath)
} else {
    [System.IO.Path]::GetFullPath((Join-Path $repositoryRoot $VenvPath))
}
try {
    $venvFullPath | ForEach-Object {
        $resolved = [System.IO.Path]::GetFullPath($_)
        if ($resolved.StartsWith($repositoryRoot, [System.StringComparison]::OrdinalIgnoreCase) -eq $false) {
            throw "Virtual environment must be inside the repository to keep its location predictable."
        }
    }
} catch {
    throw
}

$pythonLauncher = Get-Command py -ErrorAction SilentlyContinue
$pythonExecutable = $null
$pythonPrefix = @()

if ($null -ne $pythonLauncher) {
    & $pythonLauncher.Source -3.12 --version *> $null
    if ($LASTEXITCODE -eq 0) {
        $pythonExecutable = $pythonLauncher.Source
        $pythonPrefix = @("-3.12")
    }
}

if ($null -eq $pythonExecutable) {
    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if ($null -eq $pythonCommand) {
        throw "Python 3.12 is required. Install Python 3.12 and retry."
    }
    $pythonExecutable = $pythonCommand.Source
    $versionJson = & $pythonExecutable -c "import json,sys; print(json.dumps(list(sys.version_info[:3])))"
    if ($LASTEXITCODE -ne 0) { throw "Could not identify the selected Python interpreter." }
    $version = ConvertFrom-Json $versionJson
    if ($version[0] -ne 3 -or $version[1] -ne 12) {
        throw "Python 3.12 is required for the reproducible local bootstrap. Found $($version -join '.')."
    }
}

$venvPython = Join-Path $venvFullPath "Scripts\python.exe"
if (-not (Test-Path $venvPython -PathType Leaf)) {
    New-Item -ItemType Directory -Force -Path (Split-Path $venvFullPath -Parent) | Out-Null
    Invoke-Checked -Executable $pythonExecutable -Arguments ($pythonPrefix + @("-m", "venv", $venvFullPath)) -Purpose "Virtual environment creation"
}
if (-not (Test-Path $venvPython -PathType Leaf)) {
    throw "Virtual environment Python executable was not created."
}

Invoke-Checked -Executable $venvPython -Arguments @("-m", "pip", "install", "--upgrade", "pip") -Purpose "pip upgrade"
Invoke-Checked -Executable $venvPython -Arguments @("-m", "pip", "install", "-e", ".[dev]") -Purpose "OncoPrecision development installation"

# Install matched CPU wheels explicitly. This avoids silently selecting a CUDA
# stack on a workstation where no CUDA runtime is provisioned.
Invoke-Checked -Executable $venvPython -Arguments @(
    "-m", "pip", "install",
    "--extra-index-url", "https://download.pytorch.org/whl/cpu",
    "torch>=2.5,<2.6",
    "torchvision>=0.20,<0.21"
) -Purpose "CPU PyTorch and TorchVision installation"

Invoke-Checked -Executable $venvPython -Arguments @("-m", "pip", "check") -Purpose "Dependency consistency check"
Invoke-Checked -Executable $venvPython -Arguments @(
    "-c",
    "import torch, torchvision; assert torch.version.cuda is None; print('torch='+torch.__version__); print('torchvision='+torchvision.__version__)"
) -Purpose "CPU model runtime verification"

$cliNames = @(
    "oncoprecision",
    "oncoprecision-mammo-mx-audit",
    "oncoprecision-mammo-mx-remote-split",
    "oncoprecision-mammo-mx-remote-experiment",
    "oncoprecision-mlle-manifest",
    "oncoprecision-nvce-manifest",
    "oncoprecision-supervisor"
)
foreach ($cli in $cliNames) {
    $cliPath = Join-Path $venvFullPath "Scripts\$cli.exe"
    if (-not (Test-Path $cliPath -PathType Leaf)) {
        throw "Expected installed CLI was not found: $cli"
    }
    Invoke-Checked -Executable $cliPath -Arguments @("--help") -Purpose "$cli CLI smoke test"
}

if (-not $SkipModelSmokeTests) {
    Invoke-Checked -Executable $venvPython -Arguments @(
        "-m", "pytest", "-q", "--strict-config", "--strict-markers",
        "tests/test_bcqe_density.py",
        "tests/test_detection_training.py",
        "tests/test_segmentation.py",
        "tests/test_segmentation_integration.py",
        "tests/test_research_analytics.py",
        "tests/test_mlle_manifest.py"
    ) -Purpose "Synthetic training and analytics smoke tests"
}

$report = [ordered]@{
    status = "BOOTSTRAP_PASS"
    python = (& $venvPython --version 2>&1 | Out-String).Trim()
    torch = (& $venvPython -c "import torch; print(torch.__version__)" 2>&1 | Out-String).Trim()
    torchvision = (& $venvPython -c "import torchvision; print(torchvision.__version__)" 2>&1 | Out-String).Trim()
    compute_target = "CPU"
    cli_count = $cliNames.Count
    model_smoke_tests = (-not $SkipModelSmokeTests)
    real_dataset_accessed = $false
    real_training_started = $false
    clinical_use_authorized = $false
}
$report | ConvertTo-Json -Depth 4
