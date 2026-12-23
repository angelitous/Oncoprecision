# Mammo-MX remote FCM operator runbook

**Mode:** local-first execution with remote Zenodo HTTP Range retrieval.  
**Dataset:** Mammo-MX, Zenodo record 17740027, release 1.0.0.  
**Scope:** exploratory unsupervised BCQE FCM B0/B1.  
**Storage:** bounded local cache; example 2 GiB with EVICT_AFTER_USE.  
**TEST:** patient group hashes only; this route never opens TEST DICOM pixels.  
**Clinical use:** not authorized.

This runbook does not grant data-use rights, ethics approval or institutional authorization. The operator and responsible institution must establish those independently and keep the actual records outside Git.

## 0. One-command Windows operator

For Windows, the repository includes `scripts/windows/Run-OncoPrecisionMammoMXRemoteBCQE.ps1`. It bootstraps the integration branch, creates an isolated Python environment outside the checkout, installs the runtime package, runs the remote Range preflight, performs resumable bounded AIME auditing, creates the patient-grouped split, validates the frozen protocol, prepares and registers the experiment and invokes the remote BCQE executor.

Supply only the real accepted DatasetRecord and protected HMAC identity key. Both files must be outside Git; the key must be at least 32 bytes and its version must remain identical between audit and BCQE. The script does not manufacture data-use approval, ethics approval, a protocol freeze or a key. The default FCM protocol is still DRAFT, so a first run will normally finish the audit and split and then stop with `BLOCKED_PROTOCOL_NOT_FROZEN`. Once an authorized approver has genuinely frozen the protocol and committed its snapshot/receipt, rerun with the same paths and ExperimentId.

```powershell
$ErrorActionPreference = 'Stop'
$record = 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\governance\mammo-mx.dataset-record.json'
$key = 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\secrets\mammo-mx-identity-key.bin'
$runner = Join-Path $env:TEMP 'Run-OncoPrecisionMammoMXRemoteBCQE.ps1'
Invoke-WebRequest 'https://raw.githubusercontent.com/angelitous/Oncoprecision/integration/mammo-mx-remote-runtime-main-20261222/scripts/windows/Run-OncoPrecisionMammoMXRemoteBCQE.ps1' -OutFile $runner
Unblock-File -LiteralPath $runner
& $runner -RepositoryPath (Join-Path $HOME 'Oncoprecision') -DatasetRecordPath $record -IdentityKeyPath $key -IdentityKeyVersion 'mammo-mx-hmac-v1' -StateRoot 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\runtime' -ExperimentId 'mammo-mx-fcm-v1'
```

Replace the example paths and key version with the actual approved records. Runtime databases, downloaded DICOM members, audit outputs, split, Registry, reports and model artifacts stay under the external StateRoot. The source ZIP archives are not mirrored locally; the cache is bounded (2 GiB by default). `-AuditOnly` stops after the AIME audit. If an earlier BCQE run remains active but incomplete, rerun the operator with the same ExperimentId and paths. It reuses the same RUN_STARTED Registry run; the Python executor verifies the exact audit, split, protocol, bundle, code commit/tree, identity-key version and SHA-256 of every per-image artifact before reuse. It fails closed if any binding changes or the Registry run is already terminal. Never create a second Registry run to bypass an integrity failure.


## 1. Install

Run from a clean clone of the branch containing the remote runtime:

