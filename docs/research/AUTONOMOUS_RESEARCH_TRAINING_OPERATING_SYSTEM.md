# OncoPrecision Autonomous Research & Training Operating System (ARTOS)

**Version:** 1.0 design baseline  
**Date:** 2027-01-01  
**Parent architecture:** E0.20 multi-dataset / multi-pathway training platform  
**Implementation branch:** `feat/autonomous-training-runtime-20270101`  
**Intended use:** retrospective research and engineering validation only; not a medical device and not for clinical use.

## 1. Target

ARTOS is the execution and continuity layer for the canonical OncoPrecision pathways. It is not a new product model or a replacement for the existing supervisor. It makes approved research campaigns runnable across the operator's Windows/Linux workstation, CPU-only machines, local CUDA GPUs and bounded hosted notebook accelerators.

The target is a repeatable operating loop:

1. Discover new, already-registered research work.
2. Validate dataset/task compatibility, source integrity, rights/authorization evidence, patient linkage, reference-standard semantics, frozen protocol, analysis plan and compute feasibility.
3. Build a deterministic campaign identity and immutable worker package.
4. Dispatch a finite job to a compatible worker.
5. Train/analyze using the existing task-specific adapter.
6. Persist periodic full-state checkpoints and event logs.
7. Recover after an interrupted session only when the full checkpoint identity matches.
8. Evaluate using the task-specific held-out design; keep TEST sealed until the separately authorized one-time evaluation.
9. Verify output hashes and provenance before recording the result in the canonical Experiment Registry.
10. Schedule another campaign only when the source, annotation, protocol, preregistered analysis plan or approved replication target changes.

The loop does **not** invent labels, approve governance, create a clinical model, continuously train the same data without a scientific objective, or deploy a candidate.

## 2. Existing components to retain

| Canonical authority | ARTOS responsibility |
|---|---|
| Dataset Registry / DatasetRecord | dataset identity, version, rights and admission |
| AIME / source adapters | canonical DICOM and source representations |
| Patient-grouped split contracts | prevent patient leakage before tiling/cropping/augmentation |
| Research Operating System | evidence registry, pathway, protocol, freeze and approval receipts |
| Task/dataset compatibility registry | declare which reference standard supports each task |
| Training adapter registry | exact task-to-executor routing; no fallback to another model |
| Experiment Bundle / Experiment Registry | immutable inputs, run lifecycle and results |
| Local training supervisor | local coordinator, campaign ledger, lease and status |
| Remote Mammo-MX provider | bounded ZIP-member HTTP Range acquisition; no archive mirroring |
| Master validation matrix | readiness claims and explicit blockers |

The first implementation must reconcile the stale active-branch line in `docs/STATE.md` with PR #53 and this branch. The state document is currently older than the remote integration work; do not infer the active architecture from that stale line.

## 3. Plane separation

### Control plane

The canonical local supervisor owns the durable queue, policy checks, lease ownership, retry policy, campaign fingerprints and canonical Experiment Registry updates. SQLite remains local to one coordinator. Do not mount one SQLite database for concurrent workers or replace it with an independently modified copy from a cloud notebook.

### Worker plane

A worker is a finite process with a declared environment, code revision, task adapter, device policy, job manifest, input hashes, output root and time budget. It pulls or receives one job, executes only allowlisted adapter entrypoints, periodically checkpoints, stages outputs and exits. It does not expose a shell service, accept arbitrary commands or modify the canonical governance records.

### Evidence plane

A result package includes the run manifest, source/split/protocol/code/config digests, software/runtime/compute profile, metrics, checkpoint/inference artifact hashes, per-stage status and explicit non-claims. A result is imported into the canonical Experiment Registry only after validation. It is not sufficient to copy a model file.

## 4. Compute adapters and operating modes

### Local Windows/Linux

Primary operator-controlled worker. Use CPU for light deterministic tasks and CUDA when available. Install the declared optional dependency set for the configured adapters. Run finite worker cycles under Windows Task Scheduler or systemd. The local coordinator is the only component that should hold writable Experiment Registry/ledger files.

### Lightning AI Jobs — first supervised GPU bridge

The no-budget route starts with the single free CPU Studio and only requests a T4 when the account visibly has promotional credits. Lightning's Free tier does not guarantee a GPU credit balance: GPU compute is charged at the public rate (currently USD $0.55/hour for T4) against available credits and may otherwise enter pay-as-you-go billing. ARTOS therefore requires the operator to enter the current balance and attest that no payment method is attached. The first job is a single 30-minute-default, interruptible T4 run with one provider attempt, no recurring schedule and no card. Zero visible credits means no GPU submission.

