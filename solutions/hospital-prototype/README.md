# Hospital-facing OncoPrecision prototype — delivery tracker

- **Product scope:** complete MVP 0.1; see governing specification.
- **Delivery route:** integrated, API-first, local/hybrid.
- **Execution priority:** speed within scientific, privacy and engineering controls.
- **Current status:** IN PROGRESS; not yet a hospital-ready release.
- **Intended demonstration:** controlled, retrospective technical/research evaluation only; not for patient care.

## Acceptance basis

This tracker does not redefine MVP scope. It maps to the existing P0–P15 phase instructions, cumulative MVP-0A through MVP-0E gates, Master Consolidation Plan Gates 0–8 and Master Validation Matrix.

## Product surfaces expected at handoff

1. Local API with stable, versioned contracts.
2. Local research viewer for source/derived images, overlays and native-resolution review.
3. Complete supported case workflow and stage-by-stage research dossier.
4. Tissue/anatomy/composition and quantitative modules, with reference-qualified labels and uncertainty.
5. Full-field detector when source annotations, patient splits and sealed evaluation are admitted.
6. Separate scanner/physics/phantom QA workflows.
7. QC, uncertainty, evaluation, experiment lineage and reproducible results.
8. Local install/start/stop, access control, audit, backup/restore, versioning and rollback.
9. Operator/reviewer runbook, sample research dossier, metric explanations, validation matrix and limitations.

Any module without the required data/reference remains explicitly BLOCKED or NOT_AVAILABLE. It must still appear in the dossier with its reason, rather than being silently dropped or supplied with a fabricated result.

## Integration order

Follow the ordered roadmap in docs/integration/MASTER_CONSOLIDATION_PLAN.md:
- Gate 0–1: preserve branches and consolidate canonical core;
- Gate 2: common Data → AIME → representation/provenance → image QC/scanner spine;
- Gate 3: anatomy/BCQE/NVCE/MLLE;
- Gate 4: full-field detection;
- Gate 5: scanner/physics/metrology/uncertainty;
- Gate 6: experiment registry/result evidence;
- Gate 7: storage and operations;
- Gate 8: local API/viewer, secure deployment and external technical evaluation.

## Current integration PR chain

Re-check live head, mergeability, dependency order and exact-head CI before each merge:
- [PR #24](https://github.com/angelitous/Oncoprecision/pull/24) — E0.20 + E0.31 shared scientific/platform foundation.
- [PR #25](https://github.com/angelitous/Oncoprecision/pull/25) — Foundation contracts.
- [PR #26](https://github.com/angelitous/Oncoprecision/pull/26) — AIME contract bridge.
- [PR #27](https://github.com/angelitous/Oncoprecision/pull/27) — NVCE/MLLE.
- [PR #28](https://github.com/angelitous/Oncoprecision/pull/28) — full eligible runtime wiring.
- [PR #29](https://github.com/angelitous/Oncoprecision/pull/29) — storage/cache/checkpoint archive.
- [PR #30](https://github.com/angelitous/Oncoprecision/pull/30) — Mammo-MX acquisition correction.
- [PR #31](https://github.com/angelitous/Oncoprecision/pull/31) — local Windows runtime entrypoint.
- [PR #32](https://github.com/angelitous/Oncoprecision/pull/32) — Mammo-MX B0 privacy forensics.

These PRs are not assumed merged merely because they are listed. The canonical integration authority is ADR-0040 and the Master Consolidation Plan. PR #33 fixed the B0 derivation CLI metric and has been merged; see its commit and the B0 solution record.

## Evidence required before hospital handoff

- exact release tag and source commit;
- clean installation on a supported Windows/local environment;
- full applicable test/static/security/packaging evidence;
- API and viewer smoke/integration test;
- at least one complete reproducible non-clinical research case dossier;
- task-specific dataset rights/privacy/annotation/patient-linkage state;
- performance/resource profile on representative non-sensitive inputs;
- no outbound image/PHI transfer by default;
- backup, restore, audit, access, rollback and incident instructions;
- results and artifacts indexed in solutions/;
- explicit list of incomplete/blocked modules and non-clinical intended use.


## Latest integration checkpoint

The exact PR heads, workflow summaries, the PR #26 frozen-dataclass test failure/fix, and outstanding integration dependencies are recorded in [integration-checkpoint-20261216.json](integration-checkpoint-20261216.json). This is a historical checkpoint, not a declaration that the open Draft PR chain has been merged.


## Sequential multi-dataset training automation

The feature branch `feat/automated-dataset-training-campaign-20261216` adds a campaign planner and sequential runner over the canonical six-dataset/18-binding registry. It routes each dataset only to tasks supported by its source annotations/reference standards and current adapter state. It does not merge datasets, manufacture negatives/masks/pathology labels, auto-download restricted datasets or bypass DatasetRecord/AIME admission.

See `docs/research/AUTOMATED_DATASET_TRAINING_CAMPAIGN.md`, `schemas/dataset-campaign.schema.json` and `examples/dataset-campaign.config.example.json`. This is orchestration infrastructure, not proof that every source is ready. Mammo-MX is explicitly `IMPLEMENTED_AUDIT_ONLY` for execution: its current density/FCM cohort code requires a complete local DICOM tree, and its bounded-cache loader only copies from that already-local source. No Zenodo ZIP-member provider, cache-backed re-fetch loader or task-result Registry handoff exists yet. E0.20.18 is a required integration gate; the campaign must keep both Mammo-MX pairs blocked until it passes. No full archive was downloaded and no real model training was started by this change.
