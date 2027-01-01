# OncoPrecision ARTOS operator runbook

**Implementation branch:** `feat/autonomous-training-runtime-20270101`  
**Scope:** finite, governed research cycles; not clinical deployment.

## 1. Local Windows worker

Run from the OncoPrecision repository root. Keep the dataset, governance evidence, frozen protocols, campaign database, identity keys, checkpoints and model outputs outside the Git checkout.

Install the base project and the optional model stack required by the configured tasks:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev,training,detection]"
```

For NVIDIA systems, install a PyTorch/TorchVision wheel pair that matches the supported CUDA runtime and pinned dependency range before running detector or segmentation campaigns. Do not assume that a GPU is available just because CUDA-enabled packages are installed.

Probe the actual hardware and verify the configuration without decoding DICOM pixels or starting a campaign:

```powershell
oncoprecision-worker probe --device auto
oncoprecision-worker preflight --config "D:\OncoPrecision\config\local-training-supervisor.json" --device auto --report-json "D:\OncoPrecision\reports\artos-preflight.json"
```

Only after all reported governance and dataset gates are genuinely satisfied, run one finite cycle:

```powershell
oncoprecision-worker run --config "D:\OncoPrecision\config\local-training-supervisor.json" --device auto --cycles 1 --report-json "D:\OncoPrecision\reports\artos-cycle.json"
```

The worker selects CUDA if it is visible; otherwise it uses CPU. Use `--device cpu` to force CPU, or `--device cuda` to require CUDA. An explicit CUDA request fails when unavailable unless `--allow-cpu-fallback` is supplied.

Set any required variable named by the dataset config (for example `ONCOPRECISION_IDENTITY_KEY`) in the Windows **user** environment before scheduling. Secret values must never be placed in JSON, PowerShell arguments, notebooks, Git, reports or logs. The Windows runner checks presence and minimum length without printing the value.

## 2. Start finite Windows cycles on a schedule

The included Task Scheduler wrapper runs one supervisor cycle every 30 minutes by default; it prevents overlapping invocations and writes timestamped reports/logs outside Git.

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\windows\register_artos_scheduled_task.ps1 -ConfigPath "D:\OncoPrecision\config\local-training-supervisor.json" -IntervalMinutes 30 -Device auto
```

Inspect or remove the task:

```powershell
Get-ScheduledTask -TaskName "OncoPrecision ARTOS Worker"
Unregister-ScheduledTask -TaskName "OncoPrecision ARTOS Worker" -Confirm:$false
```

This is continuous polling while the workstation is powered on and the scheduled-task user is logged in. Sleep, shutdown, network loss or unavailable data stops execution. A finite cycle starts again at the next trigger.

## 3. Linux systemd worker

The included service is finite (`Type=oneshot`); the timer starts another cycle every 30 minutes and catches up after a powered-off interval. Install only after editing its paths and creating the service account with read access to the approved source/evidence and write access only to the state, logs and result directories:

```bash
sudo install -d -o oncoprecision -g oncoprecision /var/lib/oncoprecision-artos /var/log/oncoprecision-artos
sudo install -d -o root -g root -m 0750 /etc/oncoprecision
sudo install -m 0640 deploy/systemd/artos-worker.env.example /etc/oncoprecision/artos-worker.env
sudo install -m 0644 deploy/systemd/oncoprecision-artos-worker.service /etc/systemd/system/
sudo install -m 0644 deploy/systemd/oncoprecision-artos-worker.timer /etc/systemd/system/
```

Create `/etc/oncoprecision/local-training-supervisor.json` with approved absolute paths. Set its `state_db` to `/var/lib/oncoprecision-artos/campaign-ledger.sqlite3`, every task `output_root` under the controlled research output directory, and ensure the configured source/data/governance paths are not inside the repository. The unit's `ReadWritePaths` must be expanded only to those actual output/state paths; never grant the worker write access to source data.

