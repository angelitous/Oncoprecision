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
9. **Continuous operation is event-driven, not endless refitting.** New campaigns are created only for new admitted source versions, approved annotations, frozen protocols, preregistered analysis plans, or explicitly authorized replication. Re-running an identical completed fingerprint is a no-op. TEST is opened once for a defined claim; it is not part of a recurring training loop.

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
