[CmdletBinding()]
param(
 [string]$RepositoryPath=(Join-Path $HOME "Oncoprecision"),
 [string]$DatasetRecordPath=(Join-Path $env:LOCALAPPDATA "OncoPrecision\\MammoMXRemote\\governance\\mammo-mx.dataset-record.json"),
 [string]$IdentityKeyPath=(Join-Path $env:LOCALAPPDATA "OncoPrecision\\MammoMXRemote\\secrets\\mammo-mx-identity-key.bin"),
 [Parameter(Mandatory=$true)][string]$IdentityKeyVersion,
 [string]$StateRoot=(Join-Path $env:LOCALAPPDATA "OncoPrecision\MammoMXRemote"),
 [string]$ProtocolSnapshotPath="docs/research/protocol-freezes/bcqe-fcm-exploratory-protocol-v1/1.0.0/protocol.json",
 [string]$ExperimentId="mammo-mx-fcm-v1",
 [int]$Seed=20261214,
 [int]$MaxImagesPerInvocation=100,
 [int]$MaxAuditInvocations=250,
 [long]$CacheMaxBytes=2147483648,
 [switch]$AuditOnly
)
Set-StrictMode -Version Latest
$ErrorActionPreference="Stop"
$script:Branch="integration/mammo-mx-remote-runtime-main-20261222"
$script:RepoUrl="https://github.com/angelitous/Oncoprecision.git"

