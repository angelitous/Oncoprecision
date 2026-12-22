[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$RepositoryRoot,
    [Parameter(Mandatory = $true)]
    [string]$ConfigPath,
    [string]$PythonPath = "python",
    [string]$TaskName = "OncoPrecision-Local-Research-Supervisor"
)
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path -LiteralPath $RepositoryRoot).Path
$config = (Resolve-Path -LiteralPath $ConfigPath).Path
if (-not (Test-Path -LiteralPath (Join-Path $repo "pyproject.toml"))) {
    throw "RepositoryRoot must point to the OncoPrecision repository."
}
if (-not $env:ONCOPRECISION_IDENTITY_KEY -or $env:ONCOPRECISION_IDENTITY_KEY.Length -lt 32) {
    throw "Set ONCOPRECISION_IDENTITY_KEY in the protected user environment before installing the task."
}
$pythonCommand = Get-Command $PythonPath -ErrorAction Stop
$python = $pythonCommand.Source
$arguments = '-m oncoprecision.training.supervisor run --config "' + $config + '"'
$action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 2) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description "Local-only OncoPrecision governed research-training supervisor." -Force | Out-Null
Write-Host "Registered $TaskName for user $env:USERNAME."
Write-Host "Start it with: Start-ScheduledTask -TaskName '$TaskName'"
