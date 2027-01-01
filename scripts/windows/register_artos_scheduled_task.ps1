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
$Python = if ([System.IO.Path]::IsPathRooted($PythonPath)) { $PythonPath } else { Join-Path $RepoRoot $PythonPath }
$Start = (Get-Date).AddMinutes(1)
$Trigger = New-ScheduledTaskTrigger -Once -At $Start -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) -RepetitionDuration (New-TimeSpan -Days 3650)
$ArgumentString = '-NoProfile -ExecutionPolicy Bypass -File "' + $Runner + '" -ConfigPath "' + $Config + '" -PythonPath "' + $Python + '" -Device ' + $Device
$Action = New-ScheduledTaskAction -Execute "PowerShell.exe" -Argument $ArgumentString
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 23) -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 5)
$Principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Principal $Principal -Description "Starts one finite, governed OncoPrecision research worker cycle." -Force | Out-Null

Write-Host "Registered '$TaskName' every $IntervalMinutes minutes."
Write-Host "The task runs as the current user and stops while the machine is unavailable or asleep."
Write-Host "Use Get-ScheduledTask -TaskName '$TaskName' to inspect its status."
