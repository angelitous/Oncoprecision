param(
    [Parameter(Mandatory = $true)]
    [string]$ConfigPath,
    [string]$PythonPath = ".\.venv\Scripts\python.exe",
    [ValidateSet("auto", "cpu", "cuda")]
    [string]$Device = "auto",
    [string]$LogDirectory = ".\artifacts\artos-worker-logs"
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Python = if ([System.IO.Path]::IsPathRooted($PythonPath)) { $PythonPath } else { Join-Path $RepoRoot $PythonPath }
$Config = (Resolve-Path $ConfigPath).Path
$LogRoot = Join-Path $RepoRoot $LogDirectory
New-Item -ItemType Directory -Force -Path $LogRoot | Out-Null

if (-not (Test-Path $Python -PathType Leaf)) {
    throw "Python virtual environment not found: $Python"
}

$ConfigPayload = Get-Content -Raw -Path $Config | ConvertFrom-Json
foreach ($Dataset in $ConfigPayload.datasets) {
    $RequiresIdentitySecret = $Dataset.tasks | Where-Object {
        $_.auto_audit_mammo_mx -eq $true -or $_.task_id -eq "bcqe-reader-density-agreement"
    } | Select-Object -First 1
    if ($null -ne $RequiresIdentitySecret) {
        $SecretName = [string]$Dataset.identity_key_env
        $SecretValue = [Environment]::GetEnvironmentVariable($SecretName, "Process")
        if ([string]::IsNullOrEmpty($SecretValue)) {
            $SecretValue = [Environment]::GetEnvironmentVariable($SecretName, "User")
            if (-not [string]::IsNullOrEmpty($SecretValue)) {
                Set-Item -Path ("Env:" + $SecretName) -Value $SecretValue
            }
        }
        if ([string]::IsNullOrEmpty($SecretValue) -or [System.Text.Encoding]::UTF8.GetByteCount($SecretValue) -lt 32) {
            throw "Required identity secret is missing or too short. Configure it in the current user's environment; its value is never logged."
        }
    }
}

$Timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$Report = Join-Path $LogRoot "worker-$Timestamp.json"
$Stdout = Join-Path $LogRoot "worker-$Timestamp.stdout.log"
$Stderr = Join-Path $LogRoot "worker-$Timestamp.stderr.log"

Push-Location $RepoRoot
try {
    & $Python -m oncoprecision.training.worker run --config $Config --device $Device --cycles 1 --report-json $Report 1> $Stdout 2> $Stderr
    $ExitCode = $LASTEXITCODE
    if ($ExitCode -ne 0) {
        throw "ARTOS worker exited with code $ExitCode. See $Report and logs."
    }
}
finally {
    Pop-Location
}