function Assert-External([string]$Path,[string]$Name,[switch]$MustExist) {
 $p=[IO.Path]::GetFullPath($Path)
 $prefix=$script:RepositoryPath.TrimEnd([IO.Path]::DirectorySeparatorChar,[IO.Path]::AltDirectorySeparatorChar)+[IO.Path]::DirectorySeparatorChar
 if($p.Equals($script:RepositoryPath,[StringComparison]::OrdinalIgnoreCase) -or $p.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase)){throw "$Name must be outside the Git checkout."}
 if($MustExist -and -not (Test-Path -LiteralPath $p -PathType Leaf)){throw "$Name file not found."}
 if(Test-Path -LiteralPath $p){$i=Get-Item -LiteralPath $p -Force;if(($i.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne  0){throw "$Name cannot be a symlink/reparse point."}}
 return $p
}
function Invoke-JsonModule([string]$Module,[string[]]$CliArgs,[int[]]$Allowed=@(0)) {
 $out=& $script:PythonExe -m $Module @CliArgs 2>&1
 $code=$LASTEXITCODE
 $raw=(($out|ForEach-Object{"$_"})-join [Environment]::NewLine).Trim()
 if([string]::IsNullOrWhiteSpace($raw)){throw "$Module returned no JSON report (exit $code)."}
 try{$r=ConvertFrom-Json -InputObject $raw -ErrorAction Stop}catch{throw "$Module returned invalid JSON: $raw"}
 if($Allowed -notcontains $code){$why=if($r.reason_code){$r.reason_code}else{$r.status};throw "$Module failed ($code): $why"}
 return $r
}
function Write-State([hashtable]$Data){
 $p=Join-Path $script:StateRoot "operator-state.json";$t="$p.tmp"
 $Data|ConvertTo-Json -Depth 20|Set-Content -LiteralPath $t -Encoding UTF8
 Move-Item -LiteralPath $t -Destination $p -Force
}
function Bootstrap-Repo {
 if(-not (Get-Command git -ErrorAction SilentlyContinue)){throw "Git for Windows is required."}
 if(-not (Test-Path -LiteralPath $script:RepositoryPath)){
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $script:RepositoryPath)|Out-Null
  & git clone --branch $script:Branch --single-branch $script:RepoUrl $script:RepositoryPath
  if($LASTEXITCODE -ne  0){throw "Could not clone the integration branch."}
 }
 if(-not (Test-Path -LiteralPath (Join-Path $script:RepositoryPath ".git"))){throw "RepositoryPath is not a Git checkout."}
 $script:RepositoryPath=(Resolve-Path -LiteralPath $script:RepositoryPath).Path
 $dirty=& git -C $script:RepositoryPath status --porcelain
 if(-not [string]::IsNullOrWhiteSpace(($dirty -join ""))){throw "Git checkout is dirty; commit or stash changes first."}
 & git -C $script:RepositoryPath fetch origin $script:Branch
 if($LASTEXITCODE -ne  0){throw "Git fetch failed."}
 $current=(& git -C $script:RepositoryPath branch --show-current).Trim()
 if($current -ne  $script:Branch){
  $local=& git -C $script:RepositoryPath branch --list $script:Branch
  if([string]::IsNullOrWhiteSpace(($local -join ""))){& git -C $script:RepositoryPath checkout --track -b $script:Branch ("origin/"+$script:Branch)}
  else{& git -C $script:RepositoryPath checkout $script:Branch}
  if($LASTEXITCODE -ne  0){throw "Could not switch branch."}
 }
 & git -C $script:RepositoryPath pull --ff-only origin $script:Branch
 if($LASTEXITCODE -ne  0){throw "Branch update was not fast-forward; no local history overwritten."}
 $dirty=& git -C $script:RepositoryPath status --porcelain
 if(-not [string]::IsNullOrWhiteSpace(($dirty -join ""))){throw "Checkout changed during bootstrap."}
 $script:Commit=(& git -C $script:RepositoryPath rev-parse HEAD).Trim()
 Write-Host "Branch: $script:Branch | Commit: $script:Commit"
}
function Initialize-Python {
 $venv=Join-Path $script:StateRoot ".venv";$exe=Join-Path $venv "Scripts\python.exe"
 if(-not (Test-Path -LiteralPath $exe -PathType Leaf)){
  $ok=$false
  if(Get-Command py -ErrorAction SilentlyContinue){
   foreach($candidate in @("-3.14","-3.13","-3.12","-3.11")){
    & py $candidate -m venv $venv 2>$null
    if($LASTEXITCODE -eq 0){$ok=$true;break}
   }
  }
  if(-not $ok){
   if(-not (Get-Command python -ErrorAction SilentlyContinue)){throw "Python 3.11+ is required."}
   & python -m venv $venv
   if($LASTEXITCODE -ne 0){throw "venv creation failed."}
  }
 }
 $script:PythonExe=$exe
 if(-not (Test-Path -LiteralPath $exe)){throw "Python virtual environment missing."}
 $v=(& $exe -c "import sys;print(f'{sys.version_info.major}.{sys.version_info.minor}')").Trim()
 $parts=$v.Split(".")
 if([int]$parts[0] -lt  3 -or ([int]$parts[0] -eq  3 -and [int]$parts[1] -lt  11)){throw "Python 3.11+ required; found $v."}
 & $exe -m pip install --upgrade pip
 if($LASTEXITCODE -ne  0){throw "pip upgrade failed."}
 Push-Location $script:RepositoryPath
 try{& $exe -m pip install -e ".";if($LASTEXITCODE -ne  0){throw "Editable install failed."}}finally{Pop-Location}
}
function Get-Audit {
 $base=$script:AuditDir
 $files=@("bcqe_density_dataset_manifest.json","bcqe_density_audit_report.json","mammo_mx_remote_audit_receipt.json","mammo_mx_acquisition_manifest.json","mammo_mx_audit_implementation_manifest.json","mammo_mx_audit_execution_config.json")
 foreach($f in $files){if(-not (Test-Path -LiteralPath (Join-Path $base $f) -PathType Leaf)){return $null}}
 try{$m=Get-Content -LiteralPath (Join-Path $base $files[0])-Raw|ConvertFrom-Json;$r=Get-Content -LiteralPath (Join-Path $base $files[1])-Raw|ConvertFrom-Json;$q=Get-Content -LiteralPath (Join-Path $base $files[2])-Raw|ConvertFrom-Json}catch{return $null}
 $ok=($q.status -eq  "COMPLETED" -and $r.status -in  @("AUDITED","CLASS_COVERAGE_INCOMPLETE") -and $r.remote_fcm_eligible -eq  $true -and $q.remote_fcm_eligible -eq  $true -and $m.full_cohort_archive_coverage -eq  $true -and $q.full_cohort_archive_coverage -eq  $true -and $m.manifest_sha256 -eq $r.manifest_sha256 -and $m.manifest_sha256 -eq $q.manifest_sha256 -and $m.entries.Count -gt  0 -and $r.decoded_image_count -eq  $m.entries.Count -and $q.completed_image_count -eq  $m.entries.Count)
 if(-not $ok){return $null}
 return @{manifest_sha256=[string]$m.manifest_sha256;image_count=[int]$m.entries.Count}
}
function Invoke-Audit {
 $found=Get-Audit
 if($null -ne  $found){Write-Host "Reusing complete remote AIME audit ($($found.image_count) images).";return $found}
 $pre=Invoke-JsonModule "oncoprecision.datasets.remote_audit_cli" @("--timeout-seconds","45","--report-json",(Join-Path $script:StateRoot "reports\mammo-mx-range-preflight.json"))
 if($pre.status -ne  "PASS"){throw "Range preflight blocked: $($pre.reason_code)."}
 Write-Host "Thirteen HTTP Range probes passed; no complete ZIP download."
 $previous=-1
 for($n=1;$n -le  $script:MaxAuditInvocations;$n++){
  $r=Invoke-JsonModule "oncoprecision.datasets.remote_audit_cli" @("--execute-audit","--timeout-seconds","45","--dataset-record",$script:DatasetRecordPath,"--identity-key-file",$script:IdentityKeyPath,"--identity-key-version",$script:IdentityKeyVersion,"--catalog-db",(Join-Path $script:StateRoot "state\mammo-mx-remote-catalog.sqlite3"),"--cache-root",(Join-Path $script:StateRoot "cache\range-members"),"--cache-max-bytes",[string]$script:CacheMaxBytes,"--journal-db",(Join-Path $script:StateRoot "state\mammo-mx-audit-journal.sqlite3"),"--output-dir",$script:AuditDir,"--max-images-per-invocation",[string]$script:MaxImagesPerInvocation,"--report-json",(Join-Path $script:StateRoot "reports\mammo-mx-audit-last-invocation.json")) @(0,2)
  if($r.status -in  @("AUDITED","CLASS_COVERAGE_INCOMPLETE")){$a=Get-Audit;if($null -eq  $a){throw "Audit completion failed cross-file verification."};Write-Host "Remote audit complete: $($a.image_count) images.";return $a}
  if($r.status -ne  "PARTIAL"){throw "Remote AIME audit blocked: $($r.reason_code)."}
  $done=[int]$r.completed_image_count
  Write-Host "Audit batch $n/$($script:MaxAuditInvocations): $done done; $($r.remaining_image_count) remaining."
  if($done -le  $previous -and [int]$r.newly_completed_image_count -eq  0){throw "Remote audit made no progress; stopping with journal/cache preserved."}
  $previous=$done
 }
 throw "Audit invocation cap reached; rerun with the same inputs to resume the source audit. This does not resume an interrupted BCQE cohort-training attempt."
}
function Invoke-Split($Audit) {
 $path=Join-Path $script:StateRoot "governance\$($script:ExperimentId)-patient-split.json";$side="$path.audit.json"
 if(Test-Path -LiteralPath $path -PathType Leaf){
  $s=Get-Content -LiteralPath $path -Raw|ConvertFrom-Json
  if($s.dataset_manifest_sha256 -ne  $Audit.manifest_sha256 -or $s.split_unit -ne  "PATIENT" -or $s.split_strategy -ne  "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST" -or $s.sealed_test_policy -ne  "NO_TEST_ACCESS_BEFORE_FREEZE"){throw "Existing immutable split is for another source/policy; choose a new ExperimentId."}
  if(-not (Test-Path -LiteralPath $side -PathType Leaf)){throw "Existing split audit sidecar missing; will not overwrite."}
  return $path
 }
 $r=Invoke-JsonModule "oncoprecision.datasets.remote_split_cli" @("--dataset-manifest",(Join-Path $script:AuditDir "bcqe_density_dataset_manifest.json"),"--audit-report",(Join-Path $script:AuditDir "bcqe_density_audit_report.json"),"--audit-receipt",(Join-Path $script:AuditDir "mammo_mx_remote_audit_receipt.json"),"--acquisition-manifest",(Join-Path $script:AuditDir "mammo_mx_acquisition_manifest.json"),"--implementation-manifest",(Join-Path $script:AuditDir "mammo_mx_audit_implementation_manifest.json"),"--execution-config",(Join-Path $script:AuditDir "mammo_mx_audit_execution_config.json"),"--output",$path,"--audit-output",$side,"--split-id","$($script:ExperimentId)-split","--seed",[string]$script:Seed,"--minimum-patients","20","--repository-root",$script:RepositoryPath)
 if($r.status -ne  "CREATED" -or $r.dicom_pixels_opened -ne  $false -or $r.test_pixels_accessed -ne  $false){throw "Patient split validation failed."}
 Write-Host "Patient split created: $($r.patient_count) patients."
 return $path
}
function Get-Registry {
 $code="import json,sys; from oncoprecision.experiments.registry import ExperimentRegistry; print(json.dumps(ExperimentRegistry(sys.argv[1]).verify(sys.argv[2]),sort_keys=True,allow_nan=False))"
 $out=& $script:PythonExe -c $code $script:RegistryDb $script:ExperimentId 2>&1
 $raw=(($out|ForEach-Object{"$_"})-join [Environment]::NewLine).Trim()
 if($LASTEXITCODE -ne  0 -or [string]::IsNullOrWhiteSpace($raw)){throw "Registry verification failed."}
 return (ConvertFrom-Json -InputObject $raw -ErrorAction Stop)
}
function Prepare-Experiment([string]$Split) {
 $protocolFull=if([IO.Path]::IsPathRooted($script:ProtocolSnapshotPath)){$script:ProtocolSnapshotPath}else{Join-Path $script:RepositoryPath $script:ProtocolSnapshotPath}
 if(-not (Test-Path -LiteralPath $protocolFull -PathType Leaf)){
  Write-State @{status="BLOCKED_PROTOCOL_NOT_FROZEN";experiment_id=$script:ExperimentId;dataset_manifest_sha256=(Get-Audit).manifest_sha256;split_manifest=$Split;training_started=$false}
  Write-Host "AUDIT AND SPLIT COMPLETE. Training remains blocked: no authorized FROZEN protocol snapshot/receipt."
  Write-Host 'Only the authorized approver may freeze: oncoprecision research freeze-protocol --protocol docs/research/pathways/bcqe-composition/FCM_PROTOCOL.json --repo-root . --source-commit (git rev-parse HEAD) --rationale "ACTUAL_APPROVED_RATIONALE" --approver-role "ACTUAL_APPROVER_ROLE" --status FROZEN'
  return $null
 }
 $p=Get-Content -LiteralPath $protocolFull -Raw|ConvertFrom-Json
 if($p.protocol_id -ne  "bcqe-fcm-exploratory-protocol-v1" -or $p.pathway_id -ne  "bcqe-composition" -or $p.status -notin  @("FROZEN","PREREGISTERED")){Write-Host "Protocol is not frozen. No training started.";return $null}
 $dir=Join-Path $script:RepositoryPath ".oncoprecision\remote-bcqe-experiments\$($script:ExperimentId)"
 $mp=".oncoprecision/remote-bcqe-experiments/$($script:ExperimentId)/experiment-manifest.json"
 $bp=".oncoprecision/remote-bcqe-experiments/$($script:ExperimentId)/experiment.bundle.json"
 $mf=Join-Path $dir "experiment-manifest.json";$bf=Join-Path $dir "experiment.bundle.json"
 if((Test-Path $mf) -xor (Test-Path $bf)){throw "Partial experiment bundle exists; preserve and use a new ExperimentId."}
 if(-not (Test-Path $mf)){
  $r=Invoke-JsonModule "oncoprecision.experiments.remote_bundle_cli" @("prepare","--repository-root",$script:RepositoryPath,"--dataset-record",$script:DatasetRecordPath,"--audit-output-dir",$script:AuditDir,"--split-manifest",$Split,"--protocol-snapshot",$script:ProtocolSnapshotPath,"--experiment-id",$script:ExperimentId,"--seed",[string]$script:Seed,"--samples-per-patient","64","--minimum-patients","20","--cache-retention-policy","EVICT_AFTER_USE","--output-root",".oncoprecision/remote-bcqe-experiments")
  if($r.status -ne  "PREPARED"){throw "Experiment bundle preparation failed: $($r.reason_code)."}
 }
 $common=@("--repository-root",$script:RepositoryPath,"--dataset-record",$script:DatasetRecordPath,"--audit-output-dir",$script:AuditDir,"--split-manifest",$Split,"--manifest",$mp,"--bundle",$bp)
 $v=Invoke-JsonModule "oncoprecision.experiments.remote_bundle_cli" (@("validate")+$common)
 if($v.status -ne  "PASS" -or $v.test_pixels_accessed -ne  $false){throw "Remote bundle validation failed."}
 $null=Invoke-JsonModule "oncoprecision.experiments.remote_bundle_cli" (@("register")+$common+@("--registry-db",$script:RegistryDb))
 $reg=Get-Registry;$entry=$reg.experiments[0]
 if($reg.status -ne  "PASS" -or $null -eq  $entry){throw "Registry did not verify bundle registration."}
 $startedNow=$false
 if($entry.last_event_type -eq  "BUNDLE_VERIFIED"){
  $null=Invoke-JsonModule "oncoprecision.experiments.remote_bundle_cli" (@("start")+$common+@("--registry-db",$script:RegistryDb,"--run-id","$($script:ExperimentId)-run","--runner","oncoprecision-remote-bcqe","--host-class","local-windows"))
  $startedNow=$true
  $reg=Get-Registry;$entry=$reg.experiments[0]
 }
 if($entry.last_event_type -eq "RUN_STARTED" -and -not $startedNow){
  if(-not $entry.run_id -or $entry.run_id -ne "$($script:ExperimentId)-run"){throw "Existing RUN_STARTED event is not bound to this experiment's expected run ID."}
  Write-Host "Resuming the same active Experiment Registry run. The Python operator will verify campaign identity and every persisted per-image artifact before reuse."
 }
 if($entry.last_event_type -notin @("RUN_STARTED","RUN_COMPLETED")){throw "Immutable Registry run is in state $($entry.last_event_type); refusing restart."}
 return @{manifest=$mp;bundle=$bp;protocol=($script:ProtocolSnapshotPath -replace "\\","/");entry=$entry;started_now=$startedNow}
}
try {
 $script:RepositoryPath=[IO.Path]::GetFullPath($RepositoryPath)
 $script:StateRoot=[IO.Path]::GetFullPath($StateRoot)
 $script:DatasetRecordPath=[IO.Path]::GetFullPath($DatasetRecordPath)
 $script:IdentityKeyPath=[IO.Path]::GetFullPath($IdentityKeyPath)
 $script:IdentityKeyVersion=$IdentityKeyVersion;$script:ProtocolSnapshotPath=$ProtocolSnapshotPath;$script:ExperimentId=$ExperimentId
 $script:Seed=$Seed;$script:MaxImagesPerInvocation=$MaxImagesPerInvocation;$script:MaxAuditInvocations=$MaxAuditInvocations;$script:CacheMaxBytes=$CacheMaxBytes
 if($ExperimentId -notmatch  '^[a-z0-9]+(?:-[a-z0-9]+)*$' -or $ExperimentId.Length -gt  70){throw "ExperimentId must be lowercase kebab-case, max 70 characters."}
 if($Seed -lt  0 -or $MaxImagesPerInvocation -lt  1 -or $MaxAuditInvocations -lt  1 -or $CacheMaxBytes -lt  1){throw "Invalid seed/batch/cache limits."}
 if([string]::IsNullOrWhiteSpace($IdentityKeyVersion)){throw "IdentityKeyVersion cannot be blank."}
 if(-not (Test-Path -LiteralPath $script:StateRoot)){New-Item -ItemType Directory -Force -Path $script:StateRoot|Out-Null}
 $script:StateRoot=(Resolve-Path -LiteralPath $script:StateRoot).Path
 $null=Assert-External $script:StateRoot "StateRoot"
 Bootstrap-Repo
 $script:DatasetRecordPath=Assert-External $script:DatasetRecordPath "DatasetRecord" -MustExist
 $script:IdentityKeyPath=Assert-External $script:IdentityKeyPath "IdentityKey" -MustExist
 $key=[IO.File]::ReadAllBytes($script:IdentityKeyPath);if($key.Length -lt  32){throw "Identity key must be at least 32 bytes."};[Array]::Clear($key,0,$key.Length)
 $script:AuditDir=Join-Path $script:StateRoot "runs\mammo-mx-remote-audit"
 $script:RegistryDb=Join-Path $script:StateRoot "state\experiments.sqlite3"
 $dirs=@($script:AuditDir,(Join-Path $script:StateRoot "state"),(Join-Path $script:StateRoot "cache\range-members"),(Join-Path $script:StateRoot "reports"),(Join-Path $script:StateRoot "governance"),(Join-Path $script:StateRoot "runs"),(Join-Path $script:StateRoot "runs\experiments"))
 foreach($d in $dirs){if(-not (Test-Path -LiteralPath $d)){New-Item -ItemType Directory -Force -Path $d|Out-Null};$null=Assert-External $d "Runtime directory"}
 Initialize-Python
 Write-Host "Bounded cache: $CacheMaxBytes bytes."
 $audit=Invoke-Audit
 if($AuditOnly){Write-State @{status="AUDIT_COMPLETE";experiment_id=$ExperimentId;image_count=$audit.image_count;dataset_manifest_sha256=$audit.manifest_sha256};Write-Host "Audit complete. No training attempted.";exit 0}
 $split=Invoke-Split $audit
 $setup=Prepare-Experiment $split
 if($null -eq  $setup){exit 2}
 $runRoot=Join-Path $script:StateRoot "runs\experiments\$ExperimentId"
 if(-not (Test-Path $runRoot)){New-Item -ItemType Directory -Force -Path $runRoot|Out-Null}
 $null=Assert-External $runRoot "Experiment run root"
 if($setup.entry.last_event_type -eq  "RUN_COMPLETED"){if($setup.entry.status -ne  "PASS" -or $setup.entry.results_recorded -ne  $true){throw "Registry completion is not verified."};Write-Host "Run already completed and verified; no second run created.";exit 0}
 $report=Join-Path $script:StateRoot "reports\$ExperimentId-remote-bcqe-report.json"
 $r=Invoke-JsonModule "oncoprecision.training.remote_bcqe_cli" @("--execute-bcqe","--timeout-seconds","45","--repository-root",$script:RepositoryPath,"--dataset-record",$script:DatasetRecordPath,"--identity-key-file",$script:IdentityKeyPath,"--identity-key-version",$script:IdentityKeyVersion,"--catalog-db",(Join-Path $script:StateRoot "state\mammo-mx-remote-catalog.sqlite3"),"--cache-root",(Join-Path $script:StateRoot "cache\range-members"),"--cache-max-bytes",[string]$CacheMaxBytes,"--journal-db",(Join-Path $script:StateRoot "state\mammo-mx-audit-journal.sqlite3"),"--audit-output-dir",$script:AuditDir,"--frozen-split-manifest",$split,"--experiment-registry-db",$script:RegistryDb,"--experiment-id",$ExperimentId,"--run-root",$runRoot,"--bundle-path",$setup.bundle,"--protocol-snapshot",$setup.protocol,"--report-json",$report) @(0,2)
 if($r.status -notin  @("RESULTS_RECORDED","COMPLETED","PASS")){throw "Remote BCQE execution did not complete: $($r.reason_code)."}
 $final=Get-Registry;$entry=$final.experiments[0]
 if($final.status -ne  "PASS" -or $entry.last_event_type -ne  "RUN_COMPLETED" -or $entry.results_recorded -ne  $true){throw "The canonical Registry did not verify RUN_COMPLETED."}
 Write-State @{status="COMPLETED";experiment_id=$ExperimentId;registry_run_id=$entry.run_id;dataset_manifest_sha256=$audit.manifest_sha256;report=$report;run_root=$runRoot;commit=$script:Commit;registry_status=$final.status;test_pixels_accessed=$false;whole_archive_downloaded=$false;clinical_use_authorized=$false}
 Write-Host "REMOTE BCQE COMPLETE. Registry PASS. TEST pixels: NOT ACCESSED. Clinical use: NOT AUTHORIZED."
}
catch {Write-Error ("ONCOPRECISION STOPPED: "+$_.Exception.Message);exit 1}
