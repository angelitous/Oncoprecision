[CmdletBinding()]
param(
    [string]$RepoRoot = "C:\Users\angel\Oncoprecision",
    [string]$Branch = "audit/aime-b0-evidence-20261215-160647",
    [string]$DataRoot = (Join-Path $env:LOCALAPPDATA "OncoPrecision\forensics\mammo_mx\17740027-b0")
)

$ErrorActionPreference = "Stop"

function Invoke-GitChecked {
    param([Parameter(Mandatory = $true)][string[]]$GitArguments)
    & git -C $RepoRoot @GitArguments
    if ($LASTEXITCODE -ne 0) {
        throw "GIT_COMMAND_FAILED: git $($GitArguments -join ' ')"
    }
}

Write-Host ""
Write-Host "=== ONCOPRECISION | AIME PRIVACY FORENSICS V2 ===" -ForegroundColor Cyan

$Python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$AuditScript = Join-Path $RepoRoot "scripts\audit_mammo_mx_privacy_v2.py"
$DicomRoot = Join-Path $DataRoot "dicom"

if (!(Test-Path $Python)) { throw "ONCOPRECISION_PYTHON_MISSING" }
if (!(Test-Path $AuditScript)) { throw "PRIVACY_V2_SCRIPT_MISSING" }
if (!(Test-Path $DicomRoot)) { throw "DICOM_ROOT_MISSING" }

$RemoteUrl = (& git -C $RepoRoot remote get-url origin | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $RemoteUrl -notmatch "github\.com[:/]angelitous/Oncoprecision(\.git)?$") {
    throw "UNEXPECTED_GIT_REMOTE: $RemoteUrl"
}

# Never stash, reset, clean, or overwrite existing user work.
$Dirty = @(& git -C $RepoRoot status --porcelain)
if ($LASTEXITCODE -ne 0) { throw "GIT_STATUS_FAILED" }
if ($Dirty.Count -gt 0) {
    throw "WORKTREE_NOT_CLEAN: preserve existing changes before running this publisher"
}

if (!(Get-Command gh -ErrorAction SilentlyContinue)) {
    throw "GITHUB_CLI_REQUIRED"
}

$ActiveAccount = (& gh api user --jq .login 2>$null | Out-String).Trim()
if ($LASTEXITCODE -ne 0) { throw "GITHUB_AUTH_UNAVAILABLE" }

if ($ActiveAccount -ne "angelitous") {
    & gh auth switch --hostname github.com --user angelitous
    if ($LASTEXITCODE -ne 0) { throw "GITHUB_ACCOUNT_SWITCH_FAILED" }
}

& gh auth setup-git --hostname github.com
if ($LASTEXITCODE -ne 0) { throw "GITHUB_CREDENTIAL_SETUP_FAILED" }

$VerifiedAccount = (& gh api user --jq .login | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $VerifiedAccount -ne "angelitous") {
    throw "WRONG_GITHUB_ACCOUNT"
}

& git -C $RepoRoot config --local user.name "angelitous"
if ($LASTEXITCODE -ne 0) { throw "GIT_AUTHOR_NAME_FAILED" }

& git -C $RepoRoot config --local user.email "aandres07@alumnos.uaq.mx"
if ($LASTEXITCODE -ne 0) { throw "GIT_AUTHOR_EMAIL_FAILED" }

# Synchronize the previously created evidence branch.
Invoke-GitChecked @("fetch", "origin", $Branch)

$LocalBranch = (& git -C $RepoRoot branch --list $Branch | Out-String).Trim()
if ($LocalBranch) {
    Invoke-GitChecked @("switch", $Branch)
} else {
    Invoke-GitChecked @("switch", "-c", $Branch, "--track", "origin/$Branch")
}

Invoke-GitChecked @("pull", "--ff-only", "origin", $Branch)

# Run the read-only audit and save JSON outside Git first.
$Timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$Output = Join-Path $DataRoot "aime_b0_privacy_v2-$Timestamp.json"

& $Python $AuditScript --dicom-root $DicomRoot --output $Output
if ($LASTEXITCODE -ne 0) { throw "AIME_PRIVACY_V2_FAILED" }
if (!(Test-Path $Output)) { throw "AIME_PRIVACY_V2_JSON_MISSING" }

