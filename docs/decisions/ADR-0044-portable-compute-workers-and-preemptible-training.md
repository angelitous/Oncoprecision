# ADR-0044 — Portable compute workers and preemptible research training

- **Status:** Proposed for implementation on `feat/autonomous-training-runtime-20270101`
- **Date:** 2027-01-01
- **Scope:** research execution infrastructure only
- **Decision owners:** project maintainer and the institutionally authorized research governance roles

## Context

OncoPrecision already has canonical task adapters, patient-level split contracts, frozen protocols, an Experiment Registry, a local supervisor, a hash-chained campaign ledger, bounded Mammo-MX HTTP Range acquisition, and research-specific trainers. It does not yet provide one portable worker contract that can run the same admitted campaign on a local CPU/GPU or an ephemeral notebook accelerator and return verifiable outputs.

Free accelerators are preemptible and not guaranteed. Kaggle documents 12-hour CPU/GPU sessions, 20 GB of auto-saved output, scheduled daily/weekly/monthly notebook runs, and limited GPU availability. Google Colab's free tier also has dynamic, non-guaranteed limits and sessions up to 12 hours; its no-cost managed runtime disallows distributed-computing workers and remote-control patterns. Neither service is an always-on GPU server.

The density, detector and U-Net loops retain best inference checkpoints but did not preserve full optimizer/scheduler/RNG/epoch state. ARTOS adds identity-bound full-state continuation. The remote BCQE path already has a different recovery granularity: it reuses hash-verified per-image TRAIN feature and TRAIN/VALIDATION inference artifacts under the same active run; deterministic global B0/B1 FCM fitting is recomputed from the reloaded TRAIN features rather than restored from a mid-fit optimizer checkpoint.

## Decision

1. **Keep the existing research control plane.** Extend the canonical supervisor, adapter registry, compatibility registry, DatasetRecord, Research OS, Experiment Registry and result evidence. Do not create a second model registry, dataset registry, DICOM pipeline or experiment database.
2. **Use finite, pull-based worker invocations.** A worker claims or receives one already admitted campaign, runs a bounded cycle, writes immutable output artifacts and exits. The local control plane may poll continuously; an ephemeral worker must not be treated as a daemon.
3. **Support capability-based device selection.** Resolve `auto`, `cpu`, or `cuda` before importing a trainer. CPU fallback is allowed only for adapters whose declared runtime supports it. A requested CUDA device that is unavailable fails clearly; it never silently reports a GPU run.
4. **Use preemption-aware checkpoints for neural trainers.** A resumable checkpoint must bind the exact dataset/source manifest, patient split, protocol/freeze, code commit/tree, task/configuration, model architecture and software contract. It must store model, optimizer, scheduler, epoch/global-step, early-stopping state, best-validation state, data-sampler state, and Python/NumPy/PyTorch CPU/CUDA RNG states. It must be written atomically and loaded only after identity validation. A weights-only checkpoint is an inference artifact, not a resumable training checkpoint.
5. **Preserve one authoritative evidence chain.** A cloud worker receives a read-only, hash-bound job package and returns a result package with checkpoint hashes and run provenance. The canonical Experiment Registry remains authoritative. SQLite files are not shared concurrently across workers and are never merged by blind file replacement.
6. **Treat hosted free GPUs as optional batch capacity.** Kaggle is the first free accelerator adapter because its notebooks support scheduled runs and persisted version outputs. A Kaggle run is finite and bounded to the provider's session/output limits. Use the Kaggle API to submit, inspect and retrieve jobs from a user-controlled orchestrator. Colab free is supported only as an interactive/batch execution environment, not as a distributed unattended worker.
7. **Never run real-data experiments in CI.** GitHub Actions remains responsible for tests, static analysis, package checks and synthetic-only training smoke tests.
8. **No autonomous scientific authorization or deployment.** Software may prepare an experiment proposal and run deterministic preflight. It cannot approve rights, ethics, privacy, a frozen protocol, labels, a new endpoint, a sealed-test release, model promotion or clinical deployment. These gates require the responsible person/institution.
9. **Continuous operation is event-driven, not endless refitting.** New campaigns are created only for new admitted source/annotation versions, frozen protocols, preregistered analysis plans, explicitly authorized replication or a changed pinned worker-code bundle. The Kaggle coordinator persists the governance dataset `current_version_number` and a SHA-256 fingerprint of the kernel metadata and worker file; unchanged completed `NO_WORK` campaigns are no-ops. A governance `BLOCKED`, held lease or exhausted attempt budget is not automatically retried because an old checkpoint exists. Only an interrupted worker or a task-specific retryable trainer failure with a complete identity-bound checkpoint can continue automatically; `--force-new-cycle` is an operator-only reviewed override. TEST is opened once for a defined claim; it is not part of a recurring training loop.

## Worker lifecycle

`DRAFT → PREFLIGHTED → ADMITTED → QUEUED → LEASED → RUNNING ↔ CHECKPOINTED → RESULT_STAGED → VERIFIED → RECORDED`

Terminal or guarded outcomes are `BLOCKED`, `FAILED_RETRYABLE`, `FAILED_FINAL`, `CANCELLED`, and `REVIEW_REQUIRED`. A lease expiry makes a job eligible for re-claim only after the previous worker is confirmed inactive and its latest checkpoint identity is verified.

