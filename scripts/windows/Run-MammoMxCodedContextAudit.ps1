[CmdletBinding()]
param(
    [string]$RepoRoot = "C:\Users\angel\Oncoprecision",
    [string]$Branch = "audit/aime-b0-evidence-20261215-160647",
    [string]$DicomRoot = (Join-Path $env:LOCALAPPDATA "OncoPrecision\datasets\mammo_mx\17740027\dicom\B0"),
    [string]$ForensicsRoot = (Join-Path $env:LOCALAPPDATA "OncoPrecision\forensics\mammo_mx\17740027-b0")
)

$ErrorActionPreference = "Stop"

function Invoke-GitChecked {
    param([Parameter(Mandatory = $true)][string[]]$GitArguments)
    & git -C $RepoRoot @GitArguments
    if ($LASTEXITCODE -ne 0) {
        throw "GIT_COMMAND_FAILED: git $($GitArguments -join ' ')"
    }
}

$Python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$AuditScript = Join-Path $RepoRoot "scripts\audit_mammo_mx_coded_contexts.py"
if (!(Test-Path -LiteralPath $Python -PathType Leaf)) { throw "PYTHON_RUNTIME_MISSING" }
if (!(Test-Path -LiteralPath $DicomRoot -PathType Container)) { throw "B0_DICOM_DIRECTORY_MISSING" }

