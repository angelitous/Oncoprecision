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
    [string]$TaskName = "OncoPrecision ARTOS Kaggle GPU Orchestrator",
    [string]$PythonPath = ".\.venv\Scripts\python.exe",
    [string]$Accelerator = "NvidiaTeslaT4",
    [ValidateSet("auto", "cpu", "cuda")][string]$Device = "cuda",
    [string]$ImportExperimentId,
    [string]$CanonicalRegistry,
    [string]$CanonicalRunRoot,
    [string]$TrustStore,
    [int]$IntervalMinutes = 30
)

$ErrorActionPreference = "Stop"
if ($IntervalMinutes -lt 15) {
    throw "IntervalMinutes must be at least 15 to avoid excessive API polling."
}

$RepoRoot = (Resolve-Path ".").Path
$Runner = Join-Path $RepoRoot "scripts\windows\run_kaggle_artos_cycle.ps1"
function Quote-Argument([string]$Value) {
    return '"' + $Value.Replace('"', '\\"') + '"'
}
$ArgumentParts = @(
    "-NoProfile -ExecutionPolicy Bypass -File " +
    (Quote-Argument $Runner) +
    " -KernelId " + (Quote-Argument $KernelId) +
    " -GovernanceDataset " + (Quote-Argument $GovernanceDataset) +
    " -StateDataset " + (Quote-Argument $StateDataset) +
    " -KernelDirectory " + (Quote-Argument $KernelDirectory) +
    " -StateDatasetMetadata " + (Quote-Argument $StateDatasetMetadata) +
    " -PythonPath " + (Quote-Argument $PythonPath)
)
$ImportValues = @($ImportExperimentId, $CanonicalRegistry, $CanonicalRunRoot)
if (($ImportValues | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }).Count -gt 0) {
    if (($ImportValues | Where-Object { [string]::IsNullOrWhiteSpace($_) }).Count -gt 0) {
        throw "Import requires ImportExperimentId, CanonicalRegistry and CanonicalRunRoot."
    }
    $ArgumentParts[0] += " -ImportExperimentId " + (Quote-Argument $ImportExperimentId) +
        " -CanonicalRegistry " + (Quote-Argument $CanonicalRegistry) +
        " -CanonicalRunRoot " + (Quote-Argument $CanonicalRunRoot)
    if (-not [string]::IsNullOrWhiteSpace($TrustStore)) {
        $ArgumentParts[0] += " -TrustStore " + (Quote-Argument $TrustStore)
    }
}
$ArgumentString = $ArgumentParts[0]
$Action = New-ScheduledTaskAction -Execute "PowerShell.exe" -Argument $ArgumentString
$Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) -RepetitionDuration (New-TimeSpan -Days 3650)
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2) -RestartCount 1 -RestartInterval (New-TimeSpan -Minutes 5)
$Principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Principal $Principal -Description "Serializes Kaggle ARTOS worker submission and verified continuation-state handoff." -Force | Out-Null
Write-Host "Registered '$TaskName' every $IntervalMinutes minutes."
Write-Host "The local computer must be awake, online, and authenticated to Kaggle."