\`\`\`powershell
$ErrorActionPreference = 'Stop'
python -m venv .venv
. .\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev,training,detection]"
oncoprecision --help
oncoprecision-mammo-mx-audit --help
oncoprecision-mammo-mx-remote-split --help
oncoprecision-mammo-mx-remote-experiment --help
oncoprecision-supervisor --help
\`\`\`

Keep the repository on the system disk. Put the cache, run root, catalog, audit journal, Experiment Registry and campaign ledger on the external research-data volume. Never put source DICOM, Metadata.csv, identity keys, runtime databases, checkpoints or experiment outputs in Git.

## 2. One-command Windows operator

The integrated operator bootstraps the same integration branch, installs the package, resumes the bounded AIME audit, creates/validates the patient-only split, prepares/registers the bundle and executes the remote FCM campaign. It stops without training if the DatasetRecord, external evidence or frozen protocol is not ready. It also reuses the same active Registry run after an interruption only when all campaign bindings and per-image artifact hashes verify.

The default paths match the local MammoMXRemote runtime. Override the DatasetRecord path only if the accepted external record is stored elsewhere. Supply the exact identity-key version used by the earlier AIME/HMAC setup; do not invent a new value for an existing catalog.

```powershell
.\\scripts\\windows\\Run-OncoPrecisionMammoMXRemoteBCQE.ps1 -IdentityKeyVersion "REPLACE_WITH_THE_EXISTING_HMAC_KEY_VERSION"
```

The command does not approve or freeze the DRAFT research protocol. An authorized approver must complete that governance step separately before the run can start.

## 2. Governance and protocol freeze

Before creating a real-data bundle, require:
- DatasetRecord ACCEPTED for mammo-mx-17740027 version 1.0.0, with academic_research_use_gate=PASS.
- Actual rights/license, institutional authorization, privacy/de-identification and patient-linkage evidence reviewed by the responsible people.
- FCM pathway/protocol approval by the authorized research/institutional authority. FCM_PROTOCOL.json currently begins as DRAFT; software must not approve it.
- Freeze against the exact checked-out code commit.

Only the person authorized to approve this protocol should run the command below. The rationale and role must be truthful. The generated freeze receipt is hash-linked but is UNSIGNED; the software does not authenticate an external signature.

\`\`\`powershell
$sourceCommit = (git rev-parse HEAD).Trim()
oncoprecision research freeze-protocol --protocol docs/research/pathways/bcqe-composition/FCM_PROTOCOL.json --repo-root . --source-commit $sourceCommit --rationale "REPLACE_WITH_APPROVED_RATIONALE" --approver-role "REPLACE_WITH_ACTUAL_APPROVER_ROLE" --status FROZEN
\`\`\`

The snapshot is created under docs/research/protocol-freezes/bcqe-fcm-exploratory-protocol-v1/1.0.0/. A changed protocol needs a new version. Do not use PREREGISTERED unless there is a real public preregistration reference.

## 3. Remote Range preflight and resumable AIME audit

Set the real external paths. Use the same identity key and version on every invocation:

\`\`\`powershell
$repo = (Resolve-Path .).Path
$record = 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\governance\mammo-mx.dataset-record.json'
$key = 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\secrets\mammo-mx-identity-key.bin'
$keyVersion = 'mammo-mx-hmac-v1'
$catalog = 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\state\mammo-mx-remote-catalog.sqlite3'
$cache = 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\cache\mammo-mx-range'
$journal = 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\state\mammo-mx-remote-audit.sqlite3'
$audit = 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\runs\mammo-mx-remote-audit'
New-Item -ItemType Directory -Force -Path 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\governance','C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\secrets','C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\state','C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\workspace\mammo-mx-remote','C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\cache\mammo-mx-range','C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\runs\mammo-mx-remote-audit' | Out-Null
\`\`\`

The default audit command only downloads the small Metadata.csv and probes one byte from each archive; it does not index ZIP members or run AIME:

\`\`\`powershell
oncoprecision-mammo-mx-audit --timeout-seconds 45 --report-json 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\runs\mammo-mx-remote-preflight.json'
\`\`\`

After the DatasetRecord and governance approvals are in place, run bounded AIME audit invocations:

\`\`\`powershell
oncoprecision-mammo-mx-audit --execute-audit --timeout-seconds 45 --dataset-record $record --identity-key-file $key --identity-key-version $keyVersion --catalog-db $catalog --cache-root $cache --cache-max-bytes 2147483648 --journal-db $journal --output-dir $audit --max-images-per-invocation 100 --report-json 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\runs\mammo-mx-remote-audit-invocation.json'
\`\`\`

Repeat the same command to resume until the audit report and receipt show complete cohort coverage and remote_fcm_eligible=true. Each invocation is bounded to 100 newly audited DICOM members. The audit output directory must contain:
- bcqe_density_dataset_manifest.json
- bcqe_density_audit_report.json
- mammo_mx_remote_audit_receipt.json
- mammo_mx_acquisition_manifest.json
- mammo_mx_audit_implementation_manifest.json
- mammo_mx_audit_execution_config.json

A density class coverage gap can still allow exploratory FCM only when remote_fcm_eligible=true. This must not be represented as a supervised D1-D4 classifier campaign.

## 4. Create the frozen patient split

This command reads only the completed JSON audit manifest/report/receipt. It does not open DICOM pixels, Metadata.csv, D1-D4 labels or TEST images. The output contains SHA-256 patient-group tokens only:

\`\`\`powershell
$split = 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\governance\mammo-mx-fcm-patient-split.json'
oncoprecision-mammo-mx-remote-split --dataset-manifest "$audit\bcqe_density_dataset_manifest.json" --audit-report "$audit\bcqe_density_audit_report.json" --audit-receipt "$audit\mammo_mx_remote_audit_receipt.json" --acquisition-manifest "$audit\mammo_mx_acquisition_manifest.json" --implementation-manifest "$audit\mammo_mx_audit_implementation_manifest.json" --execution-config "$audit\mammo_mx_audit_execution_config.json" --output $split --split-id 'mammo-mx-fcm-v1-seed-20261214' --seed 20261214 --minimum-patients 20 --repository-root $repo
\`\`\`

The allocation is deterministic and patient-grouped (70/15/15 by patients). The output is immutable; choose a new split ID and filename for a new allocation. Verify patient counts and dicom_pixels_opened=false.

## 5. Prepare, register and start the experiment

Create an external Experiment Registry and run root:

\`\`\`powershell
$registry = 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\state\experiments.sqlite3'
$runRoot = 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\runs\experiments\mammo-mx-fcm-v1'
New-Item -ItemType Directory -Force -Path $runRoot | Out-Null
$protocolSnapshot = 'docs/research/protocol-freezes/bcqe-fcm-exploratory-protocol-v1/1.0.0/protocol.json'
$experimentId = 'mammo-mx-fcm-v1'
\`\`\`

Prepare the hash-bound bundle. It creates the ExperimentManifest, Bundle, split audit, endpoint contract, configuration, preprocessing contract and statistical analysis plan under the Git-ignored .oncoprecision directory:

\`\`\`powershell
oncoprecision-mammo-mx-remote-experiment prepare --repository-root $repo --dataset-record $record --audit-output-dir $audit --split-manifest $split --protocol-snapshot $protocolSnapshot --experiment-id $experimentId --seed 20261214 --samples-per-patient 64 --minimum-patients 20 --cache-retention-policy EVICT_AFTER_USE --output-root '.oncoprecision/remote-bcqe-experiments'
if ($LASTEXITCODE -ne 0) { throw 'Remote experiment bundle preparation was blocked.' }
$manifest = ".oncoprecision\remote-bcqe-experiments\$experimentId\experiment-manifest.json"
$bundle = ".oncoprecision\remote-bcqe-experiments\$experimentId\experiment.bundle.json"
\`\`\`

Validate, register and start the immutable Experiment Registry run:

\`\`\`powershell
oncoprecision-mammo-mx-remote-experiment validate --repository-root $repo --dataset-record $record --audit-output-dir $audit --split-manifest $split --manifest $manifest --bundle $bundle
oncoprecision-mammo-mx-remote-experiment register --repository-root $repo --dataset-record $record --audit-output-dir $audit --split-manifest $split --manifest $manifest --bundle $bundle --registry-db $registry
$runId = 'mammo-mx-fcm-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
oncoprecision-mammo-mx-remote-experiment start --repository-root $repo --dataset-record $record --audit-output-dir $audit --split-manifest $split --manifest $manifest --bundle $bundle --registry-db $registry --run-id $runId --runner 'oncoprecision-remote-bcqe' --host-class 'local-windows'
\`\`\`

This writes the canonical BUNDLE_VERIFIED and RUN_STARTED events. Do not change the bundle, manifest, audit receipt, split, protocol, configuration or code tree after start. Create a new experiment ID for a new design.

## 6. Configure and run the integrated supervisor

Copy examples/remote-mammo-mx-research-supervisor.config.example.json to an external operator config file and replace every placeholder. Ensure:
- remote_execution.bundle_path points to the prepared bundle inside .oncoprecision.
- remote_execution.protocol_snapshot points to the frozen protocol snapshot.
- remote_execution.frozen_split_manifest points to the external split.
- remote_execution.experiment_registry_db and experiment_id refer to the registered/started run.
- remote_execution.run_root is the same run root used for the Experiment Registry run.
- identity_key_file and identity_key_version are the same values used for AIME.

Use an external copy of examples/mammo-mx-remote-fcm-evidence-template.json for the evidence file. Keep each boolean false until its actual external evidence is reviewed. True values are operator attestations; the software does not authenticate underlying legal/institutional documents.

Read-only preflight first, then one campaign cycle:

\`\`\`powershell
oncoprecision-supervisor preflight --config 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\governance\remote-mammo-mx-supervisor.json'
oncoprecision-supervisor run --config 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\governance\remote-mammo-mx-supervisor.json' --once
\`\`\`

To keep polling for queued/retryable work, omit --once. The remote operator revalidates local governance and Registry bindings before its network preflight, then uses bounded ZIP-member Range requests, persists per-image features and fixed-center inference and writes a final result report. TEST pixels remain sealed.

## 7. Verify and recover

\`\`\`powershell
oncoprecision-supervisor status --config 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\governance\remote-mammo-mx-supervisor.json'
oncoprecision-supervisor verify-ledger --config 'C:\Users\angel\AppData\Local\OncoPrecision\MammoMXRemote\governance\remote-mammo-mx-supervisor.json'
\`\`\`

Inspect the external run root for run_manifest.json, remote_bcqe\campaign_state.json, B0/B1 model parameters, evaluation JSON, membership maps, per-image summaries and the streamed-artifact manifest. The Registry must show a completed run and valid artifact receipts before accepting the research output.

Remote BCQE binds campaign_state.json to Experiment ID/run ID, audit, manifest, split, protocol, config, code commit/tree and seeds. Per-image TRAIN feature and TRAIN/VALIDATION inference receipts are persisted before releasing a cache lease. A repeated invocation with the same identity can reuse those receipts; it must fail closed if identity, split, protocol or code provenance changes. If the audit is incomplete, rerun the bounded AIME audit with the same journal.

This route is not supervised tissue segmentation, density classification, lesion detection, pathology-linked malignancy, clinical validation or clinical deployment. Those need their own source-specific labels/references, approved protocols, adapters and independent validation. Physics/phantom QA remains a separate workflow.
