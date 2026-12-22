[CmdletBinding()]
param(
 [Parameter(Mandatory=$true)][string]$DataRoot,
 [string]$Workspace = (Join-Path $env:LOCALAPPDATA "OncoPrecision"),
 [string]$RepositoryRoot = (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
)
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path $RepositoryRoot).Path
$data = (Resolve-Path $DataRoot).Path
if (-not (Test-Path (Join-Path $data "Metadata.csv") -PathType Leaf)) { throw "MAMMO_MX_METADATA_MISSING" }
if (-not (Test-Path (Join-Path $data "mammo_mx_acquisition_manifest.json") -PathType Leaf)) { throw "MAMMO_MX_ACQUISITION_MANIFEST_MISSING" }
if ($data.StartsWith($repo, [StringComparison]::OrdinalIgnoreCase)) { throw "DATA_ROOT_MUST_BE_OUTSIDE_REPOSITORY" }
New-Item -ItemType Directory -Force -Path $Workspace, (Join-Path $Workspace "governance"), (Join-Path $Workspace "state"), (Join-Path $Workspace "protocols"), (Join-Path $Workspace "runs") | Out-Null
$gov = Join-Path $Workspace "governance"
Copy-Item (Join-Path $repo "examples/mammo-mx-dataset-record-template.json") (Join-Path $gov "mammo-mx.dataset-record.json") -Force
Copy-Item (Join-Path $repo "examples/mammo-mx-density-evidence-template.json") (Join-Path $gov "mammo-mx-density-evidence.json") -Force
Copy-Item (Join-Path $repo "docs/research/pathways/bcqe-composition/DENSITY_AGREEMENT_PROTOCOL.json") (Join-Path $Workspace "protocols/mammo-mx-density-protocol.DRAFT.json") -Force
$config = [ordered]@{
 schema_version = "1.0"; supervisor_id = "oncoprecision-local-research-supervisor"
 repository_root = $repo; state_db = (Join-Path $Workspace "state/campaigns.sqlite3")
 poll_seconds = 900; lease_seconds = 14400; max_attempts = 3
 datasets = @([ordered]@{
  dataset_id = "mammo-mx-17740027"; data_root = $data
  dataset_record_path = (Join-Path $gov "mammo-mx.dataset-record.json")
  evidence_path = (Join-Path $gov "mammo-mx-density-evidence.json")
  identity_key_env = "ONCOPRECISION_IDENTITY_KEY"
  tasks = @([ordered]@{
   task_id = "bcqe-reader-density-agreement"
   manifest_path = (Join-Path $data "bcqe_density_dataset_manifest.json")
   split_manifest_path = (Join-Path $Workspace "state/mammo-mx-density-split.json")
   protocol_path = (Join-Path $Workspace "protocols/mammo-mx-density-protocol.frozen.json")
   output_root = (Join-Path $Workspace "runs"); auto_audit_mammo_mx = $true
   training_parameters = [ordered]@{ image_size=512; batch_size=8; max_epochs=30; patience=7; learning_rate=0.001; weight_decay=0.0001; label_smoothing=0.03; seed=20261222; bootstrap_draws=1000 }
   compatibility_registry_path = $null; adapter_registry_path = $null
  })
 })
}
$configJson = $config | ConvertTo-Json -Depth 20
$configPath = Join-Path $Workspace "local-supervisor.json"
[System.IO.File]::WriteAllText($configPath, $configJson + [Environment]::NewLine, (New-Object System.Text.UTF8Encoding($false)))
$keyBytes = New-Object byte[] 32
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($keyBytes)
$rng.Dispose()
$key = [Convert]::ToBase64String($keyBytes)
[Environment]::SetEnvironmentVariable("ONCOPRECISION_IDENTITY_KEY", $key, "User")
$env:ONCOPRECISION_IDENTITY_KEY = $key
Write-Host "LOCAL WORKSPACE CREATED: $Workspace"
Write-Host "A 256-bit HMAC key was generated and stored in the Windows user environment."
Write-Host "Complete DatasetRecord and evidence JSON only from actual institutional documents."
Write-Host "Do not set governance booleans true without review by the responsible authority."
Write-Host "After PI review, freeze the DRAFT protocol to protocols/mammo-mx-density-protocol.frozen.json."
Write-Host 'Install: python -m pip install -e ".[dev,training]"'
Write-Host "Validate: pytest"
Write-Host ("Run once: oncoprecision-supervisor run --config " + (Join-Path $Workspace "local-supervisor.json") + " --once")
Write-Host "All governance, source, split and frozen-protocol gates remain fail-closed."
