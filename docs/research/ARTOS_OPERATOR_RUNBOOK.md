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

Add a Kaggle Secret named `ONCOPRECISION_IDENTITY_KEY` containing the exact existing AIME identity-key bytes encoded as `base64:<base64-value>` (or `hex:<hex-value>`). Do not generate a new key for each notebook run: the same approved key bytes and key version must be preserved across the source-audit catalog and every subsequent run. The script decodes the value to the original bytes, writes it to a private working directory for execution, excludes that directory from the result package, and never writes the secret to notebook output.

### Push the private notebook/script

Copy `scripts/kaggle/run_worker.py` and `scripts/kaggle/kernel-metadata.example.json` to a local folder. Rename the metadata file to `kernel-metadata.json`; replace the Kaggle ID and attach the private input Dataset ID(s). Keep `is_private`, GPU and internet enabled only when approved remote acquisition needs internet access.

Install Kaggle CLI and authenticate using its token file outside the repository. Then:

```powershell
kaggle kernels push -p .\scripts\kaggle
kaggle kernels status YOUR_KAGGLE_USERNAME/oncoprecision-artos-worker
kaggle kernels output YOUR_KAGGLE_USERNAME/oncoprecision-artos-worker -p D:\OncoPrecision\kaggle-output
```

Set the notebook to run daily/weekly/monthly in Kaggle. To resume a preempted run, attach the prior notebook output as a private input to the next version; the worker verifies each previous-result hash and restores its ledger, run artifacts and task checkpoint roots before executing. A scheduled Kaggle version does **not** automatically attach its own previous output: the notebook chain or an external Kaggle API orchestrator must provide that handoff explicitly.

The worker records its actual commit/tree. For reproducible releases, set `ONCOPRECISION_SOURCE_REF` to an exact 40-character commit SHA, not a moving branch name. The remote BCQE operator additionally requires the experiment bundle's code commit/tree to match the executed checkout.

## 5. Result handling

A Kaggle result is a staged package, not permission to promote a model. Verify `result-package-manifest.json` and each SHA-256 before importing results. The package excludes input source data, remote acquisition cache and secrets. Experiment Registry/ledger database snapshots are returned for controlled reconciliation; **do not overwrite the canonical local database blindly or while a writer is active**. A transactional, idempotent result-import command with base-database digest checks remains a required follow-on before cloud runs are used as part of the canonical registry workflow.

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
