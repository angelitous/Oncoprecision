# ADR-0040 — Canonical integration line for all OncoPrecision pathways

- **Status:** ACCEPTED — integration policy; implementation remains in progress.
- **Date:** 2026-12-15.
- **Authority:** `docs/integration/MASTER_CONSOLIDATION_PLAN.md` and `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`.
- **Current integration candidate:** `integration/dataset-size-independent-storage-20261215` (PR #29, Draft; stacked on PR #28).
- **Related:** ADR-0039; PRs #24–#29; E0.20; E0.26–E0.39.

## Context

OncoPrecision's modern implementation is preserved across multiple branches and pull requests. The initial scientific foundation (E0.20) and the later platform/runtime work (E0.26–E0.31) evolved on divergent Git histories. The initial consolidation PR #23 was a mergeability probe and was closed unmerged. The project then created a conflict-reconciled two-parent integration in PR #24, followed by Foundation Contracts v1 in PR #25 and an AIME intake bridge in PR #26.

The current candidate branch `integration/aime-contract-bridge-20261215` contains the sequential integration chain:
`E0.20 + E0.31 runtime (PR #24) → Foundation Contracts v1 (PR #25) → AIME contract bridge (PR #26)`.

This is a continuing integration candidate, not a complete or clinically validated platform. PRs #24–#27 remain open Drafts, and `main` remains the original one-file baseline.

## Decision

### 1. One platform, parallel scientific pathways

Keep one governed shared plane:
`Research OS → Data Intelligence/task eligibility → AIME/Image Representation → Image QC + Scanner/Acquisition Characterization`.

Keep scientific workflows independent and typed:
- Composition/anatomy: ROI → BCQE → NVCE → MLLE.
- Full-field Detection is a sibling pathway; ROI may provide context but cannot silently constrain the detector's field of search.
- Malignancy remains BLOCKED until exact lesion→patient→specimen→histopathology linkage and use rights are verified.
- Phantom/physics/equipment QA is a separate physical-measurement pathway, not patient-image ML.
- Uncertainty/QC, Evaluation, Experiment Intelligence and Research Reporting are cross-cutting and reuse one Registry lifecycle.

### 2. Preserve history and existing implementations

- Preserve all existing branch heads, PR histories, scientific protocols, schemas, tests, ADRs, source audits and code.
- Do not restart or replace the modern E0.20 foundation.
- Treat PR #24 as the structural union of E0.20 and the #22 platform/runtime line. The merge commit `fcaacd4f3013bbfbb75dee8ac8fb377fb15c7159` has two parents: the consolidation base `d166accf6e8ffbb4ebb32ae9a7b78bef0cc4d8dc` and the PR #22 source head `e8842d5ab80eb6c8a5943a033bdbec2110839ed4`.
- Keep the E0.20-only source audits, reader-agreement decisions, CBIS-DDSM/INbreast modules and tests, and Experiment Registry pathway-integration contract. They have been confirmed present in the current PR #26 tree.
- Where both historical and newer implementations coexist (for example, source-specific CBIS-DDSM/INbreast modules and the new `datasets/source_adapters/*` APIs), define one canonical public owner, migrate callers and preserve regression coverage. Do not remove either line until parity/migration tests pass.
- Preserve PR #23 as closed, unmerged history; it is superseded by PR #24. Do not recreate its merge attempt.
- No branch deletion, force-push or rewrite is part of this decision.

### 3. Canonical integration sequence

1. PR #24: reconcile the scientific E0.20 foundation with the E0.31 platform/runtime, retaining both histories and the E0.20-only assets.
2. PR #25: add normative Dataset/Image/Task/Experiment/Result v1 schemas, packaged schema resources, an offline validator and CLI without replacing current AIME, DataCatalog or Experiment Registry.
3. PR #26: expose an opt-in AIME `intake --emit-contracts` bridge; generate contracts only from actually admitted/processed content and canonical task eligibility; bind outputs into existing run-integrity evidence.
4. Reconcile remaining PR #10–#19 and standalone TC04 assets into canonical owners. Preserve task-specific protocols/reference standards.
5. Implement pathway runtime adapters and conformance tests. Update the module registry only when the executable handoff passes.
6. Complete one authorized real-image vertical acceptance, then expand across independent pathways. No production/main merge until exact-head checks and acceptance gates pass.

### 4. Definition of integration

A schema, module class, import, CLI flag or registry edge alone does not prove runtime integration. Every enabled handoff requires:
- typed, versioned contract and explicit producer/consumer;
- runtime adapter or approved pathway runner;
- rights, identity, source hash, geometry/units, protocol and run-context evidence;
- positive, missing-input, mismatch and failure/abstention tests;
- artifact receipt and hash verification through the existing Experiment Registry;
- exact-head CI and synchronized State/matrix/architecture updates.

### 5. Scientific and data boundaries

- Missing labels remain UNKNOWN, not negative.
- Density reader labels, tissue masks, boxes, lesion contours and histopathology remain distinct reference standards.
- Patient grouping precedes crops, tiles, augmentation and feature selection.
- VinDr patient-level training remains blocked until a stable authorized longitudinal patient identity strategy is verified.
- Dataset access/contract PASS is not legal authorization, patient privacy approval, model training, scientific validity or clinical validation.
- Malignancy remains blocked without lesion/patient/specimen/pathology linkage.
- Raw images, PHI, credentials, patient crosswalks and model weights remain outside Git.

## Current status (2026-12-15)

- Repository inventory after the integration branches appeared: 36 branches and 26 PRs.
- PR #23: closed unmerged, superseded by PR #24.
- PR #24: open Draft; E0.20 + E0.31 two-parent integration present. Linux/Python 3.12: 896 passed, 9 skipped; Windows/Python 3.14: 895 passed, 10 skipped; core static/type/security/build/audit/traceability and CPU detector/U-Net smoke reported passing.
- PR #25: open Draft; Foundation Contracts v1 and validator added. Its core static/test, Windows, dependency, traceability and CPU synthetic checks report passing.
- PR #26: open Draft; optional AIME contract bridge added. At the latest check, PR traceability, dependency audit and CPU model smoke had passed; the Linux/static and Windows full-suite jobs were still in progress. Recheck the exact current head before any merge decision.
- The module registry has 17 modules and 33 dataflow connections. Only 3 are runtime-conformance-verified; 30 remain pending.
- The code line is consolidated structurally, but full pathway runtime wiring, one authorized real-image pilot, real cohort training, physical QA and external validation remain open.

**Conclusion:** Continue from PR #26 and the E0.20+E0.31 consolidated tree. Do not rebuild the platform from zero and do not treat the consolidation chain as proof that every scientific pathway is already operational.


## Additional scientific pathway increment — PR #27

The canonical integration chain now includes PR #27, `integration/tc04-pathway-engines-20261215`, stacked on PR #26. It preserves the original TC04 code through a two-parent merge and adds NVCE/MLLE modules, their tests, contracts and handoff documentation. PR #27 remains Draft; exact-head CI was queued at the latest poll. These modules are not considered runtime-integrated until their canonical producer/consumer adapters and Experiment Registry handoffs pass conformance tests. The repository inventory is 37 branches / 27 PRs; the main branch remains unchanged.


## PR #27 synchronization update

The TC04 NVCE/MLLE increment is tracked in PR #27 and is now synchronized onto the current PR #26 AIME bridge. Latest merge commit `93818a8fd4e0a9c040d29cf5ab9e53bc1e0f7973` has first parent `89935336a9579df8496aa359d7c294feb2e9338a` (finalized PR #26 head) and second parent `fbd9c2b5320a1100ca342bbcd74715f1c1557763` (prior TC04 merge preserving the original source history). Direct comparison shows zero commits behind and a 15-path TC04-specific delta. PR #27 remains Draft; at latest poll CPU smoke was in progress and other checks queued. NVCE/MLLE still require runtime conformance and Experiment Registry result binding.


## PR #29 storage acceptance follow-up

The storage integration remains stacked on PR #28. The selected-checkpoint and reusable-feature archive rules now validate provenance at the shared record-write boundary for both byte and file APIs. Storage accounting can include optional source originals, feature caches, software/logs and backup roots. The Mammo-MX cohort cache reuses already-local source copies; it does not remove its original data_root. A real authorized remote-source pilot is still required before claiming the 50.7 GB → 2 GB scenario as an observed saving.


## Live integration status — 2026-12-16

The canonical chain now runs through PR #29: E0.20/E0.31 consolidation (#24), Foundation Contracts v1 (#25), AIME contract bridge (#26), TC04 NVCE/MLLE (#27), non-malignancy runtime adapters (#28), and local bounded cache/artifact storage (#29). These remain Draft pull requests; none of these increments has been promoted to `main`.

PR #27 current head `4f761f7dac52b3de8c1417dfb8459adc3874ec22` passed exact-head CPU smoke and continuous assurance (runs `49713249987` and `49713249996`). PR #28 current head `62c0d54317a1d93baddfa29230952bfcc192de2b` passed CPU push smoke `49713523251`; exact-head continuous assurance and PR-triggered checks were still running at the latest observation. PR #29's previous head `935707ceaddc91d3a79688d6c8295ce53c06cb10` passed both exact-head workflows; the new synchronized head must be revalidated.

Runtime policy remains 30/33 non-malignancy edges verified and three Malignancy edges blocked by policy. No real-cohort result, equipment acceptance, external validation or clinical-use authorization is inferred from synthetic CI.


## PR #30 — Mammo-MX acquisition version normalization (2026-12-16)

PR #30 adds a narrow normalization function for Zenodo's optional leading `v`/`V` prefix and surrounding whitespace before comparing metadata with the pinned `EXPECTED_VERSION`. The canonical version is persisted in the acquisition manifest; unexpected versions remain fail-closed. DOI/record identity, file catalogue, license evidence, checksums, cohort selection and download scope are unchanged. Mocked publisher tests do not establish a live acquisition or dataset admission.

The PR #30 prior head `78563ff201117a5048e3fab3c5b33231f980bd2d` passed exact-head continuous assurance and CPU synthetic smoke (runs `49641184175` and `49641184167`). It has been synchronized with PR #29 head `a2b0ee2e0aed53fd7e987ca2eba5727427ce6b03`; the new merge head requires fresh exact-head CI.


## PR #31 — unified Windows local runtime entrypoint

PR #31 adds scripts/windows/Start-OncoPrecision.ps1 as a single control facade over existing package, acquisition, training orchestration, streaming CLI and Task Scheduler owners. It reuses existing queues, caches, storage, Experiment Registry and training adapters. Metadata-only acquisition and AIME admission-draft preparation remain separate from DICOM processing; the latter leaves the DatasetRecord PENDING / REQUIRES_REVIEW.

The prior PR #31 head 0ad5f6c624d4ab6b19752984dd3a01227d21388f passed assurance and CPU synthetic smoke (49712560300 / 49712560198). It has now been synchronized onto PR #30 current head a81089d2e18bbbb372534daad72595d700733587; exact-head CI is required for the new commit. The operator confirmed a metadata-only Metadata.csv acquisition, but has not confirmed local Windows setup, Task Scheduler execution, DICOM processing or a cohort run.