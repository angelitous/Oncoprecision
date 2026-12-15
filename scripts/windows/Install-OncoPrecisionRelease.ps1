[CmdletBinding()]
param(
    [ValidateSet("edge", "stable")]
    [string]$Channel = "edge",
    [string]$InstallRoot = (Join-Path $env:LOCALAPPDATA "OncoPrecision"),
    [switch]$SkipRemoteData,
    [switch]$InstallTraining,
    [switch]$InstallDetection
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$repository = "angelitous/Oncoprecision"
$apiHeaders = @{
    Accept = "application/vnd.github+json"
    "User-Agent" = "OncoPrecision-Local-Release-Installer"
    "X-GitHub-Api-Version" = "2022-11-28"
}

function Get-CompatiblePython {
    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($launcher) {
        foreach ($version in @("3.11", "3.12", "3.13", "3.14")) {
            & $launcher.Source "-$version" -c "import sys; assert sys.version_info >= (3, 11)" 2>$null
            if ($LASTEXITCODE -eq 0) {
                return @{ Command = $launcher.Source; Prefix = @("-$version"); Version = $version }
            }
        }
    }

    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python) {
        & $python.Source -c "import sys; assert sys.version_info >= (3, 11)" 2>$null
        if ($LASTEXITCODE -eq 0) {
            $versionText = & $python.Source -c "import sys; print('.'.join(map(str, sys.version_info[:3])))"
            return @{ Command = $python.Source; Prefix = @(); Version = $versionText }
        }
    }
    throw "Python 3.11 or newer was not found. Install Python 3.11+ and the Windows py launcher, then rerun this installer."
}

function Get-ReleaseForChannel {
    if ($Channel -eq "stable") {
        return Invoke-RestMethod -Uri "https://api.github.com/repos/$repository/releases/latest" -Headers $apiHeaders
    }

    $releases = Invoke-RestMethod -Uri "https://api.github.com/repos/$repository/releases?per_page=100" -Headers $apiHeaders
    $release = $releases |
        Where-Object { $_.prerelease -eq $true -and $_.tag_name -match "-edge\." -and $_.draft -eq $false } |
        Sort-Object { [datetime]$_.published_at } -Descending |
        Select-Object -First 1

    if (-not $release) { throw "No published edge release exists yet for $repository." }
    return $release
}

