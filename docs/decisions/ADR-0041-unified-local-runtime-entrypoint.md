# ADR-0041 — Unified Windows local runtime entrypoint

**Status:** Proposed implementation on `feat/local-deployment-entrypoint-20261215`  
**Date:** 2026-12-15  
**Scope:** Local Windows operational control only

## Context

OncoPrecision already has canonical runtime owners: the Python package and virtual environment, training adapter orchestrator, streaming CLI, autonomous queue/worker, bounded cache, storage accounting, artifact archive, Experiment Registry and a Windows Task Scheduler installer. A single operational command is useful, but a second orchestration stack would create duplicate ownership and new failure modes.

## Decision

Provide `scripts/windows/Start-OncoPrecision.ps1` as a thin command facade. It delegates to the existing owners for:
- editable package setup and runtime consistency checks;
- training adapter catalog inspection;
- streaming queue/storage/worker operations;
- installation and stopping of the existing user-logon scheduled task;
- registered Mammo-MX BCQE cohort execution through `scripts/training_orchestrator.py`.

The Mammo-MX run action is explicitly bound to task `bcqe-unsupervised-composition` and dataset `mammo-mx-17740027`. It requires the admitted local data, DatasetRecord, dataset manifest, evidence, active Experiment Registry identity, exact frozen bundle and run root. It requires the existing AIME identity key in the process environment. It does not create a new experiment, split, protocol, queue, registry or cache.

The per-image streaming worker remains a separate execution path. Its private configuration remains outside the repository and does not make it a Mammo-MX cohort trainer.

## Safety and operational constraints

- Reuse an existing `.venv`; never delete or replace it automatically.
- Install only the requested optional dependency groups. The pinned detection extra is restricted to Python 3.11/3.12 by the launcher; a newer existing environment is preserved and the install is refused.
- Keep worker/run configuration, DUA/rights evidence, identity keys, datasets, DICOM files, outputs and checkpoints outside Git.
- Do not log identity-key values or credentials.
- Setup performs package installation and adapter-catalog inspection only; it does not download datasets or start training.
- Real execution remains subject to AIME admission, source/task compatibility, frozen protocol/split, active Experiment Registry and result-evidence checks.
- No hosted Worker, cloud database, R2, PACS/DICOMweb or clinical service is introduced.

## Consequences

Windows users get one entrypoint for setup, checks, catalog, worker administration and the existing Mammo-MX cohort path. The entrypoint reduces command coordination but does not turn partial research modules into complete pathways or implement the full hybrid institutional deployment module. Exact-head CI and local Windows operational verification remain required.

## Validation

The PR adds a Windows-only PowerShell AST syntax test, a JSON contract test and a delegation contract test. CI results and local Windows execution evidence must be recorded separately. No real dataset retrieval, cohort execution or clinical validation is claimed by this ADR.


## E0.42 follow-up — metadata-only dataset acquisition

The existing Mammo-MX acquisition adapter also supports `--metadata-only`, exposed by the Windows facade as `-Action AcquireMetadata`. It retrieves only Zenodo `Metadata.csv`, validates the pinned release/license/publisher checksum and writes a metadata-only receipt. It does not fetch cohort archives or DICOM and does not satisfy AIME admission, local authorization, privacy review, patient linkage, partition, full-cohort or experiment gates. This preserves the single acquisition owner and provides a low-bandwidth publisher-source validation step before any DICOM payload.
