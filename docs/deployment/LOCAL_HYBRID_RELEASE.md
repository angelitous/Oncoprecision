# OncoPrecision — Automatic local-first deployment

**Status:** release automation under integration; this distribution process does not claim clinical deployment.
**Architecture:** hybrid, local-first. Local/institutional machines own image processing, source DICOM, identity, governance evidence, experiments and durable artifacts.

## 1. What is deployed

GitHub Actions builds the Python wheel and a Windows installation bundle from a single Git commit. The bundle contains:

- the OncoPrecision wheel and its declared runtime dependencies;
- the canonical pipeline and operational streaming/storage documentation;
- the existing autonomous-worker configuration template;
- the release installer and deployment quickstart;
- a manifest with SHA-256 and byte size for every bundled file;
- an external SHA-256 checksum for the ZIP itself.

The release channel is selected from the source branch:

| Branch | Release channel | Purpose |
|---|---|---|
| deploy/hybrid-local-release-automation-20261215 | edge prerelease | Integration validation on the current feature line |
| main | stable release | Stable installation after reviewed integration and merge |

Each edge build receives an immutable version-plus-commit tag. A stable release uses the project version from pyproject.toml; increment that version when preparing the next stable release. The workflow also supports manual dispatch from the same two branches.

## 2. Install on Windows

After the first edge release has been published, run from PowerShell:

    $installer = Join-Path $env:TEMP "Install-OncoPrecisionRelease.ps1"
    Invoke-WebRequest -Uri "https://raw.githubusercontent.com/angelitous/Oncoprecision/deploy/hybrid-local-release-automation-20261215/scripts/windows/Install-OncoPrecisionRelease.ps1" -OutFile $installer
    & $installer -Channel edge

After the deployment branch is integrated into main, use the main raw URL and -Channel stable.

The installer:
1. resolves the latest release for the selected channel;
2. downloads the ZIP and checksum sidecar;
3. verifies the archive SHA-256 before extraction;
4. checks manifest path containment, file sizes and per-file SHA-256 digests;
5. creates an isolated virtual environment under %LOCALAPPDATA%\OncoPrecision\releases\<tag>;
6. installs the wheel and, by default, the optional PhysioNet connector;
7. runs CLI smoke checks and copies the worker configuration example only when one does not already exist.

Python 3.11+ is required. The installer uses the Windows py launcher when available and prefers Python 3.11 because the current optional training/detection dependency constraints are designed around that runtime. Training and detection frameworks remain opt-in installer switches so the installer does not silently choose a CUDA build or change the NVIDIA driver.

Optional framework installation:

    & $installer -Channel edge -InstallTraining
    & $installer -Channel edge -InstallDetection

Select and validate the correct PyTorch/CUDA/driver combination for the machine before enabling GPU execution. Do not assume that installing PyTorch proves GPU availability.

## 3. Worker and dataset activation

Installing the release does **not** start a background worker. This is deliberate: a worker requires a private local configuration, an accepted DatasetRecord, current source-specific DUA/access evidence, the user's authenticated provider session, and an active verified Experiment Registry run.

The example configuration is copied to:

    %LOCALAPPDATA%\OncoPrecision\config\worker.config.example.json

Copy it to a private configuration file, replace placeholders and keep all governance material, keys, patient crosswalks and source files outside Git. Follow docs/research/STREAMING_ASSET_LIFECYCLE.md for the authorization and source-access sequence before requesting any image.

The data path remains selective:
- persistent catalog entries are references and provenance, not DICOM PixelData;
- a pathway requests only the specific authorized source asset it needs;
- the temporary raw-image cache is SHA-256 content-addressed, byte-capped and lease-protected;
- only eligible unleased cache copies may be evicted;
- run artifacts, metrics, manifests and selected checkpoints are retained separately and are not raw-cache cleanup targets;
- VinDr patient-level cohort training remains blocked until verified longitudinal patient grouping is established.

## 4. Data and security boundary

The release workflow must never upload patient data, DICOM/PixelData, credentials, patient crosswalks, DUA documents, private keys, local experiment databases or model checkpoints. GitHub Releases distribute software only.

No hosted DICOM archive, PACS, FHIR service, remote object store, production database, cloud inference endpoint or telemetry service is created by this workflow. Those remain separate architecture decisions requiring institutional requirements and security/privacy review. No PHI or image export is enabled by default.

## 5. Validation and rollback

Every bundle records the originating Git commit and has archive and per-file integrity checks. Each installation is isolated by release tag, so a previous local release remains available for rollback. The installer does not delete older releases or data directories.

The GitHub CI workflow remains responsible for tests, static analysis, package build and change traceability. The release workflow distributes only after a push to an eligible release branch or a manual dispatch. A green package workflow proves the software bundle is built and its integrity metadata is generated; it does not prove that a local GPU, PACS, institution, real dataset, scientific pathway or clinical workflow has been validated.

**OncoPrecision remains a research prototype, not a medical device and not for clinical use.**