## Non-goals

- Multi-node distributed training across free notebooks.
- Background remote-control tunnels into free notebook runtimes.
- Autonomous approval of human research governance.
- Repeated access to a sealed test cohort.
- Model promotion or clinical inference authorization.
- Bulk download of the 74.6 GB Mammo-MX archive as a workaround for missing streaming adapters.

## Consequences

The platform can keep a local control loop alive and use short-lived CPU/GPU workers opportunistically. It can survive worker loss only for adapters that implement full-state checkpoint/restore and that write checkpoints to durable storage outside the ephemeral worker filesystem. A Kaggle output artifact can bridge one run to a later run, but it is not automatically a shared mutable object store; a scheduled workflow must explicitly retrieve and verify prior output or use an approved durable state service.

## References

- PyTorch, *Saving and Loading Models*: https://docs.pytorch.org/tutorials/beginner/saving_loading_models
- PyTorch, *torchrun (Elastic Launch)*: https://docs.pytorch.org/docs/stable/elastic/run.html
- Kaggle, *Getting Started / Notebooks*: https://www.kaggle.com/docs/notebooks
- Google Colab, *FAQ*: https://research.google.com/colaboratory/faq.html
- Mongan et al., *CLAIM: 2024 Update*: https://pmc.ncbi.nlm.nih.gov/articles/PMC11304031/


## Event scheduler invariants
- The Kaggle coordinator synchronizes the worker script from the checked-out repository into the notebook's configured `code_file` atomically before calculating the kernel-code fingerprint. Manual file copying is not part of the release procedure; the worker source revision is explicitly pinned through `DEFAULT_SOURCE_REF`.
- Hosted campaign `max_attempts` defaults to 3 and is capped at 5. The worker does not force a high retry count.
- The BCQE recovery identity is created and persisted before constructing the remote cohort feature loader, so an interruption during image/feature streaming or FCM fitting leaves an identity-bound `IN_PROGRESS` campaign marker.
- Kaggle worker lease defaults are 15 minutes with a 30-second supervisor poll; the local coordinator stages the recovery package and waits 20 minutes before submitting a resumed attempt. A recovery report can include either a full-state PyTorch checkpoint or an identity-verified remote BCQE `campaign_state.json` in `IN_PROGRESS`/`READY_TO_REGISTER` state. Only a supervisor-marked `FAILED_RETRYABLE` exception or a bounded process interruption may use this path; data/governance/compatibility/lease/exhausted-attempt blockers are never retried just because a stale checkpoint exists.


- The coordinator records the Kaggle governance dataset's current version and a SHA-256 digest of `kernel-metadata.json` plus the configured `code_file`. A changed dataset version or changed code digest is a new event; a matching event identity with worker status `NO_WORK` is not.
- The local Task Scheduler/systemd timer may poll at a fixed cadence, but no second Kaggle notebook version is submitted while the current kernel is running or queued.
- A successful worker output is accepted only after exact package-manifest, file-set, size and SHA-256 verification. A terminal provider error never causes the orchestrator to reuse stale output.
- `BLOCKED`, `LEASE_HELD` and `FAILED_MAX_ATTEMPTS` are not auto-resumable, even if an old checkpoint file exists. `RECOVERABLE` requires either a bounded interruption or an explicitly retryable training failure plus a full-state checkpoint. Trainer restore still validates the full campaign identity before loading any tensor.
- A private continuation-state dataset carries remote process state and is never the canonical Experiment Registry. The optional importer reconciles verified reports against the existing local active run and writes through the local Registry transaction.
- The worker's Kaggle Secret is injected unchanged as the exact UTF-8 string into every configured `identity_key_env`, and the same encoded bytes are used for the remote key file. There is no key derivation, normalization or rotation in the worker.


## No-budget provider decision — 2027-01-01

- **Immediate GPU experiment:** Lightning AI Jobs is the first account-level bridge because the Free plan includes one CPU Studio without a credit card, while eligible accounts may have promotional credits that can be spent on bounded GPU Jobs. The current public T4 list price is approximately USD $0.55/hour. Promotional credits and eligibility vary; the account UI is authoritative. The first ARTOS job is synthetic-only, one interruptible T4, 30-minute default, one provider attempt, no card and no recurring schedule. Zero visible credits means no job is submitted.
- **No-cash invariant:** the Lightning submitter estimates a 50%-buffered T4 cost from the operator-entered credit balance. It cannot inspect account billing instruments; --confirm-no-payment-method is a required operator attestation, not a provider-side control. Never add a payment method for this path. No job is launched when the projected reserve exceeds the declared free-credit balance.
- **Recurring GPU target:** Modal for Builders is the grant route; request an initial USD $1,000 credit allocation. Keep the Modal adapter disabled until a grant and enforceable no-overage controls are confirmed. Starter credits alone are not a no-cash guarantee.
- **Data boundary:** the first Lightning and Modal runtime slices accept synthetic-only data; the starter Modal adapter also accepts reviewed public/de-identified data but rejects PHI, AIME identity keys and remote BCQE. No clinical data is sent to either provider by this increment.
- **Fallback:** Colab Free is limited to manually supervised, one-shot work and is not the ARTOS recurring worker. Kaggle remains optional and is not the commercial default.