The first Lightning workload is synthetic-only: it generates DICOM fixtures, performs the existing density training/calibration cycle, records the actual GPU and returns hash-verified artifacts under the Teamspace Job output directory. It proves software/runtime execution only, not real-cohort or clinical validity. Artifacts are downloaded and verified locally before any future Registry integration.

Runbook: `docs/research/LIGHTNING_AI_FREE_GPU_RUNBOOK.md`. Launcher: `scripts/lightning/submit_synthetic_job.py`. Runner: `scripts/lightning/run_synthetic_job.py`.

### Modal for Builders — recurring-work grant target

Modal is the preferred target for recurring event-driven GPU workers only after an actual grant is awarded and provider-side spend/no-overage controls are confirmed. The Modal adapter is disabled by default, serializes one T4 worker, persists checkpoints to a Volume and rejects PHI plus AIME/remote BCQE paths. Modal Starter's included credits must not be treated as an out-of-pocket ceiling: overage can be billed. Do not deploy the scheduled function until the grant and spend controls are proven.

Grant draft: `docs/research/MODAL_FOR_BUILDERS_GRANT_DRAFT.md`. Execution policy example: `examples/modal-execution-policy.disabled.example.json`. Operator setup: `docs/research/MODAL_OPERATOR_RUNBOOK.md`.

### Kaggle Notebooks — optional legacy batch adapter

Kaggle remains a bounded batch adapter in ARTOS but is no longer the default commercial compute route. Keep it disabled for any third-party/customer-benefit workload until the current terms and permissions are checked. Its private datasets, AIME secret and previous-output transfer remain operator-owned. Never put clinical or proprietary inputs into a public notebook or dataset.

### Google Colab free

Use for interactive/one-shot experimentation only. The free service's compute availability and limits are dynamic and non-guaranteed; sessions are limited to at most 12 hours. Its documented no-cost managed runtime restrictions include distributed-computing workers and remote-control patterns. Do not use Colab free as ARTOS's unattended distributed worker.

### GitHub Actions

Quality assurance only: unit/integration tests, lint/type/security checks, package builds and synthetic CPU/GPU smoke tests. Never put patient DICOM, credentials, identity keys, live governance evidence or real-cohort training in CI.

### Future institutional/dedicated worker

A separately provisioned workstation, lab server or paid VM may use the same portable worker contract. This is the only route to predictable always-on capacity; it is optional and must not be required for the free/low-cost path.

## 5. Compute selection policy

The worker resolves `auto`, `cpu` or `cuda` before importing a model trainer.

- `auto`: CUDA if available, otherwise CPU.
- `cpu`: hide CUDA before importing PyTorch and run CPU only.
- `cuda`: require a visible CUDA device and fail before campaign execution if unavailable.
- A task whose adapter declares no CPU-compatible runtime may be blocked rather than silently run on an unsupported device.
- Record the actual device, GPU name/VRAM, CPU count, RAM, Python, PyTorch, CUDA runtime, code commit/tree and wall-clock duration in the run manifest.

The current density/detection/U-Net trainers already choose CUDA when available and otherwise CPU. The portable worker formalizes and reports that behavior. It does not promise equal throughput on CPU; CPU may be much slower.

## 6. Preemption and checkpoint contract

A neural training checkpoint is a **continuation state**, not just model weights. It must include:
- schema and exact campaign identity digest;
- model and optimizer state dictionaries;
- scheduler and AMP scaler state when present;
- completed epoch, global step, best validation score/checkpoint state and early-stopping counter;
- per-epoch metrics and sampler/generator state;
- Python, NumPy, PyTorch CPU and CUDA RNG state;
- model/training configuration and software-contract version.

Write to a temporary file in the same filesystem, flush/fsync, then atomically replace the destination. On restore, use safe deserialization, compare the full identity before loading, restore model/optimizer/scheduler/RNG/generator, and continue at the next completed epoch. If the dataset, patient split, protocol, code tree, adapter version, model config or training config differs, reject the checkpoint and require a new campaign.

Write a checkpoint after each completed epoch initially. Later, large campaigns may checkpoint more frequently by elapsed time or batches, but then dataloader position and partial-epoch semantics must be recorded. An interrupted epoch may be repeated; completed epochs must not be double-counted. The checkpoint and result bundle must be outside the repository and outside source data.

Keep the best-validation checkpoint separate from the latest-resume checkpoint. Validation selects the candidate; the final held-out TEST evaluation is a distinct, guarded transaction. A worker retry must not silently repeat a partially accessed TEST partition.

**Recovery distinctions:** the density CNN, Faster R-CNN and U-Net now expose full-state, identity-bound checkpoints at completed-epoch boundaries. Remote BCQE uses a separate idempotent, per-image artifact recovery path: cached TRAIN feature batches and TRAIN/VALIDATION inference receipts are rehydrated only after complete context/hash checks; the deterministic B0/B1 FCM fits are recomputed from the restored features. This is not a mid-iteration FCM optimizer checkpoint, and recovery requires the exact same active RUN_STARTED Registry run, source/audit/split/protocol/bundle/code/config and external run-root state.

