param(
    [Parameter(Mandatory = $true)]
    [string]$ConfigPath,
    [string]$TaskName = "OncoPrecision ARTOS Worker",
    [string]$PythonPath = ".\.venv\Scripts\python.exe",
    [ValidateSet("auto", "cpu", "cuda")]
    [string]$Device = "auto",
    [int]$IntervalMinutes = 30
)

$ErrorActionPreference = "Stop"
if ($IntervalMinutes -lt 5) {
    throw "IntervalMinutes must be at least 5."
}

$RepoRoot = (Resolve-Path ".").Path
$Runner = Join-Path $RepoRoot "scripts\windows\run_artos_worker.ps1"
$Config = (Resolve-Path $ConfigPath).Path
$Python = (Resolve-Path $PythonPath).Path
$ArgumentString = '-NoProfile -ExecutionPolicy Bypass -File "' + $Runner + '" -ConfigPath "' + $Config + '" -PythonPath "' + $Python + '" -Device ' + $Device
$Action = New-ScheduledTaskAction -Execute "PowerShell.exe" -Argument $ArgumentString
$Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1)
$Trigger.RepetitionInterval = (New-TimeSpan -Minutes $IntervalMinutes)
$Trigger.RepetitionDuration = ([TimeSpan]::MaxValue)
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 23) -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 5)
$Principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Principal $Principal -Description "Starts one finite, governed OncoPrecision research worker cycle." -Force | Out-Null

Write-Host "Registered '$TaskName' every $IntervalMinutes minutes."
Write-Host "The task runs as the current user and stops while the machine is unavailable or asleep."
Write-Host "Use Get-ScheduledTask -TaskName '$TaskName' to inspect its status."
