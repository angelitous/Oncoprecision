# ADR-0041 — Integrated MVP hospital prototype and GitHub delivery

- **Status:** ACCEPTED — owner-confirmed delivery policy; implementation remains in progress.
- **Date:** 2026-12-16.
- **Scope authority:** docs/product/MVP_0_1_BUILD_SPEC.md, P0–P15 phase instructions, docs/integration/MASTER_CONSOLIDATION_PLAN.md, docs/architecture/MASTER_PIPELINE_AND_PHASES.md, docs/validation/MASTER_VALIDATION_MATRIX.md, and docs/product/MVP_EXECUTION_BACKLOG.md.
- **Related:** ADR-0040; PRs #24–#32; E0.20 and E0.26–E0.50.

## Context

The owner has already defined the complete OncoPrecision MVP 0.1, its P0–P15 phases, staged MVP-0A–MVP-0E release tiers, scientific pathways, module responsibilities and acceptance criteria. This ADR does not create a new MVP, remove modules, narrow the target to one synthetic vertical slice, or replace the existing roadmap.

The owner requires a highly functional, integrated prototype that can be delivered to hospitals for technical and research evaluation. The selected implementation route is integrated scope, API-first local/hybrid access, and speed as the execution priority. API-first is the interface/integration strategy, not a reduction of product scope.

The repository already contains substantial work across data governance/intake, AIME/DICOM, scanner characterization, physics and phantom QA, image QC, ROI, BCQE, NVCE/MLLE, detection training infrastructure, uncertainty, QC, evaluation, experiment control, storage and local operations. It also contains multiple open integration PRs. These capabilities must be consolidated and used rather than replaced or recreated.

## Decision

### 1. The existing MVP 0.1 remains the product authority

Deliver the complete MVP 0.1 as specified. Preserve all P0–P15 phase responsibilities and MVP-0A–MVP-0E staged gates. The patient-image and equipment/phantom pathways remain distinct but connected through shared provenance, scanner-profile and QA references.

The first hospital-facing package must expose every genuinely implemented and integrated capability, with honest stage-level states for partial, review-required, blocked or unavailable capabilities. A module is not silently omitted because it is difficult, and no output is fabricated to make the workflow appear complete.

### 2. API-first means one integrated product surface

The local API is the primary integration and access boundary for the MVP. It must reuse the existing DatasetRecord/governance, AIME, DataCatalog, IntegrationRuntime, Experiment Registry, storage/cache, task runners, QC and reporting owners. The research interface/viewer and dossier in P14 consume the same versioned results and artifacts.

Do not create a second dataset registry, DICOM reader, experiment registry, storage service, training orchestrator or parallel pipeline. Do not turn the API into a new architecture that bypasses the established phase contracts.

### 3. Hospital delivery target

The delivery target is a versioned, installable local/hybrid research prototype suitable for a hospital's technical/research team to evaluate in a controlled, non-clinical setting. It should contain, as the relevant MVP gates are satisfied:

- local API/service and operator runbook;
- local research viewer with source/derived representations and image overlays;
- governed intake, DICOM/AIME provenance, scanner/acquisition profile and technical image QC;
- anatomy/ROI, composition, NVCE/MLLE and full-field detection outputs only where the task-specific implementation and reference gates support them;
- the separate phantom/physics/equipment-QA workflow with measurement provenance and review state;
- uncertainty, stage-level QC, evaluation and reproducible case/cohort dossiers;
- installation, security, privacy, backup/restore, versioning and rollback documentation;
- exact code, configuration, dataset/source, protocol, split, model and result lineage;
- validation matrix, known limitations, exclusions and explicit BLOCKED/NOT_AVAILABLE states.

The prototype is for retrospective technical/research evaluation and collaboration discussions. It is not a medical device and is not for clinical diagnosis, screening, triage, treatment or patient-care decisions. Any clinical deployment requires its own institutional authorization, quality system, regulatory pathway and clinical validation.

### 4. Integrate the existing branch/PR history

Continue the accepted canonical consolidation strategy in ADR-0040 and the Master Consolidation Plan Gates 0–8. Preserve unique source, scientific decisions, tests and audit history from the existing PR chain. Reconcile PR #24–#32 and their dependencies by exact-head diff, mergeability and CI evidence. Do not count an open Draft PR, a declared module or a synthetic smoke test as integrated production capability.

The order of work follows the existing consolidation gates:
1. preserve/inventory branch history and establish one canonical core;
2. verify the shared Data → AIME → representation/provenance → QC/scanner spine;
3. connect anatomy, BCQE, NVCE and MLLE to canonical runtime/results;
4. connect source-specific spatial annotations and full-field detection with patient-grouped splits and sealed evaluation;
5. integrate scanner/physics/metrology and uncertainty without conflating patient QC with equipment QA;
6. complete Experiment Registry execution/result verification for every enabled task;
7. verify storage, streaming, Windows local operations and artifact lifecycle;
8. complete local API, research viewer/dossier, secure deployment and hospital technical-evaluation package.

### 5. GitHub is the project delivery and review surface

Every implementation and generated result must be discoverable in GitHub. Canonical source is maintained in src/, scripts/, tests/, schemas and workflows. The solutions/ directory indexes each complete phase, integration slice, experiment, benchmark, validation run and hospital-demo release. A solution record links source PR/commit, exact environment and commands, source dataset/version/license, protocol/split, input/output hashes, test and exact-head CI URLs, raw and aggregate results, metric denominators, artifact inventory, deviations, limitations and next gate.

Upload public and redistributable dataset assets, code, generated reports, metrics, plots, overlays, manifests and binaries where their license/attribution and GitHub storage constraints permit. Use GitHub Releases/LFS or documented source retrieval and checksums for large assets. Any artifact not uploaded must have an explicit reason, authoritative location and checksum/reference in its solution record.

Credentials, passwords, authentication tokens, private signing keys and HMAC/identity secrets remain outside Git. This is a security boundary, not a reason to omit ordinary public research results.

A local run is not delivered until its publishable artifacts are committed, pushed and the remote SHA is verified. Never print a success status if validation, commit, push or remote verification failed.

## Acceptance criteria

1. Product scope remains identical to the approved MVP 0.1 specification and P0–P15 instructions.
2. Canonical core and existing PR work are integrated with no duplicate owners or lost scientific functionality.
3. Each enabled runtime edge has producer/consumer conformance tests and evidence-bound results.
4. Every available MVP capability is exposed through the local API/research dossier with provenance and limitations.
5. Every unavailable/blocked module is explicit and fails closed; no missing value is presented as a negative result.
6. Patient-image and phantom/equipment-QA evidence remain separate.
7. The complete hospital technical-evaluation package is installable and reproducible from a tagged commit, with local-first privacy controls and no outbound image/PHI transfer by default.
8. Code, tests, reports, metrics and publishable artifacts are discoverable in GitHub under the solution ledger.
9. Exact-head CI, security and evidence gates pass before the release is labeled ready for external technical/research evaluation.

## Non-goals

This ADR does not assert that the current system is clinically validated, regulated, diagnostically accurate, physically certified, authorized for patient care, or ready to process non-approved institutional PHI. It does not authorize training a task whose source, patient-linkage, annotation or reference-standard gates remain blocked.
