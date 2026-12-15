> **Historical audit snapshot — superseded as of 2026-12-15.** This document captured the first inventory (32 branches / 22 PRs) and treated PR #22 as the current integration candidate. The repository subsequently created the conflict-reconciled consolidation chain **PR #24 → PR #25 → PR #26**. The current inventory is **36 branches / 26 PRs**. The authoritative continuation and current CI/gap status is `docs/integration/MASTER_CONSOLIDATION_PLAN.md` on branch `integration/aime-contract-bridge-20261215` (PR #26). PR #22 remains a source-history input; do not treat it as the complete integration line or use this snapshot's branch/PR counts as current.

# OncoPrecision — Master Integration Roadmap

**As of:** 2026-12-15  
**Canonical integration workline (current candidate):** `feat/mvp-end-to-end-image-execution-20261215` / PR #22  
**Architecture authority:** `docs/architecture/MASTER_PIPELINE_AND_PHASES.md` + `docs/integration/platform_module_registry.json`  
**Governance decision:** ADR-0040  
**Storage decision:** ADR-0039  
**Product status:** research prototype only; not a medical device; not for clinical use.

> This document is the consolidation map for all work already stored in this repository. It does not declare every module implemented. Its purpose is to preserve completed work, expose integration gaps, and define the exact order in which existing branches and scientific pathways become one executable platform.

## 1. Executive decision

**Do not rebuild OncoPrecision. Reconcile and complete the existing architecture.**

GitHub currently has 32 branches and 22 pull requests. The modern work is distributed across three related but non-identical lines:

