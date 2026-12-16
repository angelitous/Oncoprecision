[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ReviewJson,

    [Parameter(Mandatory = $true)]
    [string]$DerivedRoot,

    [string]$RepoRoot = "C:\Users\angel\Oncoprecision",
    [string]$Branch = "audit/aime-b0-evidence-20261215-160647"
)

$ErrorActionPreference = "Stop"

$Python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$Validator = Join-Path $RepoRoot "scripts\create_mammo_mx_pixel_privacy_review.py"
$Manifest = Join-Path $DerivedRoot "derivation_manifest.local.json"
$Summary = Join-Path $DerivedRoot "pixel_privacy_review.aggregate.json"

foreach ($Required in @($Python, $Validator, $ReviewJson, $Manifest)) {
    if (!(Test-Path -LiteralPath $Required -PathType Leaf)) {
        throw "PIXEL_REVIEW_INPUT_MISSING: $Required"
    }
}

# Validate the local decisions against the exact derived image set.
$ValidatorArgs = @(
    $Validator,
    "validate",
    "--review-json", $ReviewJson,
    "--derived-manifest", $Manifest,
    "--output", $Summary,
    "--expected-count", "20"
)
& $Python @ValidatorArgs
if ($LASTEXITCODE -ne 0) { throw "HUMAN_PIXEL_REVIEW_VALIDATION_FAILED" }

$Report = Get-Content -LiteralPath $Summary -Raw | ConvertFrom-Json -ErrorAction Stop
if ($Report.reviewed_images -ne 20) { throw "HUMAN_PIXEL_REVIEW_COUNT_INVALID" }
if ($Report.reviewer_identity_exported -ne $false) { throw "REVIEWER_IDENTITY_MUST_NOT_BE_EXPORTED" }
if ($Report.per_image_decisions_exported -ne $false) { throw "PER_IMAGE_REVIEW_DECISIONS_MUST_NOT_BE_EXPORTED" }
if ($Report.training_eligible -ne $false -or $Report.clinical_use -ne $false) {
    throw "TRAINING_AND_CLINICAL_GATES_MUST_REMAIN_CLOSED"
}

# Only the aggregate summary is eligible for Git. The local review JSON,
# reviewer identity, notes, pseudonymous per-image IDs and preview PNGs stay local.
$RemoteUrl = (& git -C $RepoRoot remote get-url origin | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $RemoteUrl -notmatch "github\.com[:/]angelitous/Oncoprecision(\.git)?$") {
    throw "UNEXPECTED_GIT_REMOTE: $RemoteUrl"
}

$Dirty = @(& git -C $RepoRoot status --porcelain)
if ($LASTEXITCODE -ne 0) { throw "GIT_STATUS_FAILED" }
if ($Dirty.Count -gt 0) {
    throw "WORKTREE_NOT_CLEAN: commit or preserve existing work before publishing review evidence"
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
$Account = (& gh api user --jq .login | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $Account -ne "angelitous") { throw "WRONG_GITHUB_ACCOUNT" }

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

& git -C $RepoRoot config --local user.name "angelitous"
if ($LASTEXITCODE -ne 0) { throw "GIT_AUTHOR_NAME_FAILED" }
& git -C $RepoRoot config --local user.email "aandres07@alumnos.uaq.mx"
if ($LASTEXITCODE -ne 0) { throw "GIT_AUTHOR_EMAIL_FAILED" }

$Timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$RelativePath = "reports/research/mammo_mx/b0/aime_b0_pixel_review-$Timestamp.json"
$Destination = Join-Path $RepoRoot $RelativePath
New-Item -ItemType Directory -Path (Split-Path $Destination -Parent) -Force | Out-Null
Copy-Item -LiteralPath $Summary -Destination $Destination

& git -C $RepoRoot add -- $RelativePath
if ($LASTEXITCODE -ne 0) { throw "GIT_ADD_FAILED" }
$Staged = @(& git -C $RepoRoot diff --cached --name-only)
if ($LASTEXITCODE -ne 0) { throw "GIT_STAGED_DIFF_FAILED" }
if ($Staged.Count -ne 1 -or $Staged[0] -ne $RelativePath) {
    throw "UNEXPECTED_STAGED_FILES"
}
& git -C $RepoRoot diff --cached --check
if ($LASTEXITCODE -ne 0) { throw "GIT_DIFF_CHECK_FAILED" }

$CommitMessage = "Add aggregate Mammo-MX B0 pixel privacy review $Timestamp"
$CommitArgs = @("commit", "--only", "-m", $CommitMessage, "--", $RelativePath)
& git -C $RepoRoot @CommitArgs
if ($LASTEXITCODE -ne 0) { throw "PIXEL_REVIEW_COMMIT_FAILED" }

$LocalSHA = (& git -C $RepoRoot rev-parse HEAD | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or !$LocalSHA) { throw "LOCAL_COMMIT_SHA_FAILED" }

$CommittedFiles = @(& git -C $RepoRoot diff-tree --no-commit-id --name-only -r $LocalSHA)
if ($LASTEXITCODE -ne 0) { throw "COMMIT_FILE_INSPECTION_FAILED" }
if ($CommittedFiles.Count -ne 1 -or $CommittedFiles[0] -ne $RelativePath) {
    throw "COMMIT_MUST_CONTAIN_ONLY_AGGREGATE_REVIEW_JSON"
}

& git -C $RepoRoot push origin $Branch
if ($LASTEXITCODE -ne 0) { throw "GITHUB_PUSH_FAILED" }

$RemoteLines = @(& git -C $RepoRoot ls-remote --heads origin "refs/heads/$Branch")
if ($LASTEXITCODE -ne 0 -or $RemoteLines.Count -eq 0) { throw "REMOTE_BRANCH_NOT_FOUND" }
$RemoteSHA = ($RemoteLines[0] -split "\s+")[0]
if ($RemoteSHA -ne $LocalSHA) { throw "REMOTE_SHA_MISMATCH" }

Write-Host ""
Write-Host "=== AGGREGATE PIXEL PRIVACY REVIEW PUBLISHED ===" -ForegroundColor Green
Write-Host "BRANCH=$Branch"
Write-Host "COMMIT=$LocalSHA"
Write-Host "REMOTE_SHA=$RemoteSHA"
Write-Host "FILE=$RelativePath"
Write-Host "REVIEWED_IMAGES=$($Report.reviewed_images)"
Write-Host "PRIVACY_DECISION=$($Report.privacy_decision)"
Write-Host "REVIEWER_IDENTITY_IN_GIT=FALSE"
Write-Host "PER_IMAGE_REVIEW_IN_GIT=FALSE"
Write-Host "PNG_OR_DICOM_IN_GIT=FALSE"
Write-Host "TRAINING_ELIGIBLE=FALSE"
