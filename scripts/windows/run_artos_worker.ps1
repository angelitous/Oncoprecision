param(
    [Parameter(Mandatory = $true)]
    [string]$ConfigPath,
    [string]$PythonPath = ".\.venv\Scripts\python.exe",
    [ValidateSet("auto", "cpu", "cuda")]
    [string]$Device = "auto",
    [string]$LogDirectory = ".\artifacts\artos-worker-logs"
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path ".").Path
$Python = Join-Path $RepoRoot $PythonPath
$Config = (Resolve-Path $ConfigPath).Path
$LogRoot = Join-Path $RepoRoot $LogDirectory
New-Item -ItemType Directory -Force -Path $LogRoot | Out-Null

if (-not (Test-Path $Python -PathType Leaf)) {
    throw "Python virtual environment not found: $Python"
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