## 7. Task pathways and compute tiers

| Priority | Pathway | Current status | Compute tier | Entry condition / next work |
|---|---|---|---|---|
| P0 | Dataset governance + source/AIME audit | partial | CPU/network | accepted DatasetRecord, rights/privacy/local authorization, verified source; complete Mammo-MX audit |
| P1 | BCQE B0/B1 FCM | exploratory implementation | CPU / GPU optional | Mammo-MX; frozen FCM protocol; no BI-RADS/D1-D4 used as pixel truth; per-image TRAIN feature and TRAIN/VALIDATION inference artifacts are hash-verified and reusable; deterministic FCM fit is recomputed |
| P2 | Reader-density D1-D4 | CNN baseline implemented | CUDA preferred, CPU fallback | full admitted cohort and frozen protocol; labels interpreted only as source reader-density |
| P3 | NVCE feature stability | deterministic exploratory | CPU | close remote single-image AIME→feature handoff; nested patient-grouped CV and repeat acquisition study still required |
| P4 | MLLE 2D measurement | deterministic baseline | CPU | adjudicated mask/box with correct geometry; pixel units unless independent geometry evidence |
| P5 | ROI anatomy | U-Net baseline | CUDA preferred, CPU possible | dual-reader whole-breast/pectoral masks and frozen target-specific protocol |
| P6 | BCQE supervised tissue segmentation | U-Net baseline | CUDA preferred, CPU possible | dual-reader adjudicated pixel tissue masks; density labels and FCM memberships cannot substitute |
| P7 | Full-field detection | generic Faster R-CNN trainer, source adapter gap | CUDA preferred, CPU for small synthetic/limited runs | source/task admitted; stable patient grouping; adjudicated boxes and explicit negative semantics; VinDr longitudinal patient crosswalk remains blocked |
| P8 | Lesion segmentation | U-Net baseline | CUDA preferred | adjudicated patient-linked lesion contours; boxes are not contours |
| P9 | Malignancy/pathology | blocked/metrics-only | not schedulable | audited image→lesion→patient→specimen→pathology linkage and approvals; no BI-RADS or unbiopsied-as-benign shortcut |
| P10 | Uncertainty/OOD/calibration | partial | CPU + optional CUDA | validation-only fit, independent external-domain data; no use of TEST for threshold selection |
| P11 | Physics/equipment QA | separate physical workflow | CPU analysis; physical acquisition hardware | phantom, calibrated dosimetry/geometry, independent blocks, physicist review; not neural training |

This order prioritizes the data-ready Mammo-MX exploratory/density work while keeping detection and supervised segmentation blocked until their correct reference standards are admitted.

Kaggle's finite worker uses a 15-minute campaign lease and 30-second supervisor poll. The local coordinator waits 20 minutes after staging a recoverable package before submitting a resumed attempt, allowing a preempted worker's previous lease to expire. Recovery evidence includes full-state PyTorch checkpoints and the remote BCQE campaign-state file after verifying its canonical identity digest and experiment/run provenance. Only explicitly retryable trainer failures or bounded worker interruption are recoverable; governance and compatibility blockers remain closed.

## 8. Continuous scheduling and state transitions

The continuous loop is **event-driven**:
- a new, admitted/versioned governance dataset or annotation package;
- newly adjudicated annotations or a newly versioned and authorized protocol;
- a change in the pinned worker code bundle or its metadata/configuration;
- a preregistered replication slot;
- a retry of a failed, still-authorized campaign with a verified full-state checkpoint;
- a scheduled validation/benchmark campaign whose plan was frozen in advance.

The local Kaggle coordinator persists the last governance-dataset version and SHA-256 fingerprint of `kernel-metadata.json` plus the actual worker code file. It only submits a new job after a changed governed-input version, changed worker-code fingerprint or explicit operator retry. When every configured campaign is already complete, the worker returns `NO_WORK`; with unchanged data and code the coordinator records the result and becomes a no-op rather than consuming another GPU session. A `BLOCKED` governance/compatibility/lease state is not retried merely because an old checkpoint exists. A trainer failure is resumable only when the worker finds a non-empty full-state checkpoint and its restore path later confirms the exact campaign identity. `--force-new-cycle` is an operator-only override after review, not a scheduled default.

Do not spin epochs indefinitely on the same data. Do not use post-hoc results to invent repeated experiments until a desired score appears. Every campaign has a deterministic fingerprint, finite epoch/compute budget, stopping rule and analysis plan.