Place identity credentials in a dedicated protected secret manager or a root-readable environment file, then set appropriate systemd credential/EnvironmentFile handling; do not put secret values in the example config, unit file, notebook or Git.

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now oncoprecision-artos-worker.timer
systemctl list-timers oncoprecision-artos-worker.timer
systemctl status oncoprecision-artos-worker.service
journalctl -u oncoprecision-artos-worker.service -n 100 --no-pager
sudo systemctl disable --now oncoprecision-artos-worker.timer
```

The service runs as a restricted non-root account. It will fail closed if the config or paths do not exist, if the service account lacks access, or if systemd write restrictions omit a required external output path.

## 4. Kaggle batch GPU worker


Kaggle is an optional, bounded worker, not the canonical control plane. Its current documentation describes free GPU availability as limited/queued, CPU/GPU sessions capped at 12 hours, 20 GB auto-saved output, and scheduled daily/weekly/monthly notebook runs. Do not rely on an always-on runtime.

Official documentation: https://www.kaggle.com/docs/notebooks

### Prepare a private input dataset

Create a **private** Kaggle Dataset containing only the minimum approved inputs:
- a valid `local-training-supervisor.json` adapted for Kaggle paths;
- accepted DatasetRecord and evidence artifacts;
- frozen patient split, frozen bundle and protocol snapshots;
- for remote BCQE only, the pre-existing remote catalog, completed source-audit journal/output, and active Experiment Registry/run state required by its operator.

Do not upload raw DICOM, source metadata with direct identifiers, identity keys, unapproved research records or files that the data-use terms/institution do not permit to leave the approved environment. The 74.6 GB source archive is not copied by ARTOS; the remote Mammo-MX adapter retrieves bounded ZIP members only after governance checks.

Add a Kaggle Secret named `ONCOPRECISION_IDENTITY_KEY` containing the exact existing UTF-8 identity-key string from the local supervisor's environment variable. Do not base64/hex-wrap, trim, regenerate or otherwise transform it; the canonical local audit path uses `os.environ[name].encode('utf-8')`, and the Kaggle worker injects that exact string into the configured environment variable and writes the same UTF-8 bytes to the protected remote key file. Preserve the same key version across the source-audit catalog and every subsequent run. The secret is excluded from result packages and never printed to notebook output.

### Bootstrap the private state dataset

A second private Kaggle Dataset carries **only continuation state**, not the source cohort. Copy `scripts/kaggle/state-dataset-metadata.example.json` into a clean directory as `dataset-metadata.json`, replace the dataset slug with your private Kaggle ID, and add a small `BOOTSTRAP.txt` file. Create it once:

```powershell
kaggle datasets create -p D:\OncoPrecision\artos-state-seed -t -r skip
```

Do not pass `--public`. The orchestrator publishes subsequent versions of this dataset with one `artos-prior-result.zip` containing the previous verified result package.

### Prepare and bootstrap the private worker

Create a dedicated kernel folder containing only `kernel-metadata.json`, derived from `scripts/kaggle/kernel-metadata.example.json`. Replace `id`, keep `is_private: true`, and set `code_file: run_worker.py`. Do **not** copy the worker manually: the local orchestrator atomically synchronizes the current `scripts/kaggle/run_worker.py` from the checked-out OncoPrecision repository into that configured `code_file` before it fingerprints the code or submits a notebook version. It refuses path traversal and symlink targets. It also adds the governance and state dataset IDs to `dataset_sources`.

For a reproducible experiment, pin `DEFAULT_SOURCE_REF` in the repository's `scripts/kaggle/run_worker.py` to the exact 40-character Git commit SHA that contains the approved library/runtime code, frozen bundle and protocol. The orchestrator copies this script into the notebook folder; it does not rewrite the source-ref pin. The current default is pinned to the reviewed commit `68f61f58d4ed8fb729dce174994b3fee03e919ab`. When a new library/runtime release is approved, update the pin deliberately and treat the changed worker fingerprint as a new execution event.

Install the Kaggle CLI and authenticate on the **local coordinator** using your Kaggle credentials. Keep Kaggle tokens outside the repository. Bootstrap the first finite GPU job:

```powershell
.\scripts\windows\run_kaggle_artos_cycle.ps1 `
  -KernelId "YOUR_KAGGLE_USERNAME/oncoprecision-artos-worker" `
  -GovernanceDataset "YOUR_KAGGLE_USERNAME/oncoprecision-governed-state" `
  -StateDataset "YOUR_KAGGLE_USERNAME/oncoprecision-artos-state" `
  -KernelDirectory "D:\OncoPrecision\artos-kernel" `
  -StateDatasetMetadata "D:\OncoPrecision\artos-state-seed\dataset-metadata.json" `
  -Bootstrap
