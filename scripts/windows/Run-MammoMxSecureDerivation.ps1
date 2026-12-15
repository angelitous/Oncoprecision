[CmdletBinding()]
param(
    [string]$RepoRoot = "C:\Users\angel\Oncoprecision",
    [string]$Branch = "audit/aime-b0-evidence-20261215-160647",
    [string]$SourceDataRoot = (Join-Path $env:LOCALAPPDATA "OncoPrecision\datasets\mammo_mx\17740027"),
    [string]$ForensicsRoot = (Join-Path $env:LOCALAPPDATA "OncoPrecision\forensics\mammo_mx\17740027-b0"),
    [string]$MetadataCsv = ""
)

$ErrorActionPreference = "Stop"

if (!$PSBoundParameters.ContainsKey("SourceDataRoot") -and $env:ONCOPRECISION_DATA_ROOT) {
    $SourceDataRoot = $env:ONCOPRECISION_DATA_ROOT
}

function Invoke-GitChecked {
    param([Parameter(Mandatory = $true)][string[]]$GitArguments)
    & git -C $RepoRoot @GitArguments
    if ($LASTEXITCODE -ne 0) {
        throw "GIT_COMMAND_FAILED: git $($GitArguments -join ' ')"
    }
}

Write-Host ""
Write-Host "=== ONCOPRECISION | MAMMO-MX B0 SECURE DERIVATION ===" -ForegroundColor Cyan

$Python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$Deriver = Join-Path $RepoRoot "scripts\derive_mammo_mx_deidentified.py"
$TestPrivacy = Join-Path $RepoRoot "tests\test_mammo_mx_privacy_v2.py"
$TestDerivation = Join-Path $RepoRoot "tests\test_mammo_mx_deidentified_derivation.py"
$TestPixelReview = Join-Path $RepoRoot "tests\test_mammo_mx_pixel_privacy_review.py"
$PixelReviewScript = Join-Path $RepoRoot "scripts\create_mammo_mx_pixel_privacy_review.py"
$AcquisitionScript = Join-Path $RepoRoot "scripts\acquire_mammo_mx.py"
$MetadataCsvExplicit = $PSBoundParameters.ContainsKey("MetadataCsv") -and [bool]$MetadataCsv

# Acquisition adapter default: LocalAppData\OncoPrecision\datasets\mammo_mx\17740027
# Its B0 ZIP is extracted to dicom\B0. Forensic outputs and derived copies stay separate.
$DicomRoot = Join-Path $SourceDataRoot "dicom\B0"
$SecretsRoot = Join-Path $ForensicsRoot "secrets"

if (!$MetadataCsv) {
    $MetadataCsv = Join-Path $SourceDataRoot "Metadata.csv"
$MetadataFull = [System.IO.Path]::GetFullPath($MetadataCsv)
}
$KeyFile = Join-Path $SecretsRoot "mammo_mx_b0_hmac.key"
$Timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$DerivedRoot = Join-Path $ForensicsRoot "derived\mammo_mx_b0_strict_meta_$Timestamp"

foreach ($RequiredPath in @($Python, $Deriver, $TestPrivacy, $TestDerivation, $TestPixelReview, $PixelReviewScript, $AcquisitionScript)) {
    if (!(Test-Path $RequiredPath)) {
        throw "REQUIRED_INPUT_MISSING: $RequiredPath"
    }
}

