# ADR-0040 — Canonical integration line for all OncoPrecision pathways

- **Status:** ACCEPTED — integration policy; implementation is in progress.
- **Date:** 2026-12-15.
- **Decision owner:** OncoPrecision project owner.
- **Authority:** `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`, `docs/integration/platform_module_registry.json`, `docs/integration/MASTER_INTEGRATION_ROADMAP.md`, and `docs/validation/master_validation_matrix.json`.
- **Related:** ADR-0022–ADR-0039; E0.20; E0.26–E0.32.

## Context

OncoPrecision's engineering history is distributed across multiple branches and pull requests. The repository has one modern research-platform lineage (PR #4–#9), separate scientific feature branches (PR #10–#19), and a later platform-integration/streaming lineage (PR #20–#22). The current PR #22 branch is not a complete union of those lines.

The branch comparison is conclusive:
- The latest E0.20 branch `rebuild/e0-20-bcqe-first-training-pipeline` and the base of PR #20, `rebuild/ci-e025-validation-20261214`, diverge from common ancestor `2503a2e87ac7e2f9c15cc1e59e23381b6d593680`.
- E0.20 is ahead by 92 commits; the CI-E025 base is ahead by 2 commits.
- Those 92 E0.20 commits change 41 paths, including CBIS-DDSM and INbreast adapters, adjudicated-mask and U-Net enhancements, Experiment Training Result Adapter binding, training orchestrator, pathway protocols and source/task registries.
- PR #22 is 131 commits ahead of the CI-E025 base. It does not contain those 92 E0.20-only commits.
- Several other scientific PRs (#11, #17, #18 and #19) are also based on older E0.20 snapshots and have diverged.

These commits remain available in GitHub branches/PRs. The risk is integration omission, not evidence of deletion.

## Decision

### 1. One canonical product architecture, multiple scientific pathways

OncoPrecision is one research platform with a shared data/identity/governance plane, AIME/image representation, storage/provenance, experiment control, evaluation and reporting. Scientific pathways remain independent typed workflows. Do not force all algorithms into one serial chain.

The canonical paths are:
1. Research Operating System and source/task governance.
2. Data Intelligence → AIME → image representation, with common image QC and scanner/acquisition characterization.
3. ROI/anatomy → BCQE → NVCE → MLLE for anatomical, composition, feature and quantitative characterization.
4. Full-field Detection as a sibling of ROI/BCQE, not a child of ROI. ROI must never suppress the detector's search field.
5. Malignancy only after verified image–lesion–patient–specimen–histopathology correspondence; otherwise remain BLOCKED.
6. Phantom/equipment QA as a separate physical-measurement pathway, not patient-image ML.
7. Uncertainty/QC orchestration, evaluation, experiment evidence and reporting across every pathway.

### 2. Preserve all existing work; consolidate by evidence and contracts

- Do not reset, recreate or replace the modern research platform.
- Do not delete, force-push, squash away or close a branch merely because another branch is newer.
- Treat GitHub PRs and immutable commit SHAs as the audit trail for existing work.
- Preserve distinct code, tests, protocols, schemas and scientific decisions. A duplicate or superseded branch is classified as an alias/ancestor only after a commit comparison.
- For divergent branches, port the feature delta onto the canonical line using the shared contracts and tests. Do not merge their entire old tree blindly.
- Retain prior implementations as reference/provenance when a canonical replacement is chosen. Document the supersession relation and the tests proving equivalence or intentional change.
- Do not create parallel Experiment Registries, dataset catalogs, AIME readers, result stores or independent pathway runners when an existing canonical component can be extended.

### 3. Canonical integration baseline

The target integration branch must contain the union of:
- the modern E0.20 research platform and its 92 subsequent commits;
- the E0.26/E0.27 platform module graph, contracts, runtime and storage ports;
- E0.28/E0.29 dataset connectivity, pointer catalog, selective retrieval and bounded cache;
- E0.30/E0.31 autonomous single-image processing and registry-backed Mammo-MX cohort FCM;
- scientifically valid, task-specific additions from PR #10–#19 and the independent TC04/S0 work.

The current PR #22 branch is a valuable integration line, but is not by itself that canonical union. A dedicated reconciliation branch/PR must be based on the current E0.20 head, then incorporate the E0.26–E0.31 delta and resolve overlap in catalog, masks, experiment results, training orchestration, validation matrix and state documentation. All original branch heads remain untouched during reconciliation.

### 4. Runtime conformance is the definition of "integrated"

A module is not integrated because a class, CLI, contract, import or architecture diagram exists. Integration requires:
- a versioned input/output contract;
- an explicit producer and consumer adapter;
- runtime wiring through the authoritative integration runtime or an approved pathway-specific orchestrator;
- evidence and provenance checks at the handoff;
- a conformance test with positive, negative, missing-evidence and failure/abstention cases;
- registration of outputs and artifact hashes in the existing Experiment Registry;
- a status update in the module registry, state file and validation matrix.

The platform registry currently defines 17 modules and 33 typed dataflow connections. Three connections are marked `RUNTIME_CONFORMANCE_VERIFIED`; 30 remain `CONTRACT_MAPPED_RUNTIME_WIRING_PENDING`. No pending connection may be relabeled verified without executable conformance evidence.

### 5. Pathway execution and shared evidence lifecycle

Every research pathway uses the same evidence lifecycle:
`question/hypothesis → source/task eligibility → approved intake → immutable patient/acquisition split → frozen protocol and experiment bundle → pathway execution → QC/uncertainty → endpoint-specific evaluation → result/artifact verification → reproducible dossier`.

Patient-image research cohorts split by patient before tiling, cropping, augmentation or feature selection. Phantom QA uses independent physical acquisition blocks. Synthetic fixtures use test-case groups. Malignancy uses exact lesion-to-specimen/pathology linkage. These units are not interchangeable.

### 6. Branch/PR reconciliation rule

The exhaustive PR/branch map and target treatment are maintained in `docs/integration/MASTER_INTEGRATION_ROADMAP.md`. Every existing PR has one of these dispositions:
- preserve as a foundational ancestor;
- integrate as a dependent platform increment;
- selectively port its feature delta from a divergent base;
- retain as scientific contract/reference pending evidence;
- classify as an exact duplicate/ancestor or validation snapshot;
- keep blocked until its scientific/rights prerequisites are met.

No PR is merged to `main` just to make the PR count decrease. Merge only after the full resulting tree—not merely the source branch—passes the required checks.

## Consequences

- The project has one source of architectural truth and a single, reviewable integration path.
- Scientific pathways retain independent reference standards, data eligibility and acceptance criteria.
- Existing work is recoverable by branch/commit and cannot silently disappear during integration.
- The current 30 pending runtime edges become explicit engineering tasks rather than vague "future integration".
- A complete system is achieved through validated vertical slices and then expanded across pathways; no new clean-room rebuild is authorized by this ADR.

**Research prototype only; not a medical device; not for clinical use.**