function Assert-ContainedPath {
    param([string]$Root, [string]$RelativePath)

    if ([string]::IsNullOrWhiteSpace($RelativePath) -or [IO.Path]::IsPathRooted($RelativePath)) {
        throw "Unsafe path in release manifest: $RelativePath"
    }
    $segments = $RelativePath -split "[/\\]"
    if ($segments -contains ".." -or $segments -contains ".") {
        throw "Unsafe relative path in release manifest: $RelativePath"
    }

    $fullRoot = [IO.Path]::GetFullPath($Root).TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
    $relativeNative = $RelativePath -replace "/", [IO.Path]::DirectorySeparatorChar
    $fullPath = [IO.Path]::GetFullPath((Join-Path $Root $relativeNative))
    if (-not $fullPath.StartsWith($fullRoot, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Release manifest path escapes the staging directory: $RelativePath"
    }
    return $fullPath
}

Write-Host "OncoPrecision local-first deployment" -ForegroundColor Cyan
Write-Host "Channel: $Channel"

$release = Get-ReleaseForChannel
$zipAsset = $release.assets | Where-Object { $_.name -match "-windows\.zip$" } | Select-Object -First 1
if (-not $zipAsset) { throw "The selected release does not contain a Windows deployment bundle." }
$checksumAsset = $release.assets | Where-Object { $_.name -eq ($zipAsset.name + ".sha256") } | Select-Object -First 1
if (-not $checksumAsset) { throw "The selected release does not contain the bundle SHA-256 sidecar." }

$tempRoot = Join-Path ([IO.Path]::GetTempPath()) ("OncoPrecision-" + [guid]::NewGuid().ToString("N"))
$null = New-Item -ItemType Directory -Path $tempRoot -Force
try {
    $zipPath = Join-Path $tempRoot $zipAsset.name
    $checksumPath = Join-Path $tempRoot ($zipAsset.name + ".sha256")
    Invoke-WebRequest -Uri $zipAsset.browser_download_url -Headers @{ "User-Agent" = $apiHeaders["User-Agent"] } -OutFile $zipPath
    Invoke-WebRequest -Uri $checksumAsset.browser_download_url -Headers @{ "User-Agent" = $apiHeaders["User-Agent"] } -OutFile $checksumPath

    $expectedHash = ((Get-Content -LiteralPath $checksumPath -Raw).Trim() -split "\s+")[0].ToLowerInvariant()
    $actualHash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($expectedHash -notmatch "^[0-9a-f]{64}$" -or $actualHash -ne $expectedHash) {
        throw "Release archive SHA-256 verification failed."
    }

    $stagingRoot = Join-Path $tempRoot "bundle"
    Expand-Archive -LiteralPath $zipPath -DestinationPath $stagingRoot -Force
    $manifestPath = Join-Path $stagingRoot "bundle-manifest.json"
    if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) { throw "The release bundle manifest is missing." }
    $manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
    if ($manifest.product -ne "OncoPrecision" -or $manifest.schema_version -ne 1) {
        throw "Unsupported or invalid release manifest."
    }
    if ($manifest.target.operating_system -ne "Windows" -or $manifest.target.python -ne ">=3.11") {
        throw "The release target metadata is not compatible with this installer."
    }
    if ($manifest.data_policy.patient_images_included -ne $false -or
        $manifest.data_policy.dicom_pixel_data_included -ne $false -or
        $manifest.data_policy.credentials_or_dua_included -ne $false) {
        throw "The release bundle violates the no-patient-data distribution policy."
    }

    foreach ($entry in $manifest.files) {
        $filePath = Assert-ContainedPath -Root $stagingRoot -RelativePath $entry.path
        if (-not (Test-Path -LiteralPath $filePath -PathType Leaf)) {
            throw "A file declared in the release manifest is missing: $($entry.path)"
        }
        $actualFileHash = (Get-FileHash -LiteralPath $filePath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actualFileHash -ne $entry.sha256.ToLowerInvariant()) {
            throw "File integrity check failed: $($entry.path)"
        }
        if ((Get-Item -LiteralPath $filePath).Length -ne [long]$entry.size_bytes) {
            throw "File size check failed: $($entry.path)"
        }
    }

    $wheelEntries = @($manifest.files | Where-Object { $_.path -match "^wheels/oncoprecision-.+\.whl$" })
    if ($wheelEntries.Count -ne 1) { throw "The bundle must contain exactly one OncoPrecision wheel." }

    $tag = [string]$release.tag_name
    $safeTag = $tag -replace "[^A-Za-z0-9._-]", "_"
    $releaseRoot = Join-Path $InstallRoot ("releases\" + $safeTag)
    $null = New-Item -ItemType Directory -Path $releaseRoot -Force

    foreach ($entry in $manifest.files) {
        $sourcePath = Assert-ContainedPath -Root $stagingRoot -RelativePath $entry.path
        $destinationPath = Assert-ContainedPath -Root $releaseRoot -RelativePath $entry.path
        $destinationDirectory = Split-Path -Parent $destinationPath
        $null = New-Item -ItemType Directory -Path $destinationDirectory -Force
        Copy-Item -LiteralPath $sourcePath -Destination $destinationPath -Force
    }
    Copy-Item -LiteralPath $manifestPath -Destination (Join-Path $releaseRoot "bundle-manifest.json") -Force

    $venv = Join-Path $releaseRoot ".venv"
    $venvPython = Join-Path $venv "Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
        $python = Get-CompatiblePython
        $pythonArgs = @($python.Prefix) + @("-m", "venv", $venv)
        & $python.Command @pythonArgs
        if ($LASTEXITCODE -ne 0) { throw "Could not create the isolated Python environment." }
    }

    $wheelPath = Join-Path $releaseRoot ($wheelEntries[0].path -replace "/", [IO.Path]::DirectorySeparatorChar)
    & $venvPython -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed." }
    & $venvPython -m pip install $wheelPath
    if ($LASTEXITCODE -ne 0) { throw "OncoPrecision wheel installation failed." }

    if (-not $SkipRemoteData) {
        & $venvPython -m pip install "physionet>=0.11,<0.12"
        if ($LASTEXITCODE -ne 0) { throw "The optional PhysioNet connector installation failed." }
    }
    if ($InstallTraining) {
        & $venvPython -m pip install "torch>=2.5,<3"
        if ($LASTEXITCODE -ne 0) { throw "The optional training dependency installation failed." }
    }
    if ($InstallDetection) {
        & $venvPython -m pip install "torch>=2.5,<2.6" "torchvision>=0.20,<0.21"
        if ($LASTEXITCODE -ne 0) { throw "The optional detection dependency installation failed." }
    }

    $cli = Join-Path $venv "Scripts\oncoprecision.exe"
    $streamingCli = Join-Path $venv "Scripts\oncoprecision-streaming.exe"
    if (-not (Test-Path -LiteralPath $cli) -or -not (Test-Path -LiteralPath $streamingCli)) {
        throw "The installed package is missing its expected command-line entry points."
    }
    & $cli --version
    if ($LASTEXITCODE -ne 0) { throw "OncoPrecision CLI smoke test failed." }
    & $streamingCli --help | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "OncoPrecision streaming CLI smoke test failed." }

    $configDirectory = Join-Path $InstallRoot "config"
    $null = New-Item -ItemType Directory -Path $configDirectory -Force
    $exampleConfig = Join-Path $releaseRoot "examples\autonomous-worker.config.example.json"
    $privateExample = Join-Path $configDirectory "worker.config.example.json"
    if (-not (Test-Path -LiteralPath $privateExample)) {
        Copy-Item -LiteralPath $exampleConfig -Destination $privateExample
    }

    $installRecord = [ordered]@{
        product = "OncoPrecision"
        channel = $Channel
        release_tag = $tag
        version = $manifest.version
        git_commit = $manifest.git_commit
        installed_at_utc = [DateTime]::UtcNow.ToString("o")
        release_directory = $releaseRoot
        python_environment = $venv
        patient_data_downloaded = $false
        worker_started = $false
    }
    $installRecord | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $releaseRoot "install-record.json") -Encoding UTF8

    Write-Host ""
    Write-Host "INSTALLATION COMPLETE" -ForegroundColor Green
    Write-Host "Release: $tag"
    Write-Host "Path: $releaseRoot"
    Write-Host "Python environment: $venv"
    Write-Host "Worker: not started; configure governance and an active verified run first."
    Write-Host "Example config (template only): $privateExample"
    Write-Host ""
    Write-Host "Inspect commands:"
    Write-Host ('  & "' + $cli + '" --help')
    Write-Host ('  & "' + $streamingCli + '" --help')
    Write-Host "No patient DICOM files or source dataset archives were downloaded."
}
finally {
    Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
}
