[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ConfigPath,

    [string]$PythonLauncher = "py",

    [string]$VenvPath = (Join-Path $env:LOCALAPPDATA "OncoPrecision\venvs\py312"),

    [string]$ReportDirectory = (Join-Path $env:LOCALAPPDATA "OncoPrecision\campaign-reports"),

    [switch]$NoInstall,

    [switch]$PreflightOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$Executable,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$FailureMessage
    )

    $output = & $Executable @Arguments 2>&1
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        $detail = ($output | Out-String).Trim()
        throw "$FailureMessage (exit=$code). $detail"
    }
    return ,$output
}

function Invoke-Captured {
    param(
        [Parameter(Mandatory = $true)][string]$Executable,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )
    $output = & $Executable @Arguments 2>&1
    $code = $LASTEXITCODE
    return @{
        Output = @($output)
        ExitCode = $code
    }
}

function Write-CommandReport {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][object[]]$Output
    )
    $raw = [string]::Join([Environment]::NewLine, @($Output | ForEach-Object { "$_" }))
    $raw | Set-Content -LiteralPath $Path -Encoding UTF8
    try {
        return ($raw | ConvertFrom-Json -ErrorAction Stop)
    }
    catch {
        throw "The OncoPrecision command did not return valid JSON. Report: $Path"
    }
}

$repositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$configResolved = (Resolve-Path -LiteralPath $ConfigPath).Path
if (-not (Test-Path -LiteralPath $configResolved -PathType Leaf)) {
    throw "Configuration file not found: $configResolved"
}
if ($configResolved.StartsWith(($repositoryRoot.TrimEnd([char]92) + [IO.Path]::DirectorySeparatorChar), [StringComparison]::OrdinalIgnoreCase)) {
    throw "Keep the local supervisor configuration outside the Git repository."
}

$configuration = Get-Content -LiteralPath $configResolved -Raw | ConvertFrom-Json
if ($configuration.schema_version -ne "1.0" -or -not $configuration.datasets) {
    throw "Supervisor configuration is incomplete or has an unsupported schema version."
}

New-Item -ItemType Directory -Force -Path $ReportDirectory | Out-Null
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $VenvPath) | Out-Null
$stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
$preflightReport = Join-Path $ReportDirectory "oncoprecision-preflight-$stamp.json"
$runReport = Join-Path $ReportDirectory "oncoprecision-campaign-$stamp.json"
$ledgerReport = Join-Path $ReportDirectory "oncoprecision-ledger-$stamp.json"

if (-not (Test-Path -LiteralPath $VenvPath -PathType Container)) {
    if ($PythonLauncher -eq "py" -or (Split-Path $PythonLauncher -Leaf) -eq "py.exe") {
        Invoke-Checked -Executable $PythonLauncher -Arguments @("-3.12", "-m", "venv", $VenvPath) -FailureMessage "Unable to create the Python 3.12 environment" | Out-Null
    }
    else {
        Invoke-Checked -Executable $PythonLauncher -Arguments @("-m", "venv", $VenvPath) -FailureMessage "Unable to create the Python environment" | Out-Null
    }
}

$python = Join-Path $VenvPath "Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Virtual-environment Python was not found: $python"
}

$pythonVersion = & $python --version 2>&1
if ($LASTEXITCODE -ne 0 -or "$pythonVersion" -notmatch "Python 3\.12\.") {
    throw "OncoPrecision training launcher requires Python 3.12; found: $pythonVersion"
}

if (-not $NoInstall) {
    Invoke-Checked -Executable $python -Arguments @("-m", "pip", "install", "--upgrade", "pip") -FailureMessage "pip upgrade failed" | Out-Null
    Invoke-Checked -Executable $python -Arguments @("-m", "pip", "install", "-e", ($repositoryRoot + "[dev,training,detection]")) -FailureMessage "OncoPrecision training dependencies failed to install" | Out-Null
    Invoke-Checked -Executable $python -Arguments @("-m", "pip", "check") -FailureMessage "Python dependency consistency check failed" | Out-Null
}

$previousPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = Join-Path $repositoryRoot "src"
Push-Location $repositoryRoot
try {
    $preflightCapture = Invoke-Captured -Executable $python -Arguments @("-m", "oncoprecision.training.supervisor", "preflight", "--config", $configResolved)
    $preflight = Write-CommandReport -Path $preflightReport -Output $preflightCapture.Output
    if ($preflightCapture.ExitCode -ne 0 -or $preflight.status -ne "PREFLIGHT_PASS") {
        throw "Supervisor preflight returned $($preflight.status) (exit=$($preflightCapture.ExitCode)). See $preflightReport"
    }

    if ($PreflightOnly) {
        [pscustomobject]@{
            status = "PREFLIGHT_PASS"
            preflight_report = $preflightReport
            training_started = $false
            network_access = "NOT_USED_BY_LOCAL_PREFLIGHT"
            full_archive_downloaded = $false
        } | ConvertTo-Json -Depth 8
        return
    }

    $runCapture = Invoke-Captured -Executable $python -Arguments @("-m", "oncoprecision.training.supervisor", "run", "--config", $configResolved, "--once")
    $run = Write-CommandReport -Path $runReport -Output $runCapture.Output
    if ($runCapture.ExitCode -ne 0) {
        throw "Local research campaign command failed (exit=$($runCapture.ExitCode)). See $runReport"
    }
    $campaigns = @($run.last_cycle.campaigns)
    if ($campaigns.Count -eq 0) {
        throw "Supervisor returned no campaign records. See $runReport"
    }

    $ledgerCapture = Invoke-Captured -Executable $python -Arguments @("-m", "oncoprecision.training.supervisor", "verify-ledger", "--config", $configResolved)
    $ledger = Write-CommandReport -Path $ledgerReport -Output $ledgerCapture.Output
    if ($ledgerCapture.ExitCode -ne 0 -or $ledger.status -ne "PASS") {
        throw "Campaign ledger did not report PASS. See $ledgerReport"
    }

    $notCompleted = @($campaigns | Where-Object { $_.status -ne "COMPLETED" })
    $completed = @($campaigns | Where-Object { $_.status -eq "COMPLETED" })
    $summary = [pscustomobject]@{
        status = if ($notCompleted.Count -eq 0 -and $completed.Count -gt 0) { "CAMPAIGN_CYCLE_COMPLETED" } else { "CAMPAIGN_CYCLE_PARTIAL_OR_BLOCKED" }
        campaigns_total = $campaigns.Count
        campaigns_completed = $completed.Count
        campaigns_not_completed = $notCompleted.Count
        campaign_results = $campaigns
        preflight_report = $preflightReport
        campaign_report = $runReport
        ledger_report = $ledgerReport
        ledger_integrity = $ledger
        network_access = "PER_TASK_GOVERNED; LOCAL TASKS DO NOT USE NETWORK"
        full_archive_downloaded = $false
        clinical_deployment = "BLOCKED"
    }
    $summary | ConvertTo-Json -Depth 16
    if ($notCompleted.Count -gt 0 -or $completed.Count -eq 0) {
        throw "Campaign is partial or blocked. Review the exact task reason codes in $runReport"
    }
}
finally {
    $env:PYTHONPATH = $previousPythonPath
    Pop-Location
}