$RepoFull = [System.IO.Path]::GetFullPath($RepoRoot).TrimEnd('\') + '\'
$DicomFull = [System.IO.Path]::GetFullPath($DicomRoot).TrimEnd('\') + '\'
$ForensicsFull = [System.IO.Path]::GetFullPath($ForensicsRoot).TrimEnd('\') + '\'
if ($DicomFull.StartsWith($RepoFull, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "SOURCE_DICOM_MUST_REMAIN_OUTSIDE_GIT"
}
if ($ForensicsFull.StartsWith($RepoFull, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "FORENSICS_OUTPUT_MUST_REMAIN_OUTSIDE_GIT"
}

$Dirty = @(& git -C $RepoRoot status --porcelain)
if ($LASTEXITCODE -ne 0) { throw "GIT_STATUS_FAILED" }
if ($Dirty.Count -gt 0) { throw "WORKTREE_NOT_CLEAN" }

$RemoteUrl = (& git -C $RepoRoot remote get-url origin | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $RemoteUrl -notmatch "github\.com[:/]angelitous/Oncoprecision(\.git)?$") {
    throw "UNEXPECTED_GIT_REMOTE: $RemoteUrl"
}
if (!(Get-Command gh -ErrorAction SilentlyContinue)) { throw "GITHUB_CLI_REQUIRED" }
$Account = (& gh api user --jq .login 2>$null | Out-String).Trim()
if ($LASTEXITCODE -ne 0) { throw "GITHUB_AUTH_UNAVAILABLE" }
if ($Account -ne "angelitous") {
    & gh auth switch --hostname github.com --user angelitous
    if ($LASTEXITCODE -ne 0) { throw "GITHUB_ACCOUNT_SWITCH_FAILED" }
}
& gh auth setup-git --hostname github.com
if ($LASTEXITCODE -ne 0) { throw "GITHUB_CREDENTIAL_SETUP_FAILED" }
$VerifiedAccount = (& gh api user --jq .login | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $VerifiedAccount -ne "angelitous") { throw "WRONG_GITHUB_ACCOUNT" }

& git -C $RepoRoot fetch origin $Branch
if ($LASTEXITCODE -ne 0) { throw "GIT_FETCH_FAILED" }
$LocalBranch = (& git -C $RepoRoot branch --list $Branch | Out-String).Trim()
if ($LocalBranch) {
    & git -C $RepoRoot switch $Branch
} else {
    & git -C $RepoRoot switch -c $Branch --track "origin/$Branch"
}
if ($LASTEXITCODE -ne 0) { throw "BRANCH_SWITCH_FAILED" }
& git -C $RepoRoot pull --ff-only origin $Branch
if ($LASTEXITCODE -ne 0) { throw "BRANCH_SYNC_FAILED" }
if (!(Test-Path -LiteralPath $AuditScript -PathType Leaf)) { throw "CODED_CONTEXT_AUDITOR_MISSING_AFTER_BRANCH_SYNC" }

$Head = (& git -C $RepoRoot rev-parse HEAD | Out-String).Trim()
$RemoteLinesBefore = @(& git -C $RepoRoot ls-remote --heads origin "refs/heads/$Branch")
if ($LASTEXITCODE -ne 0 -or $RemoteLinesBefore.Count -eq 0) { throw "REMOTE_BRANCH_VERIFICATION_FAILED" }
if (($RemoteLinesBefore[0] -split "\s+")[0] -ne $Head) { throw "LOCAL_BRANCH_NOT_AT_REMOTE_HEAD" }

New-Item -ItemType Directory -Path $ForensicsRoot -Force | Out-Null
$Timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$LocalReport = Join-Path $ForensicsRoot "aime_b0_coded_context_audit-$Timestamp.local.json"

& $Python $AuditScript --dicom-root $DicomRoot --output $LocalReport --expected-count 20
if ($LASTEXITCODE -ne 0) { throw "CODED_CONTEXT_AUDIT_FAILED" }

$Report = Get-Content -LiteralPath $LocalReport -Raw | ConvertFrom-Json -ErrorAction Stop
foreach ($Flag in @(
    "source_pixel_data_read",
    "raw_code_values_exported",
    "raw_code_meanings_exported",
    "raw_uid_values_exported",
    "patient_identifiers_exported",
    "source_file_names_exported",
    "source_file_paths_exported"
)) {
    if ($Report.$Flag -ne $false) { throw "CODED_CONTEXT_REPORT_PRIVACY_GATE_FAILED: $Flag" }
}
if ($Report.files_parsed -ne 20 -or $Report.parse_failures -ne 0) {
    throw "CODED_CONTEXT_REPORT_FILESET_INVALID"
}

& git -C $RepoRoot config --local user.name "angelitous"
if ($LASTEXITCODE -ne 0) { throw "GIT_AUTHOR_NAME_FAILED" }
& git -C $RepoRoot config --local user.email "aandres07@alumnos.uaq.mx"
if ($LASTEXITCODE -ne 0) { throw "GIT_AUTHOR_EMAIL_FAILED" }

$RelativePath = "reports/research/mammo_mx/b0/aime_b0_coded_context_audit-$Timestamp.json"
$Destination = Join-Path $RepoRoot $RelativePath
New-Item -ItemType Directory -Path (Split-Path $Destination -Parent) -Force | Out-Null
Copy-Item -LiteralPath $LocalReport -Destination $Destination

& git -C $RepoRoot add -- $RelativePath
if ($LASTEXITCODE -ne 0) { throw "GIT_ADD_FAILED" }
$Staged = @(& git -C $RepoRoot diff --cached --name-only)
if ($LASTEXITCODE -ne 0) { throw "GIT_STAGED_DIFF_FAILED" }
if ($Staged.Count -ne 1 -or $Staged[0] -ne $RelativePath) { throw "UNEXPECTED_STAGED_FILES" }
& git -C $RepoRoot diff --cached --check
if ($LASTEXITCODE -ne 0) { throw "GIT_DIFF_CHECK_FAILED" }
& git -C $RepoRoot commit --only -m "Add aggregate Mammo-MX B0 coded context audit $Timestamp" -- $RelativePath
if ($LASTEXITCODE -ne 0) { throw "CODED_CONTEXT_REPORT_COMMIT_FAILED" }

$LocalSHA = (& git -C $RepoRoot rev-parse HEAD | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or !$LocalSHA) { throw "LOCAL_COMMIT_SHA_FAILED" }
$CommittedFiles = @(& git -C $RepoRoot diff-tree --no-commit-id --name-only -r $LocalSHA)
if ($LASTEXITCODE -ne 0 -or $CommittedFiles.Count -ne 1 -or $CommittedFiles[0] -ne $RelativePath) {
    throw "COMMIT_MUST_CONTAIN_ONLY_AGGREGATE_AUDIT"
}

& git -C $RepoRoot push origin $Branch
if ($LASTEXITCODE -ne 0) { throw "GITHUB_PUSH_FAILED" }
$RemoteLines = @(& git -C $RepoRoot ls-remote --heads origin "refs/heads/$Branch")
if ($LASTEXITCODE -ne 0 -or $RemoteLines.Count -eq 0) { throw "REMOTE_BRANCH_NOT_FOUND" }
$RemoteSHA = ($RemoteLines[0] -split "\s+")[0]
if ($RemoteSHA -ne $LocalSHA) { throw "REMOTE_SHA_MISMATCH" }

Write-Host ""
Write-Host "=== CODED CONTEXT AUDIT PUBLISHED AND VERIFIED ===" -ForegroundColor Green
Write-Host "BRANCH=$Branch"
Write-Host "COMMIT=$LocalSHA"
Write-Host "REMOTE_SHA=$RemoteSHA"
Write-Host "FILE=$RelativePath"
Write-Host "FILES_PARSED=$($Report.files_parsed)"
Write-Host "CODED_CONTEXT_ITEMS=$($Report.coded_context_items)"
foreach ($Entry in $Report.coded_contexts) {
    Write-Host ("CODED_CONTEXT={0}|{1}|{2}|items:{3}|files:{4}" -f $Entry.coding_scheme_designator, $Entry.classification, $Entry.sequence_path, $Entry.items, $Entry.files)
}
Write-Host "SOURCE_PIXEL_DATA_READ=FALSE"
Write-Host "RAW_CODE_VALUES_EXPORTED=FALSE"
Write-Host "RAW_CODE_MEANINGS_EXPORTED=FALSE"
Write-Host "JSON_UPLOAD=VERIFIED"