```

### Keep the worker cycling autonomously

The local orchestrator requests the documented free NVIDIA T4 accelerator (`NvidiaTeslaT4`) through `kaggle kernels push --accelerator`, and the Kaggle worker defaults to `--device cuda`; it fails before training if CUDA is not actually available. You can change the requested accelerator with `-Accelerator` in the PowerShell runner if Kaggle makes another eligible type available to the account. The local orchestrator checks the last Kaggle job status: it will not download/reuse output unless the latest run reports `COMPLETE`, refuses overlapping submissions, verifies the package's exact file set and SHA-256 hashes, publishes the continuation archive as a **new private state-dataset version**, attaches that dataset as a kernel input and submits the next finite job. It also fingerprints `kernel-metadata.json` plus the worker script. After `NO_WORK`, an unchanged governance-dataset version and unchanged worker code produce a no-op: the scheduler does not burn another GPU session. A new governance-dataset version or a changed worker-code bundle is a new event and starts another finite cycle. A failed, cancelled, unknown or invalid output stops the chain for operator review; it does not silently continue from stale output.

Register the local PowerShell orchestrator every 30 minutes (or another interval not shorter than the planned job polling cadence):

```powershell
.\scripts\windows\register_kaggle_artos_cycle.ps1 `
  -KernelId "YOUR_KAGGLE_USERNAME/oncoprecision-artos-worker" `
  -GovernanceDataset "YOUR_KAGGLE_USERNAME/oncoprecision-governed-state" `
  -StateDataset "YOUR_KAGGLE_USERNAME/oncoprecision-artos-state" `
  -KernelDirectory "D:\OncoPrecision\artos-kernel" `
  -StateDatasetMetadata "D:\OncoPrecision\artos-state-seed\dataset-metadata.json" `
  -ImportExperimentId "YOUR_EXISTING_EXPERIMENT_ID" `
  -CanonicalRegistry "D:\OncoPrecision\state\experiments.sqlite3" `
  -CanonicalRunRoot "D:\OncoPrecision\artifacts\canonical-run" `
  -IntervalMinutes 30
```

The three import parameters are required together. Use them only when the worker output contains the canonical `result-report.json` for that same existing active Experiment Registry run. The local importer checks the run ID, hashes, immutable Bundle and report artifacts, rejects conflicting local files, then calls `record_verified_results` in the local registry's own transaction. It deliberately ignores the worker's SQLite snapshot. A repeated import returns `ALREADY_IMPORTED` only after re-verifying the canonical evidence.

For a one-time/manual import after downloading the result package:

```powershell
oncoprecision-import-worker-result --package "D:\OncoPrecision\kaggle-output" --experiment-id "YOUR_EXISTING_EXPERIMENT_ID" --registry "D:\OncoPrecision\state\experiments.sqlite3" --run-root "D:\OncoPrecision\artifacts\canonical-run"
```

After an operator has reviewed a terminal `BLOCKED` or `FAILED_REQUIRES_REVIEW` result and corrected the code/configuration or the approved inputs, one manual cycle can be forced without waiting for a dataset-version event:

```powershell
.\\scripts\\windows\\run_kaggle_artos_cycle.ps1 `
  -KernelId "YOUR_KAGGLE_USERNAME/oncoprecision-artos-worker" `
  -GovernanceDataset "YOUR_KAGGLE_USERNAME/oncoprecision-governed-state" `
  -StateDataset "YOUR_KAGGLE_USERNAME/oncoprecision-artos-state" `
  -KernelDirectory "D:\\OncoPrecision\\artos-kernel" `
  -StateDatasetMetadata "D:\\OncoPrecision\\artos-state-seed\\dataset-metadata.json" `
  -ForceNewCycle
```