$Report = Get-Content -LiteralPath $Output -Raw | ConvertFrom-Json -ErrorAction Stop

foreach ($Flag in @(
    "raw_identifiers_emitted",
    "raw_attribute_values_emitted",
    "private_creator_values_emitted",
    "private_tag_values_emitted",
    "raw_uid_values_emitted",
    "pixel_data_read",
    "pixel_decoding",
    "source_files_modified"
)) {
    if ($Report.$Flag -ne $false) {
        throw "PRIVACY_EXPORT_GATE_FAILED: $Flag"
    }
}

# Publish precisely one aggregate JSON.
$RelativePath = "reports/research/mammo_mx/b0/aime_b0_privacy_v2-$Timestamp.json"
$Destination = Join-Path $RepoRoot $RelativePath

New-Item -ItemType Directory -Path (Split-Path $Destination -Parent) -Force | Out-Null
Copy-Item -LiteralPath $Output -Destination $Destination

Invoke-GitChecked @("add", "--", $RelativePath)

$Staged = @(& git -C $RepoRoot diff --cached --name-only)
if ($LASTEXITCODE -ne 0) { throw "GIT_STAGED_DIFF_FAILED" }
if ($Staged.Count -ne 1 -or $Staged[0] -ne $RelativePath) {
    throw "UNEXPECTED_STAGED_FILES"
}

Invoke-GitChecked @("diff", "--cached", "--check")

$CommitMessage = "Add Mammo-MX B0 AIME privacy forensics v2 $Timestamp"
$CommitArgs = @("commit", "--only", "-m", $CommitMessage, "--", $RelativePath)
& git -C $RepoRoot @CommitArgs
if ($LASTEXITCODE -ne 0) { throw "AIME_PRIVACY_V2_COMMIT_FAILED" }

$LocalSHA = (& git -C $RepoRoot rev-parse HEAD | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or !$LocalSHA) { throw "LOCAL_COMMIT_SHA_FAILED" }

$CommittedFiles = @(& git -C $RepoRoot diff-tree --no-commit-id --name-only -r $LocalSHA)
if ($LASTEXITCODE -ne 0) { throw "COMMIT_FILE_INSPECTION_FAILED" }
if ($CommittedFiles.Count -ne 1 -or $CommittedFiles[0] -ne $RelativePath) {
    throw "COMMIT_MUST_CONTAIN_ONLY_AUDIT_JSON"
}

Invoke-GitChecked @("push", "origin", $Branch)

$RemoteLines = @(& git -C $RepoRoot ls-remote --heads origin "refs/heads/$Branch")
if ($LASTEXITCODE -ne 0 -or $RemoteLines.Count -eq 0) {
    throw "REMOTE_BRANCH_VERIFICATION_FAILED"
}

$RemoteSHA = ($RemoteLines[0] -split "\s+")[0]
if ($RemoteSHA -ne $LocalSHA) { throw "REMOTE_SHA_MISMATCH" }

Write-Host ""
Write-Host "=== AIME PRIVACY V2 PUBLISHED AND VERIFIED ===" -ForegroundColor Green
Write-Host "ACCOUNT=$VerifiedAccount"
Write-Host "BRANCH=$Branch"
Write-Host "COMMIT=$LocalSHA"
Write-Host "REMOTE_SHA=$RemoteSHA"
Write-Host "FILE=$RelativePath"
Write-Host "FILES_PARSED=$($Report.files_parsed)"
Write-Host "UNMAPPED_PRIVATE_FILES=$($Report.files_with_unmapped_private_blocks)"
Write-Host "INVALID_UID_VALUES=$($Report.uid_validation.invalid_values)"
Write-Host "PRIVACY_REVIEW=$($Report.privacy_review)"
Write-Host "JSON_UPLOAD=VERIFIED"
Write-Host "DICOM_IN_GIT=FALSE"
Write-Host "METADATA_CSV_IN_GIT=FALSE"
Write-Host "PIXEL_DATA_READ=FALSE"