Suggested states:
`DRAFT → PREFLIGHTED → ADMITTED → QUEUED → LEASED → RUNNING ↔ CHECKPOINTED → RESULT_STAGED → VERIFIED → RECORDED`.
Blocked states retain reason codes; expired leases can be reclaimed only after a checkpoint's identity and prior worker inactivity are verified. TEST evaluation is a separate one-time claim with explicit receipt.

## 9. Data, privacy and state handoff

- Source DICOM and identity keys remain in approved local/institutional storage unless the data-use and institutional approvals explicitly authorize the selected cloud processor and location.
- Kaggle notebook output must not contain PHI, raw DICOM, metadata identifiers, identity keys, raw paths, or unapproved records.
- Use Kaggle Secrets for credentials; never hard-code secrets in notebooks, CLI arguments, logs, Git or output artifacts.
- Transfer only a minimal, approved task package: hashes, pseudonymous IDs, required inputs/representations or remote asset references, split/protocol/bundle and adapter revision.
- Keep authoritative registry and ledger at one coordinator. Cloud workers return a signed or otherwise authenticated result package; verify all hashes and run identity before canonical import.
- Never merge independent SQLite database files as an update mechanism. Use serialized import/export records or a transactional service when multiple coordinators are eventually required.

Before each notebook submission, the local coordinator atomically synchronizes the current worker source into the notebook's configured `code_file`; it does not rely on a manually copied script. The worker's `DEFAULT_SOURCE_REF` is separately pinned to an exact code commit for reproducibility. Kaggle preserves the configured attempt count (default three) but caps it at five. The remote BCQE identity state is persisted before the remote feature loader starts, so preemption during per-image streaming leaves a recoverable campaign marker.

## 10. Research and reproducibility requirements

- Split by patient before tiling, cropping, augmentation or feature selection.
- Keep data source, label ontology, annotation reader/adjudication, coordinate system, laterality/view and known-negative policy explicit.
- Fit preprocessing, imputation, feature selection, thresholding and calibration inside TRAIN/VALIDATION according to the frozen analysis plan; never fit on TEST.
- Report internal testing and external testing distinctly. Use patient-cluster-aware uncertainty intervals where appropriate.
- Prefer "reference standard" to "ground truth"; reader labels are not pathology, density labels are not pixel masks, FCM membership is not tissue probability, bounding boxes are not contours, and 2D projections are not 3D volumes.
- Treat all automated model outputs as research candidates pending independent review and task-appropriate validation.

## 11. Operational acceptance criteria

ARTOS is ready for a local pilot only when:
1. PR #53's 77-file integration diff and exact-head Linux/Windows/CPU-model CI have been reconciled against `main`; the stale `docs/STATE.md` active-line is corrected.
2. Every task routes to one registered adapter and a passing compatibility/preflight report; blocked tasks are visible, not silently skipped or fabricated.
3. Device selection is deterministic and accurately recorded.
4. Neural trainers support full-state, identity-bound checkpoint/restore, with interruption tests for density, detection and segmentation.
5. A worker can run one bounded cycle, stage a portable result package, and verify its own event/checkpoint hashes.
6. The canonical coordinator can import a worker result exactly once into the Experiment Registry.
7. The Lightning synthetic-only T4 Job is tested in the user's account using visible promotional credits, no attached payment method, one interruptible run and hash-verified Teamspace artifacts; no GPU entitlement or credit balance is assumed by CI. The recurring Modal worker is deployed only after a grant and enforceable no-overage controls are confirmed.
8. Local Task Scheduler/systemd recipes can start finite cycles and persist logs/state outside Git.
9. No cloud worker receives patient data unless dataset terms, privacy review and institution-approved authorization explicitly permit it.
10. TEST release and model promotion remain separate, explicit, human-authorized actions.

## 12. Immediate implementation order

1. Correct integration state and consolidate PR #53 as the parent architecture.
2. Add compute probe and portable worker CLI with CPU/CUDA policy.
3. Add atomic full-state checkpoint API and integrate it into each PyTorch trainer.
4. Extend the campaign ledger and task runner to reuse stable checkpoint locations across worker attempts.
5. Add portable result-package export/import and idempotent Registry completion.
6. Add the Lightning synthetic-only, one-job T4 bridge under verified promotional credits and the no-payment-method condition; keep Kaggle optional rather than the commercial default.
7. Add local scheduled worker recipes and operational runbooks.
8. Validate the existing per-image remote BCQE recovery path on exact-head CI and an authorized pilot; implement a transactional cloud-result importer and remote NVCE single-image feature loader before broadening task pathways.
9. Apply to Modal for Builders for an initial USD $1,000 credit grant; keep the existing Modal backend disabled until the grant and written no-overage controls are confirmed.

No step authorizes real-data use on a third-party cloud. Provider account setup, promotional credit balance, no-payment-method status, secrets and institutional permission remain operator-owned.