Do not use `-ForceNewCycle` as a recurring scheduled option; it deliberately overrides the no-op guard and can consume GPU sessions. Normal scheduled operation should wait for a new governance version or worker-code fingerprint.

Do not also enable Kaggle's own time-based notebook schedule for this same kernel; use one scheduler only. The local computer must be awake, online and authenticated to Kaggle. When a Kaggle GPU is queued or unavailable, the current run does not acquire a GPU; use the separate local finite CPU/GPU worker path when appropriate.

The worker installs the repository's explicit `.[training,detection]` extras from the pinned source commit before running a campaign; it does not assume that the Kaggle image contains a compatible PyTorch/TorchVision pair. The worker verifies and restores the previous ledger, remote audit/catalog state, experiment-run state and task checkpoint roots from the attached private state dataset. The Kaggle adapter preserves the configured retry ceiling, defaulting to 3 and capping it at 5; it never forces a high retry count. Kaggle runs use a 15-minute campaign lease and 30-second supervisor polling; after a recoverable output is staged, the local coordinator waits 20 minutes before reclaiming the campaign so the old lease has expired. Only then does it submit the next recovery worker, preventing simultaneous ownership. The recovery manifest recognises both full-state PyTorch checkpoints and the remote BCQE `campaign_state.json` (`IN_PROGRESS` or `READY_TO_REGISTER`) after verifying its identity digest against `experiment_id`, `run_id`, dataset manifest, patient split, protocol and code provenance. Kaggle notebook sessions are finite and preemptible. Current Kaggle CLI documentation lists `NvidiaTeslaT4` as the default GPU accelerator and notes that `NvidiaTeslaP100` is retired and redirected to the default T4; `kernels push` creates a new version and runs it. GPU availability and actual allocation remain controlled by Kaggle. Kaggle documents notebook output limits up to 20 GB; ARTOS caps the result package at 18 GB to leave headroom. Hardware availability and actual assigned device are still determined by Kaggle.