# Keep key and derived files outside the Git working tree.
$RepoFull = [System.IO.Path]::GetFullPath($RepoRoot).TrimEnd('\') + '\'
$KeyFull = [System.IO.Path]::GetFullPath($KeyFile)
$DerivedFull = [System.IO.Path]::GetFullPath($DerivedRoot)
$SourceFull = [System.IO.Path]::GetFullPath($SourceDataRoot).TrimEnd('\') + '\'
$ForensicsFull = [System.IO.Path]::GetFullPath($ForensicsRoot).TrimEnd('\') + '\'
$LocalAppDataFull = [System.IO.Path]::GetFullPath($env:LOCALAPPDATA).TrimEnd('\') + '\'

if ($KeyFull.StartsWith($RepoFull, [System.StringComparison]::OrdinalIgnoreCase) -or
    $DerivedFull.StartsWith($RepoFull, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "HMAC_KEY_AND_DERIVED_DATA_MUST_REMAIN_OUTSIDE_GIT"
}
if ($SourceFull.StartsWith($RepoFull, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "SOURCE_DATA_MUST_REMAIN_OUTSIDE_GIT"
}
if ($MetadataFull.StartsWith($RepoFull, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "SOURCE_METADATA_MUST_REMAIN_OUTSIDE_GIT"
}
if (!$ForensicsFull.StartsWith($LocalAppDataFull, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "FORENSICS_ROOT_MUST_REMAIN_IN_LOCAL_APPDATA"
}
if ($SourceFull.StartsWith($RepoFull, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "SOURCE_DATA_MUST_REMAIN_OUTSIDE_GIT"
}

# Preserve existing work. Never stash, reset, clean, or overwrite.
$Dirty = @(& git -C $RepoRoot status --porcelain)
if ($LASTEXITCODE -ne 0) { throw "GIT_STATUS_FAILED" }
if ($Dirty.Count -gt 0) {
    throw "WORKTREE_NOT_CLEAN: preserve existing work before derivation"
}

# Ensure authenticated GitHub identity is the repository owner.
if (!(Get-Command gh -ErrorAction SilentlyContinue)) { throw "GITHUB_CLI_REQUIRED" }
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

$RemoteUrl = (& git -C $RepoRoot remote get-url origin | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $RemoteUrl -notmatch "github\.com[:/]angelitous/Oncoprecision(\.git)?$") {
    throw "UNEXPECTED_GIT_REMOTE: $RemoteUrl"
}

# Synchronize evidence branch before tests and report creation.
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

# Auto-acquire/resume only B0 if the verified source files are not present.
if ($MetadataCsvExplicit -and !(Test-Path -LiteralPath $MetadataCsv -PathType Leaf)) {
    throw "EXPLICIT_METADATA_CSV_MISSING: $MetadataCsv"
}
$CurrentB0FileCount = 0
if (Test-Path -LiteralPath $DicomRoot -PathType Container) {
    $CurrentB0FileCount = @(
        Get-ChildItem -LiteralPath $DicomRoot -File -Recurse
    ).Count
}
$NeedsB0Acquisition = (
    $CurrentB0FileCount -ne 20 -or
    !(Test-Path -LiteralPath $MetadataCsv -PathType Leaf)
)
if ($NeedsB0Acquisition) {
    Write-Host "B0_SOURCE_MISSING=TRUE; running verified acquisition adapter" -ForegroundColor Yellow
    $AcquisitionArgs = @(
        $AcquisitionScript,
        "--data-root", $SourceDataRoot,
        "--cohorts", "B0"
    )
    & $Python @AcquisitionArgs
    if ($LASTEXITCODE -ne 0) { throw "MAMMO_MX_B0_ACQUISITION_FAILED" }
}
if (!(Test-Path -LiteralPath $DicomRoot -PathType Container)) {
    throw "B0_DICOM_EXTRACTION_MISSING: $DicomRoot"
}
if (!(Test-Path -LiteralPath $MetadataCsv -PathType Leaf)) {
    throw "B0_METADATA_CSV_MISSING: $MetadataCsv"
}

# Configure author identity only in this repository.
& git -C $RepoRoot config --local user.name "angelitous"
if ($LASTEXITCODE -ne 0) { throw "GIT_AUTHOR_NAME_FAILED" }
& git -C $RepoRoot config --local user.email "aandres07@alumnos.uaq.mx"
if ($LASTEXITCODE -ne 0) { throw "GIT_AUTHOR_EMAIL_FAILED" }

# Create or reuse a stable per-dataset HMAC key. It is never copied to Git.
New-Item -ItemType Directory -Path $SecretsRoot -Force | Out-Null
New-Item -ItemType Directory -Path $ForensicsRoot -Force | Out-Null
if (!(Test-Path $KeyFile)) {
    $Rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    [byte[]]$KeyBytes = New-Object byte[] 32
    $Rng.GetBytes($KeyBytes)
    $Rng.Dispose()
    [System.IO.File]::WriteAllBytes($KeyFile, $KeyBytes)
}
if ((Get-Item $KeyFile).Length -ne 32) { throw "HMAC_KEY_LENGTH_INVALID" }

$Identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$AclGrant = "{0}:(F)" -f $Identity
& icacls $KeyFile /inheritance:r /grant:r $AclGrant | Out-Null
if ($LASTEXITCODE -ne 0) { throw "HMAC_KEY_ACL_FAILED" }

# Install the optional decoder for the source cohort's JPEG Lossless SV1 transfer syntax.
$DecoderProbe = "import gdcm; from pydicom.pixels import get_decoder; d=get_decoder('1.2.840.10008.1.2.4.70'); print(','.join(d.available_plugins))"
$DecoderPlugins = (& $Python -c $DecoderProbe 2>$null | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or !$DecoderPlugins) {
    & $Python -m pip install "python-gdcm>=3.2.6,<3.3"
    if ($LASTEXITCODE -ne 0) { throw "GDCM_PIXEL_DECODER_INSTALL_FAILED" }
}
$DecoderPlugins = (& $Python -c $DecoderProbe 2>$null | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or !$DecoderPlugins) { throw "GDCM_PIXEL_DECODER_UNAVAILABLE" }
Write-Host "GDCM_DECODER_PLUGINS=$DecoderPlugins"

# Validate implementation and synthetic fixtures before accessing the source pilot.
& $Python -m pytest -q $TestPrivacy $TestDerivation $TestPixelReview
if ($LASTEXITCODE -ne 0) { throw "AIME_DERIVATION_TESTS_FAILED" }

# Create a separate derived copy. The Python program refuses to overwrite.
$DeriverArgs = @(
    $Deriver,
    "--source-root", $DicomRoot,
    "--metadata-csv", $MetadataCsv,
    "--output-root", $DerivedRoot,
    "--key-file", $KeyFile
)
& $Python @DeriverArgs
if ($LASTEXITCODE -ne 0) { throw "MAMMO_MX_DERIVATION_FAILED" }

# Decode only DERIVED copies and create an offline human-review gallery.
# PNGs and HTML remain in LocalAppData and are never staged in Git.
$PixelReviewRoot = Join-Path $DerivedRoot "pixel_privacy_review"
$PixelReviewArgs = @(
    $PixelReviewScript,
    "gallery",
    "--dicom-root", (Join-Path $DerivedRoot "dicom"),
    "--output-root", $PixelReviewRoot,
    "--expected-count", "20"
)
& $Python @PixelReviewArgs
if ($LASTEXITCODE -ne 0) { throw "PIXEL_PRIVACY_GALLERY_FAILED" }

$LocalReport = Join-Path $DerivedRoot "derivation_report.aggregate.json"
if (!(Test-Path $LocalReport)) { throw "DERIVATION_REPORT_MISSING" }
$Report = Get-Content -LiteralPath $LocalReport -Raw | ConvertFrom-Json -ErrorAction Stop
$Report | Add-Member -NotePropertyName "pixel_review_gallery_created" -NotePropertyValue $true -Force
$Report | Add-Member -NotePropertyName "pixel_review_gallery_images" -NotePropertyValue 20 -Force
$Report | Add-Member -NotePropertyName "pixel_review_decoder" -NotePropertyValue "GDCM" -Force
$Report | Add-Member -NotePropertyName "pixel_review_status" -NotePropertyValue "PENDING_HUMAN_REVIEW" -Force
$Report | Add-Member -NotePropertyName "review_gallery_decoded_derived_pixel_data" -NotePropertyValue $true -Force
$Report | Add-Member -NotePropertyName "review_gallery_modified_pixel_data" -NotePropertyValue $false -Force
$Report | ConvertTo-Json -Depth 50 | Set-Content -LiteralPath $LocalReport -Encoding utf8

if ($Report.technical_derivation -ne "PASS") { throw "DERIVATION_NOT_PASSED" }
if ($Report.training_eligible -ne $false) { throw "TRAINING_GATE_MUST_REMAIN_CLOSED" }
if ($Report.patient_linkage -ne "UNRESOLVED_NOT_INFERRED") { throw "PATIENT_LINKAGE_POLICY_CHANGED" }
if ($Report.pixel_visual_review -ne "REQUIRED_NOT_PERFORMED") { throw "PIXEL_REVIEW_GATE_CHANGED" }
if ($Report.dicom_iod_conformance_claim -ne $false) { throw "UNSUPPORTED_IOD_CONFORMANCE_CLAIM" }
if ($Report.ps3_15_conformance_claim -ne $false) { throw "UNSUPPORTED_CONFORMANCE_CLAIM" }

foreach ($Flag in @(
    "raw_identifiers_emitted",
    "raw_uid_values_emitted",
    "private_creator_values_emitted",
    "private_tag_values_emitted",
    "local_hmac_key_exported",
    "data_in_git",
    "clinical_use"
)) {
    if ($Report.$Flag -ne $false) { throw "REPORT_PRIVACY_GATE_FAILED: $Flag" }
}

# Publish the aggregate report only. DICOM, CSV, manifest and key remain local.
$ReportTimestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$RelativePath = "reports/research/mammo_mx/b0/aime_b0_derivation-$ReportTimestamp.json"
$Destination = Join-Path $RepoRoot $RelativePath
New-Item -ItemType Directory -Path (Split-Path $Destination -Parent) -Force | Out-Null
Copy-Item -LiteralPath $LocalReport -Destination $Destination

& git -C $RepoRoot add -- $RelativePath
if ($LASTEXITCODE -ne 0) { throw "GIT_ADD_FAILED" }
$Staged = @(& git -C $RepoRoot diff --cached --name-only)
if ($LASTEXITCODE -ne 0) { throw "GIT_STAGED_DIFF_FAILED" }
if ($Staged.Count -ne 1 -or $Staged[0] -ne $RelativePath) {
    throw "UNEXPECTED_STAGED_FILES"
}
& git -C $RepoRoot diff --cached --check
if ($LASTEXITCODE -ne 0) { throw "GIT_DIFF_CHECK_FAILED" }

$CommitMessage = "Add Mammo-MX B0 secure derivation evidence $ReportTimestamp"
& git -C $RepoRoot commit --only -m $CommitMessage -- $RelativePath
if ($LASTEXITCODE -ne 0) { throw "DERIVATION_REPORT_COMMIT_FAILED" }

$LocalSHA = (& git -C $RepoRoot rev-parse HEAD | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or !$LocalSHA) { throw "LOCAL_COMMIT_SHA_FAILED" }

$CommittedFiles = @(& git -C $RepoRoot diff-tree --no-commit-id --name-only -r $LocalSHA)
if ($LASTEXITCODE -ne 0) { throw "COMMIT_FILE_INSPECTION_FAILED" }
if ($CommittedFiles.Count -ne 1 -or $CommittedFiles[0] -ne $RelativePath) {
    throw "COMMIT_MUST_CONTAIN_ONLY_AGGREGATE_REPORT"
}

& git -C $RepoRoot push origin $Branch
if ($LASTEXITCODE -ne 0) { throw "GITHUB_PUSH_FAILED" }

$RemoteLines = @(& git -C $RepoRoot ls-remote --heads origin "refs/heads/$Branch")
if ($LASTEXITCODE -ne 0 -or $RemoteLines.Count -eq 0) {
    throw "REMOTE_BRANCH_VERIFICATION_FAILED"
}
$RemoteSHA = ($RemoteLines[0] -split "\s+")[0]
if ($RemoteSHA -ne $LocalSHA) { throw "REMOTE_SHA_MISMATCH" }

Write-Host ""
Write-Host "=== MAMMO-MX B0 DERIVATION PUBLISHED AND VERIFIED ===" -ForegroundColor Green
Write-Host "ACCOUNT=$VerifiedAccount"
Write-Host "BRANCH=$Branch"
Write-Host "COMMIT=$LocalSHA"
Write-Host "REMOTE_SHA=$RemoteSHA"
Write-Host "REPORT=$RelativePath"
Write-Host "DERIVED_ROOT=$DerivedRoot"
Write-Host "PIXEL_REVIEW_ROOT=$PixelReviewRoot"
Write-Host "PIXEL_REVIEW_HTML=$(Join-Path $PixelReviewRoot 'index.html')"
Write-Host "DERIVED_FILES=$($Report.derived_files)"
Write-Host "PIXEL_PAYLOADS_BYTE_IDENTICAL=$($Report.pixel_payloads_byte_identical)"
Write-Host "PRIVATE_ELEMENTS_REMOVED=$($Report.private_elements_removed)"
Write-Host "INSTANCE_CREATOR_UID_ELEMENTS_REMOVED=$($Report.instance_creator_uid_elements_removed)"
Write-Host "INVALID_INSTANCE_CREATOR_UID_VALUES_REMOVED=$($Report.invalid_instance_creator_uid_values_removed)"
Write-Host "PATIENT_LINKAGE=$($Report.patient_linkage)"
Write-Host "PIXEL_VISUAL_REVIEW=$($Report.pixel_visual_review)"
Write-Host "PIXEL_REVIEW_STATUS=$($Report.pixel_review_status)"
Write-Host "PIXEL_PREVIEWS_OUTSIDE_GIT=TRUE"
Write-Host "TRAINING_ELIGIBLE=FALSE"
Write-Host "DERIVED_DICOM_OUTSIDE_GIT=TRUE"
Write-Host "DERIVED_METADATA_OUTSIDE_GIT=TRUE"
Write-Host "HMAC_KEY_OUTSIDE_GIT=TRUE"
Write-Host "JSON_UPLOAD=VERIFIED"