1. **Research-platform line (PR #4–#9):** clean reconstruction, Research OS, immutable snapshots, execution provenance, replication and the E0.20 multi-dataset/multi-pathway architecture.
2. **Scientific feature line (PR #10–#19):** tissue-characterization contracts, VinDr spatial/detection work, source catalog, experiment/image-intelligence prototypes, canonical interoperability contracts, TC04, paired detection benchmark, CBIS/INbreast adapters and cohort admission.
3. **Platform/runtime line (PR #20–#22):** 17-module platform registry, runtime and storage ports, dataset connectivity, streaming/cache, autonomous image worker and Registry-backed Mammo-MX cohort execution.

The lines are **not yet fully reconciled**. In particular, the current PR #22 path is missing 92 commits from the latest E0.20 branch. That is a concrete integration gap, not a reason to discard either line.

## 2. Exact Git history finding

Comparison performed against the GitHub commit graph:

- E0.20 branch: `rebuild/e0-20-bcqe-first-training-pipeline`, head `1a416e06da900b30700b567a4c165d25842b8b04`.
- Current platform base: `rebuild/ci-e025-validation-20261214`, head `32254f24b2fb78cb0a3f439faf10455c137185e6`.
- Common ancestor: `2503a2e87ac7e2f9c15cc1e59e23381b6d593680`.
- E0.20 side: 92 commits ahead; CI-E025 side: 2 commits ahead.
- E0.20-only delta: 41 changed paths, including:
  - `src/oncoprecision/datasets/cbis_ddsm.py` and `inbreast.py`, with their tests and source audits;
  - expanded canonical adjudicated-mask and `training/segmentation.py` workflows;
  - changes to `experiments/training_result.py` and `scripts/training_orchestrator.py`;
  - reader-agreement SOP/ADR and pathway protocol/registry/matrix updates.
- Current PR #22 head `724cdd37db44fbda3fc5d231930c9ddca187f25c` is 131 commits ahead of the CI-E025 base. It therefore does not include those 92 E0.20-only commits.

The E0.20 delta must be brought into the canonical line before PR #22 is treated as the complete platform. Some files overlap; this requires a reconciliation merge/port with tests, not a blind overwrite.

## 3. Target architecture: one platform, parallel pathways

### 3.1 Shared platform/control plane

All pathways reuse the following common services:

- **Research OS:** research question, evidence catalog, protocol, ADR and endpoint/statistical-plan governance.
- **Data Intelligence:** dataset/source versions, rights/DUA, privacy, annotation semantics, patient linkage, task eligibility and split evidence.
- **AIME/Image Intelligence:** one authoritative DICOM intake/representation contract; immutable source pixels, explicit transforms, geometry and provenance.
- **Image QC + Scanner/Physics:** technical image QC and acquisition/equipment characterization with independent claims.
- **Storage/Streaming:** stable asset references, bounded raw-image cache, leases, integrity checks and governed durable artifact storage.
- **Experiment Intelligence:** frozen bundle, run identity, snapshots, provenance, event history, result adapter and artifact verification. This remains the only experiment lifecycle.
- **Uncertainty/QC Orchestrator:** stage-specific uncertainty and explicit PASS/REVIEW_REQUIRED/ABSTAIN decisions.
- **Evaluation/Reporting:** endpoint-specific evidence, confidence intervals, subgroup reports and reproducible dossier.
- **Research Interface/Deployment:** local-first viewer/reports and later institutionally governed deployment.

Experiment Intelligence orchestrates the pathways; it does not replace their scientific engines or invent their endpoints.

### 3.2 Pathway A — source intake, DICOM and image integrity

`Research OS → Data Intelligence → AIME → Image Representation → (Image QC + Scanner/Acquisition Characterization)`

Required outputs: source/dataset snapshot, admitted asset, DICOM representation, metadata, provenance, QC report/decision and scanner/acquisition profile.

Acceptance: one authorized non-test image completes the approved intake and image path; hashes/metadata are preserved; unsupported IOD/codec or missing rights abstain explicitly; no silent pixel transformation; outputs are registered to a frozen run.

### 3.3 Pathway B — anatomy, composition and quantitative characterization

`Image Representation + QC → ROI/Anatomy → BCQE → NVCE → MLLE → Uncertainty/QC → Evaluation`

Subtasks remain distinct:
- ROI whole-breast, valid-pixel and MLO pectoral masks.
- BCQE B0/B1 exploratory FCM; B2 spatial FCM only if justified; B3 supervised tissue components only with pixel-level expert references.
- BI-RADS/density reader-label agreement is a separate ordinal endpoint, not tissue segmentation.
- NVCE creates a prespecified, versioned feature panel with units, calibration and train-fold-only selection.
- MLLE performs deterministic 2D measurement with valid pixel spacing/geometry and uncertainty; it does not infer 3D volume from a projection.

Existing code to preserve: FCM primitives and Mammo-MX cohort route, mask manifests/reader audit, U-Net target-specific trainer, density/segmentation evaluators, and TC04 candidate implementation. Missing pieces must be wired into the canonical contracts rather than reimplemented.

### 3.4 Pathway C — full-field detection/localization (sibling path)

`Image Representation + QC + Annotation Set + Patient Split → Full-field Detection → Uncertainty/QC → Evaluation`

Detection must not depend on ROI to define its search boundary. If tiling is used, patient grouping happens first and coordinate round-trip/merge logic is tested. The detector needs task-specific boxes/points and reviewed negatives; absent annotation is UNKNOWN, not a negative.

Existing work to preserve: spatial manifests, patient-grouped split contracts, detector model factories, paired family benchmark, FROC metrics, confidence/calibration work, cohort admission runbook and sealed-test release gate.

VinDr patient-level execution remains blocked until an authorized longitudinal patient identity/grouping strategy is demonstrated. A study/exam ID is not a patient ID.

### 3.5 Pathway D — pathology-linked malignancy (conditional)

`Detection Lesion Candidate + Verified Lesion/Patient/Specimen/Histopathology Linkage → Malignancy Model → Calibration/Uncertainty → Evaluation`

This pathway remains **BLOCKED** until the exact correspondence, permissions and reference standard are verified. BI-RADS, unbiopsied cases, or a generic image-level diagnosis must never substitute for pathology-linked malignancy labels.

### 3.6 Pathway E — phantom, physics and equipment QA (separate research path)

`Approved Phantom/Equipment Acquisition Blocks → Scanner/Physics Metrology → QA Evidence Registry → Uncertainty → Independent Evaluation`

This path shares provenance, storage and reporting but not patient-image labels or model endpoints. It retains the existing uniformity, response/noise, MTF, NPS/NNPS, DQE, GUM/JCGM 101, repeatability and equipment-QA work. Physical measurements, traceable instruments, independent reference calculations and qualified physicist review remain separate evidence gates.

### 3.7 Cross-pathway outputs

Detection, BCQE, MLLE, QC and malignancy (only when unblocked) feed task-specific evaluation. Every pathway emits versioned result/artifact contracts to the same Experiment Registry. The final research dossier combines results without conflating reference standards or claiming clinical validity.

## 4. Execution order: how the platform becomes operational

| Order | Work package | Existing foundation | Exit condition |
|---|---|---|---|
| 0 | Preserve assets and freeze architecture authority | S0/G0, ADRs, Research OS, master pipeline, registry | All refs retained; one roadmap, module registry and matrix are authoritative |
| 1 | Reconcile code histories | E0.20 PR #4–#9 and E0.26–E0.31 PR #20–#22 | Canonical branch contains both histories; no lost E0.20 feature delta; conflicts tested |
| 2 | Complete common source/data plane | PR #12, #18, #20–#21, AIME and catalog | Dataset/task eligibility is authoritative; rights, privacy, patient linkage and exact asset identity fail closed |
| 3 | Complete common image vertical slice | PR #20 plus AIME/QC/scanner modules | One authorized image runs end-to-end through Data→AIME→QC/Scanner with Registry evidence |
| 4 | Complete storage/streaming lifecycle | PR #21–#22 + ADR-0039 | Raw cache stays within budget; exact re-fetch verified; durable artifacts/checkpoints protected |
| 5 | Complete ROI/BCQE route | PR #9, #16, #22 + mask/U-Net work | Frozen Mammo-MX exploratory FCM pilot; expert-mask supervised work remains separate until mask admission |
| 6 | Complete detection route | PR #11, #17, #19 + spatial/detector work | Authorized patient-grouped cohort, benchmark and validation-only model selection; sealed test only by controlled release |
| 7 | Integrate NVCE/MLLE | TC04 and E0.20/PR #16 | Feature registry, units, calibration, geometry, repeatability and runtime adapter tests |
| 8 | Keep malignancy gated | E0.20 pathway/protocol and PR #19 evidence | Remains blocked until pathology linkage; then its own frozen cohort/runner |
| 9 | Complete physical QA route | E0.20 + existing phantom modules + TC04 candidates | Independent physical acquisition blocks, traceable sources, reference agreement and physicist review |
| 10 | Complete cross-stage uncertainty/QC/evaluation | E0.17–E0.19, existing QC/evaluation | Each pathway produces endpoint-specific metrics, uncertainty/abstention and verified artifact receipts |
| 11 | Complete research interface and controlled deployment | architecture and product backlog | One locally inspectable case dossier; no PHI/image export by default; security/backup/recovery tested |

The work can proceed in parallel only where contracts and prerequisites are independent. Do not start multiple overlapping runners for the same task.

## 5. PR ledger — all 22 pull requests

| PR | Branch / subject | Current state and dependency | Canonical treatment |
|---|---|---|---|
| #1 | `sprint/S0` — original asset sealing and Mammo-MX acquisition script | Open Draft; based on main | Preserve forensic manifests, sealing and offline acquisition utilities as asset-protection foundation; does not replace modern runtime. |
| #2 | `sprint/G0-automation` — backup, isolated sandbox and resumable acceptance | Open; based on #1 branch | Preserve G0 backup/sandbox/restore capabilities as repository and local research-environment safety tooling. Physical Windows/USB acceptance remains distinct from CI. |
| #3 | `sprint/S1` — thesis/strategy and hybrid plan | Open Draft; based on #1 branch | Preserve approved scientific/product decisions; consolidate into current canonical architecture, not a competing codebase. |
| #4 | `rebuild/research-platform-20261211` — clean research platform | Open Draft; based on main | Foundational ancestor of modern Research OS, AIME, metrology, QC and evidence platform. |
| #5 | `rebuild/e0-16-immutable-run-input-snapshot` | Open Draft; based on #4 | Preserve immutable run inputs and snapshot verification. |
| #6 | `rebuild/e0-17-execution-provenance-assurance` | Open Draft; based on #5 | Preserve Ed25519 execution provenance/trust-store contract. |
| #7 | `rebuild/e0-18-multirun-replication-recovery` | Open Draft; based on #6 | Preserve bounded replicate recovery and separate attempt registries. |
| #8 | `rebuild/e0-19-scientific-replication-aggregation` | Open Draft; based on #7 | Preserve fixed-N independent-unit analysis and scientific result aggregation. |
| #9 | `rebuild/e0-20-bcqe-first-training-pipeline` | Open Draft; based on #8 | Core multi-dataset/multi-pathway training line; must be included in the canonical integration branch. |
| #10 | `contracts/04-tissue-quantitative-characterization` | Open Draft; based on S0 | Preserve TC04 schemas/task contracts; map them to the canonical BCQE/NVCE/MLLE and Experiment contracts. |
| #11 | `feat/detection-intelligence-e021-20261214` | Open; based on an older E0.20 snapshot; diverged | Selectively port spatial annotation, patient-linkage evidence, detector and patient-split changes; revalidate against current catalog/masks. |
| #12 | `feat/data-intelligence-foundation-20261214` | Closed/merged into E0.20 branch, not main | Its merged catalog/fail-closed work belongs to the E0.20 history; the later branch head contains further deltas. |
| #13 | `feat/experiment-intelligence-contracts` | Open; based on S0 | Preserve useful v1 event/schema contracts only after mapping to the canonical `src/oncoprecision/experiments` Registry; do not create a parallel registry. |
| #14 | `feat/image-intelligence-validation` | Open Draft; based on S0 | Preserve useful data/image intelligence components and tests by selective port to canonical `datasets`, `dicom`, `pipeline` and QC modules; do not create a second AIME path. |
| #15 | `docs/foundation-contracts-v1-final` | Open Draft; based on older E0.20 snapshot; diverged | Crosswalk and reuse canonical dataset/image/task/result contracts. Resolve duplicate schema locations and duplicate ADR numbering before adoption. |
| #16 | `feat/tc04-bcqe-fcm-b0-pipeline` | Open Draft; based on S1; 235 commits | Preserve TC04 algorithms, NVCE/MLLE methods, contracts, fixtures and reproducible B0 pilot. Port under canonical package/contracts; do not wholesale merge the standalone `bcqe/` and `oncoprecision_platform/` trees. |
| #17 | `feat/detection-intelligence-e022-20261214` | Open; based on older E0.20 snapshot; diverged | Port the paired detector benchmark and evaluation delta to the reconciled detection engine. |
| #18 | `feat/cbis-inbreast-source-adapters-20261214` | Open Draft; based on older E0.20 snapshot; diverged | Port source-specific CBIS-DDSM/INbreast adapters, audits and tests; maintain participant crosswalk, written-rights and coordinate gates. |
| #19 | `feat/detection-cohort-admission-e023-20261214` | Open; based on E021; diverged | Port governed cohort admission, spatial manifest, evidence templates, patient split and sealed-test workflow; maintain VinDr patient-linkage block. |
| #20 | `feat/platform-integration-e026-20261214` | Open Draft; based on CI-E025 | Preserve 17-module/33-edge graph, typed ports, integration runtime, Data→Image→QC adapters and local storage. |
| #21 | `rebuild/database-connectivity-20261214` | Open Draft; based on #20 | Preserve pointer catalog, provider access probes, selective retrieval, hash cache, leases and safe cleanup. |
| #22 | `feat/mvp-end-to-end-image-execution-20261215` | Open Draft; based on #21 | Preserve autonomous image worker and registry-backed Mammo-MX cohort FCM. Must be reconciled with the missing 92 E0.20 commits and pass exact-head CI. |

**Important:** PR #12 is merged only into the E0.20 feature branch, not into `main`. PR numbers do not define a safe merge order when their base commits diverge.

## 6. Branch ledger — all 32 repository branches

### Modern research/platform chain
- `rebuild/research-platform-20261211` — PR #4 head.
- `rebuild/e0-16-immutable-run-input-snapshot` — PR #5.
- `rebuild/e0-17-execution-provenance-assurance` — PR #6.
- `rebuild/e0-18-multirun-replication-recovery` — PR #7.
- `rebuild/e0-19-scientific-replication-aggregation` — PR #8.
- `rebuild/e0-20-bcqe-first-training-pipeline` — PR #9.
- `feat/mvp-052-dag-engine-orchestration` — ancestor of E0.20; E0.20 is 38 commits ahead of it, so no unique commits were detected relative to E0.20.
- `feat/e0-16-immutable-run-input-snapshot` — exact same head SHA as PR #4 / `rebuild/research-platform-20261211`; classify as duplicate ref, not separate work.
- `feat/data-intelligence-foundation-20261214` — PR #12 feature branch, merged into E0.20 at an earlier head; later branch head contains additional work.

### Platform integration and CI snapshots
- `rebuild/ci-e022-validation-20261214` — validation snapshot.
- `rebuild/ci-e023-validation-20261214` — validation snapshot.
- `rebuild/ci-e024-validation-20261214` — validation snapshot.
- `rebuild/ci-e025-validation-20261214` — platform base used by PR #20; also same head as `feat/detection-intelligence-e023-20261214`.
- `feat/detection-intelligence-e023-20261214` — exact same head SHA as CI-E025; alias of that validation/platform checkpoint.
- `feat/platform-integration-e026-20261214` — PR #20.
- `rebuild/database-connectivity-20261214` — PR #21.
- `feat/mvp-end-to-end-image-execution-20261215` — PR #22, current candidate integration head.

### Divergent scientific feature branches
- `feat/detection-intelligence-e021-20261214` — PR #11.
- `feat/detection-intelligence-e022-20261214` — PR #17.
- `feat/detection-cohort-admission-e023-20261214` — PR #19.
- `feat/cbis-inbreast-source-adapters-20261214` — PR #18.
- `feat/tc04-bcqe-fcm-b0-pipeline` — PR #16.
- `contracts/04-tissue-quantitative-characterization` — PR #10.
- `docs/foundation-contracts-v1-final` — PR #15.
- `docs/foundation-contracts-v1` — predecessor contracts branch; compare with final contracts before adoption.
- `feat/experiment-intelligence-contracts` — PR #13.
- `feat/image-intelligence-validation` — PR #14.

### S0/G0 preservation and strategy
- `sprint/S0` — PR #1.
- `sprint/G0-automation` — PR #2.
- `sprint/S1` — PR #3.
- `feat/batch-execution-engine` — exact same head SHA as `sprint/S0`; classify as duplicate ref.

### Root
- `main` — only original upload baseline at commit `6f6d5ea23a8f8b743bd290093bdd06d3be37287f`; it is not the modern research-platform integration branch.

No branch is to be deleted as part of reconciliation. Duplicate/ancestor classification is informational until a separate retention review authorizes ref cleanup.

## 7. Contract and runtime integration backlog

The platform module registry defines 17 modules and 33 dataflow connections. At the current PR #22 head, 3 edges are runtime-conformance-verified and 30 are contract-mapped but not runtime-wired.

The 30 remaining handoffs must be implemented and tested, grouped by pathway:

- **Scanner/Physics (2):** Image Intelligence → Scanner/Physics (`IMAGE_REPRESENTATION`, `IMAGE_METADATA`).
- **ROI/Anatomy (2):** Image Intelligence → ROI (`IMAGE_REPRESENTATION`); Image QC → ROI (`QC_REPORT`).
- **BCQE (2):** Image Intelligence → BCQE (`IMAGE_REPRESENTATION`); ROI → BCQE (`ANATOMY_MASK`).
- **NVCE (2):** Image Intelligence → NVCE (`IMAGE_REPRESENTATION`); BCQE → NVCE (`COMPOSITION_MAP`).
- **MLLE (4):** ROI → MLLE (`ANATOMY_MASK`); BCQE → MLLE (`COMPOSITION_MAP`); NVCE → MLLE (`FEATURE_SET`); Image Intelligence → MLLE (`IMAGE_METADATA`).
- **Detection (4):** Image Intelligence → Detection (`IMAGE_REPRESENTATION`); Image QC → Detection (`QC_REPORT`); Data Intelligence → Detection (`ANNOTATION_SET`, `PATIENT_SPLIT`).
- **Malignancy (2):** Detection → Malignancy (`LESION_CANDIDATE_SET`); Data Intelligence → Malignancy (`PATHOLOGY_LINKAGE_EVIDENCE`).
- **Uncertainty (3):** Detection → Uncertainty (`DETECTION_RESULT`); BCQE → Uncertainty (`COMPOSITION_MAP`); MLLE → Uncertainty (`MEASUREMENT_SET`).
- **QC Orchestrator (2):** Image QC → QC Orchestrator (`QC_REPORT`); Uncertainty → QC Orchestrator (`UNCERTAINTY_REPORT`).
- **Evaluation (4):** Detection → Evaluation (`DETECTION_RESULT`); Malignancy → Evaluation (`MALIGNANCY_RESULT`); MLLE → Evaluation (`MEASUREMENT_SET`); QC Orchestrator → Evaluation (`QC_REPORT`).
- **Research Interface (3):** Experiment Intelligence → Research Interface (`RESULT_BUNDLE`); QC Orchestrator → Research Interface (`QC_REPORT`); Evaluation → Research Interface (`EVALUATION_REPORT`).

The count above is derived from the current version 0.4.0 module registry. Runtime conformance tests must prove that the exact data object, evidence, hash, run identity and failure/abstention state survive each handoff.

The 3 already verified edges are Data Intelligence → Image Intelligence (`ADMITTED_IMAGE_ASSET`), Image Intelligence → Image QC (`IMAGE_REPRESENTATION`) and Image Intelligence → Image QC (`IMAGE_METADATA`).

## 8. Dataset/task compatibility — no universal dataset switch

| Dataset/source | Appropriate candidate tasks | Current limiting gates |
|---|---|---|
| Mammo-MX | Reader-density agreement; exploratory B0/B1 FCM; Mexican-domain characterization | Rights/admission, metadata/sample integrity, patient linkage, frozen split; D1–D4 are not tissue masks and B0–B6 are not pathology |
| VinDr-Mammo | Reader-box full-field detection; source/annotation audit | Restricted PhysioNet DUA; longitudinal patient identity/grouping unresolved; no pathology truth |
| CBIS-DDSM | Source-specific mass/calcification localization and eligible pathology subset | Participant↔DICOM crosswalk; annotation and pathology mapping; digitized film is a separate acquisition domain |
| INbreast | DICOM/XML localization and contour tasks | Written reuse terms; pinned release; XML/DICOM coordinate and patient-linkage audit |
| Institutionally reviewed expert-mask cohort | Whole-breast/pectoral/tissue-component segmentation | Dual-reader adjudication, privacy, exact source hash, patient split and target-specific frozen protocol |
| Phantom/repeat acquisitions | Physics, metrology, MTF/NPS/DQE and equipment QA | Independent acquisition blocks, traceable dosimetry/calibration, protocol and qualified-physicist review |

A source can be eligible for one task and blocked for another. Cross-dataset pooling requires a separate harmonization/domain experiment. Do not start training by selecting the dataset with the easiest download.

## 9. CI and real-data acceptance gate

### Latest completed code-bearing CI for PR #22 (head `724cdd37`)

- Windows Python 3.14 full test suite: PASS.
- Linux Python 3.12: **869 passed, 1 failed, 9 skipped**. The failure is `tests/test_input_snapshot.py::test_snapshot_cleanup_removes_read_only_files_and_directories` (`AssertionError: assert not True`).
- Separate CPU TorchVision detector/U-Net synthetic smoke: PASS.
- Production dependency vulnerability audit: PASS.
- PR change-traceability contract: PASS.
- Cloudflare Workers build check named `Workers Builds: oncoprecision`: FAILURE; diagnose or explicitly classify as unrelated/retired deployment check before merge.
- This means the latest completed code-bearing head was not fully green, despite the earlier code-bearing commit `ad4f75b` reporting 868 passed, 9 skipped.

### Latest documentation-only head

The master-roadmap/documentation commits advance the branch to `803229225834736fa8b57ca142ee9153132fd29c` without changing Python source or tests. GitHub reports the PR test workflow and CPU synthetic model smoke as **in progress** on that exact HEAD. Do not describe the old `724cdd37` result as the new HEAD result; wait for the current checks to complete before a merge decision.

### Required release progression

1. Fix exact-head Linux failure and establish a green cross-platform CI run.
2. Reconcile E0.20's missing 92 commits and re-run the full suite on the combined tree.
3. Ensure source/wheel installation, CLI smoke, type/security/dependency/traceability checks and optional CPU Torch smoke remain green.
4. Prepare one authorized, governance-approved, non-test mammogram and exact source checksum.
5. Execute Data Intelligence → AIME → QC/Scanner and one selected pathway (initially Mammo-MX BCQE exploratory pilot or another task with the cleanest authorized reference).
6. Register every input/output artifact in the existing Experiment Registry; verify hashes, split/protocol/commit/runtime and output receipt.
7. Verify cache eviction and exact re-fetch; demonstrate durable metrics/checkpoints remain accessible.
8. Expand to detection, segmentation, NVCE/MLLE and physical QA only after their task-specific gates.
9. Keep malignancy blocked until verified pathology correspondence exists.

Synthetic CI success is software evidence only. It does not establish dataset rights, medical privacy, biological/physical truth, model performance, external generalization, regulatory status or clinical utility.

## 10. Rules to prevent working from zero again

- Every new task starts by reading this roadmap, the module registry, task/dataset compatibility, pathway/protocol record and current matrix.
- Before coding, identify an existing implementation, test, schema, ADR and branch that already covers the requirement.
- Extend or adapt the existing canonical module. A second implementation requires an ADR explaining why.
- Every PR lists the branch/commit/PR assets reused and any deliberate supersession.
- No module is considered integrated until its runtime conformance tests pass.
- Update the master module registry, matrix and `docs/STATE.md` together when a real status changes.
- Preserve the original scientific methods and data/reference distinctions. The integration runtime orchestrates; it must not silently change endpoint meaning.
- Never mark a pathway complete solely because a CLI, placeholder adapter, protocol JSON or synthetic smoke exists.

**This roadmap is the integration authority until a later version supersedes it through ADR. It is a consolidation plan, not a claim that the target platform is already complete.**