The current Kaggle CLI supports notebook push/status/output and private Dataset create/version operations. The worker requires CUDA by default; it does not silently run a requested free-GPU campaign on CPU. Only a supervisor-marked retryable trainer failure or bounded worker interruption can enter `RECOVERABLE`; governance, schema, compatibility, lease-held and exhausted-attempt failures remain `BLOCKED`, even when an older checkpoint exists. References: [Kaggle notebooks](https://www.kaggle.com/docs/notebooks), [Kaggle kernels CLI](https://github.com/Kaggle/kaggle-cli/blob/main/docs/kernels.md), [Kaggle datasets CLI](https://github.com/Kaggle/kaggle-cli/blob/main/docs/datasets.md).

The result package remains a staged worker artifact, not permission to promote a model. The Experiment Registry snapshot is serialized only for remote continuation and is never copied over the local canonical database. The local `oncoprecision-import-worker-result` command (or the orchestrator's three explicit import arguments) verifies the package and active `experiment_id`/`run_id`, then records through the canonical local Registry's own transaction. The code path is implemented; exact-head CI and an operator-controlled Kaggle-to-local smoke test remain acceptance gates.

## 5. Result handling

A Kaggle result is a staged package, not permission to promote a model. Verify `result-package-manifest.json` and each SHA-256 before importing results. The package excludes input source data, remote acquisition cache and secrets. Experiment Registry/ledger database snapshots are returned only for remote continuation; **never overwrite the canonical local database with them**. Use `oncoprecision-import-worker-result` to verify result hashes and active run identity, merge only non-conflicting files and append result evidence through the local Registry transaction. A repeated import is idempotent.

## 6. What is runnable now versus gated

- The local finite worker, compute probe, read-only preflight, campaign supervisor and existing registered task adapters are callable.
- Density, detector and segmentation trainers now have full-state, identity-bound per-epoch checkpoint hooks when launched by the supervisor. Restore is refused if code, data manifest, patient split, protocol, model or training configuration changed.
- The task's best inference checkpoint remains distinct from the latest resumable training checkpoint.
- Remote BCQE already reuses hash-verified per-image TRAIN feature batches and TRAIN/VALIDATION inference artifacts under the same active RUN_STARTED Registry run. Its deterministic global B0/B1 fit is recalculated from restored TRAIN features, not resumed from a mid-fit optimizer checkpoint. Recovery requires identical run IDs, dataset/audit receipts, split, bundle, protocol, config, code commit/tree, identity-key version and output root. Operator recovery review remains required; never run the same active Registry run concurrently on multiple workers.
- NVCE still needs its cohort-wide remote one-image loader. DICOM/reader annotation, patient linkage, privacy, rights and institutional approvals remain prerequisites.
- Real density training on Mammo-MX is not ready to launch from Kaggle until cohort admission/patient grouping and a remote or local density image loader are verified. The presence of a CNN trainer does not prove data readiness.
- Detection and supervised segmentation are not ready for real-cohort training without their task-appropriate adjudicated reference annotations and patient-grouped splits. Pathology-linked malignancy remains blocked.
- CI may run only synthetic fixtures. It does not train on real patient data or establish clinical validity.

## 7. Scientific safeguards

The system may repeat an approved, finite experiment or retry a failed execution, but it must not train forever on an unchanged cohort. A new campaign should be triggered by an admitted source/annotation version, a newly frozen protocol, a preregistered replication plan or a justified retry. Keep patient grouping upstream of patching/augmentation; reserve calibration and model selection for TRAIN/VALIDATION; TEST remains sealed for the single authorized evaluation. Reader labels, FCM membership, boxes and pathology have distinct reference-standard meanings.

**Status:** research prototype only; not a medical device and not for clinical use.


## 8. Lightning AI — first no-cash hosted T4 smoke

Use this route only when the Lightning account visibly has unspent promotional credits and no payment method is attached. A Free account guarantees a CPU Studio, not a GPU allocation. T4 is billed at the listed rate against credits and otherwise may enter pay-as-you-go billing; therefore do not launch with zero credits and do not add a card.

Follow docs/research/LIGHTNING_AI_FREE_GPU_RUNBOOK.md. The first job:
- uses synthetic-only DICOM fixtures, not patient images;
- is limited to 30 minutes by default and one provider attempt;
- requests an interruptible T4 and refuses CPU fallback;
- requires the operator to copy the current credit balance from the account UI and attest that no payment method is attached;
- stores artefacts in the Teamspace Job output and verifies the downloaded report/hash;
- does not create a recurring schedule or automatically retry a failed job.

From the repository root in the Lightning CPU Studio:

~~~bash
python -m pip install -e ".[training,lightning-runtime]"
lightning login
python scripts/lightning/submit_synthetic_job.py \
  --org YOUR_LIGHTNING_ORG \
  --teamspace YOUR_TEAMSPACE \
  --studio YOUR_STUDIO \
  --verified-free-credits-usd 5.00 \
  --max-job-seconds 1800 \
  --max-cost-per-job-usd 0.50 \
  --confirm-no-payment-method
~~~

5.00 is an example only. Replace it with the current available promotional credit balance shown in the account UI. The submitter reserves the calculated cost before submission; if the balance cannot cover the safety-adjusted estimate, it refuses to create the Job. The CLI no-payment-method switch is an operator attestation, not an account API check. If a card is attached, do not use this route.

A passing result proves only that the synthetic density/calibration software path executed on an actual named GPU and its output hashes were verified. It is not real-cohort, external or clinical validation.

## 9. Modal — recurring worker after grant award

Modal is not the immediate no-budget path. docs/research/MODAL_FOR_BUILDERS_GRANT_DRAFT.md contains the grant application. Do not deploy scripts/modal/artos.py until:
- a grant is awarded and visible in the account;
- provider-level spending/no-overage controls are confirmed in writing;
- the first inputs are synthetic or approved public/de-identified data only;
- the volume and supervisor configuration are staged and preflighted.

The example policy at examples/modal-execution-policy.disabled.example.json is intentionally disabled. The local spend estimator and spend_controls_verified flag are not a provider-side billing cap. Modal Starter credits do not guarantee zero out-of-pocket cost once exhausted.

Follow docs/research/MODAL_OPERATOR_RUNBOOK.md only after these conditions are met. The starter Modal adapter rejects PHI, AIME audit and remote BCQE. It is not a HIPAA/BAA environment.
