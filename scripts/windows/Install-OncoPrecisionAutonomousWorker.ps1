[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$RepositoryRoot,

    [Parameter(Mandatory = $true)]
    [string]$WorkerConfigPath,

    [string]$TaskName = "OncoPrecision-Autonomous-Image-Worker",

    [switch]$SkipInstall
)

$ErrorActionPreference = "Stop"

$repo = (Resolve-Path -LiteralPath $RepositoryRoot).Path
$config = (Resolve-Path -LiteralPath $WorkerConfigPath).Path
$venv = Join-Path $repo ".venv"
$python = Join-Path $venv "Scripts\python.exe"
$workerExe = Join-Path $venv "Scripts\oncoprecision-streaming.exe"

if (-not (Test-Path -LiteralPath (Join-Path $repo "pyproject.toml"))) {
    throw "RepositoryRoot does not contain pyproject.toml."
}

if (-not $SkipInstall) {
    if (-not (Test-Path -LiteralPath $python)) {
        $py = Get-Command py -ErrorAction SilentlyContinue
        if ($py) {
            & $py.Source -3.12 -m venv $venv
        }
        else {
            $pythonCommand = Get-Command python -ErrorAction Stop
            & $pythonCommand.Source -m venv $venv
        }
        if ($LASTEXITCODE -ne 0) {
            throw "Could not create the local Python virtual environment."
        }
    }

    & $python -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) {
        throw "pip upgrade failed."
    }

    & $python -m pip install -e "$repo[remote-data]"
    if ($LASTEXITCODE -ne 0) {
        throw "OncoPrecision installation failed."
    }
}

if (-not (Test-Path -LiteralPath $workerExe)) {
    throw "oncoprecision-streaming.exe was not found. Install the package or omit -SkipInstall."
}

$taskUser = "$env:USERDOMAIN\$env:USERNAME"
$arguments = 'worker --config "' + $config + '" --poll-seconds 30'

$actionParameters = @{
    Execute = $workerExe
    Argument = $arguments
    WorkingDirectory = $repo
}
$action = New-ScheduledTaskAction @actionParameters
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $taskUser

$settingsParameters = @{
    StartWhenAvailable = $true
    MultipleInstances = "IgnoreNew"
    RestartCount = 5
    RestartInterval = (New-TimeSpan -Minutes 5)
    ExecutionTimeLimit = (New-TimeSpan -Days 3650)
    AllowStartIfOnBatteries = $true
    DontStopIfGoingOnBatteries = $true
}
$settings = New-ScheduledTaskSettingsSet @settingsParameters

$principalParameters = @{
    UserId = $taskUser
    LogonType = "Interactive"
    RunLevel = "Limited"
}
$principal = New-ScheduledTaskPrincipal @principalParameters

$registrationParameters = @{
    TaskName = $TaskName
    Action = $action
    Trigger = $trigger
    Settings = $settings
    Principal = $principal
    Description = "Resumable OncoPrecision worker. Uses the local PhysioNet session and bounded cache."
    Force = $true
}
Register-ScheduledTask @registrationParameters | Out-Null
Start-ScheduledTask -TaskName $TaskName

Write-Host "Installed and started scheduled task: $TaskName"
Write-Host "Worker config: $config"
Write-Host "Queue state is persisted outside the repository."
Write-Host ("Inspect queue: .\.venv\Scripts\oncoprecision-streaming.exe queue-status --config " + $config)
Write-Host ("Stop worker: Stop-ScheduledTask -TaskName " + $TaskName)
