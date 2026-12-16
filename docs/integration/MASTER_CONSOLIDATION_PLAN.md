# Master Consolidation Plan — OncoPrecision

**Status:** ACTIVE INTEGRATION CONTROL DOCUMENT  
**Date:** 2026-12-16  
**Current integration line:** `integration/dataset-size-independent-storage-20261215` — PR #29, Draft, stacked on PR #28  
**Consolidation chain:** [PR #24](https://github.com/angelitous/Oncoprecision/pull/24) E0.20 + E0.31 → [PR #25](https://github.com/angelitous/Oncoprecision/pull/25) Foundation Contracts v1 → [PR #26](https://github.com/angelitous/Oncoprecision/pull/26) AIME bridge → [PR #27](https://github.com/angelitous/Oncoprecision/pull/27) TC04 NVCE/MLLE → [PR #28](https://github.com/angelitous/Oncoprecision/pull/28) full runtime edges + research-space specification → [PR #29](https://github.com/angelitous/Oncoprecision/pull/29) bounded cache and artifact archive  
**Superseded probe:** PR #23 closed unmerged; preserved in Git history and superseded by PR #24.  
**Scientific baseline:** `rebuild/e0-20-bcqe-first-training-pipeline` @ `1a416e06da900b30700b567a4c165d25842b8b04`  
**Platform/runtime input:** PR #22 branch head `e8842d5ab80eb6c8a5943a033bdbec2110839ed4`, incorporated through PR #24's two-parent merge.  
**Verified PR #26 head:** `69745cbda59192764615b17c2e5b7a3c7296dfb6`; exact-head assurance and CPU synthetic smoke passed. 
**Default branch:** `main` @ `6f6d5ea23a8f8b743bd290093bdd06d3be37287f` (still the original one-file import; not the integrated platform).

This document is the preservation and integration authority for the existing OncoPrecision work. It exists to prevent duplicate implementation, loss of prior research, false integration claims and restart-from-zero work.

---

## 1. Non-negotiable integration policy

1. **Preserve before refactor.** No source module, protocol, contract, dataset audit, test, ADR, notebook or workflow is discarded merely because it lives in an older branch. If a newer implementation replaces it, document the successor, migrate the callers and retain regression coverage before removing the old implementation.
2. **One canonical owner per capability.** Keep one authoritative AIME/DICOM admission path, one dataset/task eligibility catalog, one Experiment Registry/run lifecycle, one platform integration runtime and one storage abstraction. Other historical systems become adapters or migration inputs, not competing authorities.
3. **Do not confuse a contract graph with an executable graph.** An edge is runtime-verified only when its producer and consumer adapters execute through the canonical runtime with conformance tests and evidence. A JSON registry entry alone is not integration.
4. **Keep scientific tasks separate.** Density-reader agreement, tissue segmentation, FCM composition, lesion detection, lesion segmentation, pathology-linked malignancy, image measurements and phantom QA are not interchangeable tasks and must not share labels or reference standards by convenience.
5. **Keep Detection independent of ROI.** Full-field lesion search is a sibling pathway after common source admission/image representation. An ROI mask may provide context; it may not silently exclude breast regions from detection.
6. **Do not invent ground truth.** Missing annotation remains UNKNOWN. BI-RADS/density labels are not pixel masks or pathology. Boxes are not contours. A DICOM study ID is not a verified longitudinal patient ID. Malignancy stays BLOCKED until exact lesion→patient→specimen→histopathology linkage is audited.
7. **Preserve the sealed-test boundary.** Patient grouping, split manifests, protocol freezes, validation-only selection and one-time test release must stay bound to immutable hashes.
8. **Code and non-identifying contracts belong in Git.** DICOM, PHI, direct identifiers, HMAC crosswalks, credentials, DUA documents, private keys, model weights and checkpoints do not.
9. **No merge to main until the integrated branch passes exact-head CI and review.** A green workflow on a parent commit or an individual source branch is not a green result for the consolidation head.

## 2. Repository reality at the start of consolidation

- `main` is a single initial commit with only `oncoprecision_arp_aime_colab_v0_2.py`. The reconstructed Research OS/platform does not yet exist on `main`.
- The most complete multi-pathway scientific line is E0.20. It contains the common package, dataset/task catalog, experiment bundle/registry, BCQE/detection/segmentation training primitives and full pathway specifications.
- The newer #20–#22 line adds platform registry/runtime/storage, dataset connectivity, selective image streaming, autonomous AIME→BCQE processing and the Registry-backed Mammo-MX cohort runner.
- Those two heads have diverged. GitHub reports PR #23 as not mergeable. The comparison reports 133 commits unique to the PR #22 line and 92 commits on the E0.20 side from the common merge base; 74 changed paths were returned. This is a real integration task, not a reason to rebuild.
- Comparing the E0.20 and #22 trees shows 11 paths that exist only in E0.20 and 56 paths that exist only in #22, plus modified files on both sides. The E0.20-only work must be reconciled, not silently lost.
- The #22 branch tree is newer by date but is not automatically more complete in every pathway. Prefer its newer platform/runtime changes only after checking each shared path and preserving E0.20-only scientific work.

### 2.1 Known E0.20-only paths to preserve/reconcile

| E0.20 path absent from #22 tree | Required treatment |
|---|---|
| `docs/data/cbis-ddsm-metadata-audit.md` | Preserve audit evidence/history; cross-link to the newer source-adapter audit contract. |
| `docs/data/inbreast-xml-metadata-audit.md` | Preserve XML/DICOM mapping audit; cross-link to the newer source-adapter audit contract. |
| `docs/decisions/ADR-0037-mask-unet-training-and-sealed-test.md` | Reconcile with the later mask/U-Net ADR; retain decision history, do not drop constraints. |
| `docs/decisions/ADR-0038-reader-agreement-for-adjudicated-mask-segmentation.md` | Preserve reader-adjudication and agreement methodology. |
| `docs/research/EXPERIMENT_REGISTRY_PATHWAY_INTEGRATION.md` | Preserve the integration contract; reconcile with the Training Result Adapter documentation. |
| `scripts/cbis_ddsm.py` | Preserve until callers are migrated and the newer source-adapter CLI is regression-equivalent. |
| `scripts/inbreast.py` | Preserve until callers are migrated and the newer source-adapter CLI is regression-equivalent. |
| `src/oncoprecision/datasets/cbis_ddsm.py` | Reconcile with `datasets/source_adapters/cbis_ddsm.py`; avoid two competing public APIs. |
| `src/oncoprecision/datasets/inbreast.py` | Reconcile with `datasets/source_adapters/inbreast.py`; avoid two competing public APIs. |
| `tests/test_cbis_ddsm.py` | Keep as regression/compatibility coverage or merge its assertions into the new adapter tests. |
| `tests/test_inbreast.py` | Keep as regression/compatibility coverage or merge its assertions into the new adapter tests. |

The 11 paths above are already preserved in the E0.20 Git history. Their successor/migration state must be explicit in the integrated tree.

## 3. Canonical target architecture

The platform registry on the #22 line declares **17 modules and 33 typed dataflow connections**. Its module states currently add up to 12 PARTIAL, 1 PROTOTYPE, 2 NOT_IMPLEMENTED, 1 BLOCKED and 1 SPECIFIED_ONLY. The registry currently marks **3/33 edges RUNTIME_CONFORMANCE_VERIFIED** and **30/33 CONTRACT_MAPPED_RUNTIME_WIRING_PENDING**. These are the honest starting statuses, not a declaration that the whole platform already runs.

### 3.1 Module inventory and current software state

| Block | Canonical module | Current declared state | Primary existing implementation / authority | Integration requirement |
|---|---|---|---|---|
| 01 | Data Intelligence & Dataset Foundation | PARTIAL | `datasets/catalog.py`, governance contracts/registry, intake engine, spatial/split manifests | Unify source profiles, source adapters, rights, version, annotations, patient linkage and task eligibility under one catalog. |
| 02 | Image Intelligence & Validation | PARTIAL | `dicom/reader.py`, representations, pipeline, E0.27 image adapter | One AIME decoder/representation authority; retain source pixel immutability, geometry and transform lineage. |
| 02 | Scanner, Physics & Equipment QA | PARTIAL | `scanner/characterization.py`, `phantom/*`, `qa/equipment.py` | Wire physical/scanner evidence separately from patient-image diagnostic tasks; physical validation remains external. |
| 02 | Image QC | PARTIAL | `qc/engine.py`, `qc/orchestrator.py` | Connect technical image QC as a versioned gate with PASS/REVIEW/ABSTAIN semantics. |
| 04 | ROI & Anatomical Intelligence | PROTOTYPE | `anatomy/roi_candidate.py`, `anatomy/fcm.py`, canonical mask manifests and U-Net runner | Integrate anatomical mask targets and dual-reader/adjudication workflow; keep whole-breast, pectoral and tissue targets separate. |
| 04 | BCQE — Breast Composition Quantification Engine | PARTIAL | `training/bcqe_fcm.py`, `training/density.py`, earlier `bcqe/*` engines | Integrate independent B0/B1 exploratory FCM, D1–D4 reader-density agreement and supervised tissue segmentation without mixing endpoints. |
| 04 | NVCE — Feature & Calibration Experiments | NOT_IMPLEMENTED in canonical registry | Prior TC04 branch contains `bcqe/nvce.py` and feature catalog | Preserve and migrate behind a canonical adapter; add stability/repeatability/domain/calibration tests. |
| 04 | MLLE — 2D Component Measurement | NOT_IMPLEMENTED in canonical registry | Prior TC04 branch contains `bcqe/mlle.py` and typed measurement methods | Preserve and migrate behind a canonical adapter; require valid spacing/geometry and explicit units/uncertainty. |
| 03 | Detection Intelligence | PARTIAL | `training/detection.py`, spatial data/manifests, benchmark and cohort-admission branches | Integrate source-specific annotation admission, patient linkage, coordinate/negative evidence, paired model benchmark and sealed-test release. |
| 03 | Pathology-linked Malignancy Intelligence | BLOCKED | Pathway/protocol and linkage contracts | Keep blocked until the exact lesion/patient/specimen/final-histopathology chain is verified. |
| Cross-cutting | Uncertainty & Integrity | PARTIAL | `uncertainty/*`, FCM entropy and provenance controls | Separate fuzzy ambiguity, aleatoric/epistemic uncertainty, calibration, OOD and metrology uncertainty; connect abstention. |
| Cross-cutting | QC Orchestrator | PARTIAL | `qc/*` and platform contract map | Aggregate versioned event/rule reports without conflating image QC, model QC and equipment QA. |
| Cross-cutting | Evaluation, Benchmark & Evidence | PARTIAL | `evaluation/*`, training metrics, detection benchmark, replication analysis | Use task-specific reference standard, patient/unit of analysis, confidence intervals, subgroups and external cohorts. |
| 05 | Experiment Intelligence & Platform Integration | PARTIAL | `experiments/registry.py`, bundle/execution/provenance/snapshot/replication, integration runtime | Maintain one canonical experiment/run lifecycle and allowlisted adapters; do not create parallel registries. |
| 05 | Research Interface & Reporting | PARTIAL | Research dossier/result/QC/evaluation contracts | Integrate result bundles, overlays, metrics, QC, uncertainty, version and limitations; not yet a complete user interface. |
| 05 | Hybrid Deployment & Product Infrastructure | SPECIFIED_ONLY | Architecture/port contracts | Local institutional inference, model signing/versioning, identity, policy and audit deployment remain future implementation. |
| Platform | Storage & Persistence Ports | PARTIAL | `storage/ports.py`, `storage/local.py`, streaming cache | Use one typed storage boundary with separate source, cache, metadata, feature and durable artifact policies. |

### 3.2 The canonical shared execution spine

Implement and verify in this order:

1. **Dataset identity/admission:** source profile/version → rights and DUA evidence → privacy review → source inventory and checksums → task compatibility → patient/linkage/annotation evidence → frozen split.
2. **AIME image authority:** admitted asset → exact source SHA-256 → supported DICOM SOP/transfer syntax → decoded immutable source pixels → versioned derived representation → geometry/metadata/provenance.
3. **Image validation:** scanner/acquisition metadata and image QC report/decision. Technical PASS is not diagnostic quality or absence of cancer.
4. **Experiment context:** frozen protocol, bundle, input snapshot, code/runtime/config/seed hashes and active Registry run context.
5. **Scientific task adapter:** a task-specific runner consumes only its declared typed inputs and writes result/artifact manifests under the active Registry run root.
6. **Result verification:** Training Result Adapter / Experiment Registry verify endpoint bindings, evidence, paths, artifact bytes and terminal state.
7. **Presentation/evaluation:** expose only verified result bundles with the correct task semantics, QC, uncertainty, evaluation and limitations.

The common spine must be implemented once and reused. Do not create a second AIME reader, source registry, experiment registry or storage service to make a branch appear integrated.

## 4. Scientific pathways to preserve and integrate

### Pathway A — Tissue, anatomy and quantitative composition

**Flow:** common admitted image → AIME representation and QC → ROI/anatomical masks → BCQE task adapter(s) → NVCE features/calibration → MLLE measurements → uncertainty/QC → task-specific evaluation → Research Dossier.

Keep these tasks distinct:

- Whole-breast anatomy mask and MLO pectoral mask are separate segmentation targets.
- B0 intensity-only FCM and B1 multi-feature FCM are exploratory unsupervised clustering, not tissue truth.
- Mammo-MX D1–D4 reader-density agreement is an ordinal label task, not a pixel-level tissue segmentation endpoint.
- Supervised tissue-component segmentation requires an approved ontology and dual-reader/adjudicated pixel masks. Mammo-MX D1–D4 labels cannot be repurposed as pixel masks.
- NVCE must report feature definition, units, extraction version, perturbation/repeatability stability and scanner/domain dependency.
- MLLE must bind mask/box semantics, image/measurement plane, validated PixelSpacing, units and uncertainty. Box area cannot be reported as contour area.

**Existing source lines:** E0.20 BCQE/density/segmentation modules; PR #16 TC04 engines and service package; PR #22 streamed per-image BCQE and registry-backed Mammo-MX cohort FCM; PR #10 tissue characterization contracts; PR #14 image-intelligence/ROI primitives.

**Integration gap:** PR #16 is a separate package/service structure (`bcqe/`, `oncoprecision_platform/`) and must be bridged into the canonical `src/oncoprecision` package. Preserve its FCM, NVCE, MLLE, tissue-segmentation, result schemas and tests; migrate by adapters and shared contract conformance, not by reimplementing algorithms.

### Pathway B — Full-field lesion Detection, localization and segmentation

**Flow:** common admitted image → source-native annotations → patient-level identity/linkage evidence → canonical spatial manifest → coordinate and negative-policy review → frozen protocol/split → candidate detector benchmark → validation-only checkpoint/threshold/calibration selection → one-time sealed-test receipt → FROC/sensitivity/calibration/subgroup evaluation.

Keep independent task types:

- Bounding boxes, points and pixel masks are distinct annotations and reference standards.
- Full-field detection is not limited by ROI.
- Unknown/missing annotations do not become negative labels.
- VinDr-Mammo published study/exam IDs do not prove longitudinal patient identity; patient-level detector training stays blocked until custodian/authorized linkage is verified.
- CBIS-DDSM requires participant-to-DICOM crosswalk and film/native-FFDM domain handling.
- INbreast requires written reuse rights, pinned release and XML-to-DICOM coordinate/patient mapping audit.
- A lesion contour model requires reviewed contour masks; reader boxes do not unlock contour training.
- Benchmark candidates, thresholds and calibration are selected on validation only; test access is once-only after checkpoint freeze.

**Existing source lines:** E0.20 detection and spatial training; PR #11 VinDr cohort admission; PR #17 three-family paired detection benchmark; PR #19 E0.23 cohort admission; PR #18 CBIS-DDSM/INbreast audit adapters; PR #22 CPU synthetic detection smoke and platform integration.

**Integration gap:** PRs #11, #17 and #19 are not represented as one verified, end-to-end detector pathway in the #22 tree. Their divergent branches and current validation statuses must be reconciled before describing detection training as executable. The canonical module remains PARTIAL.

### Pathway C — Scanner, Physics, Phantom and Equipment QA

**Flow:** approved physical acquisition/phantom protocol → scanner/acquisition provenance → uniformity/response/noise/MTF/NPS/DQE estimators → uncertainty budget and repeat blocks → independent reference calculation/physicist review → equipment-QA evidence record.

Preserve the existing engineering methods and separate:
- phantom/equipment QA from per-image technical QC;
- repeatability, temporal intermediate precision and inter-device/lab reproducibility;
- NNPS research DQE from IEC W_in/W_out implementation;
- computed DQE curves from complete IEC conformity or physical accuracy;
- Type A from Type B uncertainty and complete GUM/JCGM 101 coverage.

**Existing source line:** E0.20 `phantom/*`, scanner characterization, IEC DQE uncertainty/planner and equipment QA.

**Integration gap:** physical measurements, traceable calibration, independent calculations, qualified physicist review and complete standards/coverage validation remain external evidence. Software CI must never claim these as completed.

### Pathway D — Pathology-linked Malignancy Intelligence

**Flow:** reviewed lesion candidate/identity → exact lesion-patient linkage → specimen linkage → final histopathology reference → prespecified malignancy protocol → independent patient-level split → lesion-level model/evaluation.

**Current state: BLOCKED.** Keep blocked. BI-RADS, reader assessment, unbiopsied cases and missing pathology are not malignant/benign labels. No branch may bypass the linkage evidence gate.

### Cross-cutting Pathway E — Uncertainty, QC, Evaluation and Research Interface

- Image QC evaluates source/representation technical integrity.
- Model QC evaluates calibration, OOD, confidence, risk/coverage and abstention.
- Equipment QA evaluates physical/phantom measurements against approved criteria.
- FCM membership/entropy is cluster ambiguity, not a calibrated cancer probability.
- Evaluation uses each task's proper analysis unit and reference standard; image, lesion, patient, mask pixel and acquisition block must not be exchanged as independent N.
- Research output must expose uncertainty, missingness, provenance and limitations alongside metrics.

**Existing source:** E0.20 evaluation/QC/uncertainty, master validation matrix, pathway contracts and result adapters.

**Integration gap:** module interfaces must be wired and conformance-tested. Registry declarations alone do not prove runtime execution.

### Control Plane — Experiment Intelligence

One existing experiment lifecycle must own:
- evidence registry, pathway/protocol freeze, dataset/split/config/endpoint contract;
- immutable experiment bundle and input snapshot;
- execution provenance/attestation and allowlisted pathway adapter;
- run/campaign/attempt lifecycle, bounded retries and recovery;
- task result adapter, artifact inventory, integrity/hash verification;
- scientific replication analysis.

**Existing source:** PR #4 and stacked PRs #5–#9; E0.20 bundles/training adapters; #20–#22 platform integration. PR #13 has an earlier standalone Experiment Intelligence contract/runtime implementation, and PR #16 has a separate local Module 05 registry/outbox. Those are historical assets to preserve and map to the canonical E0.20 Experiment Registry, not reasons to create multiple experiment systems.

**Integration gap:** E0.19's CI was blocked before runner allocation, so do not claim its statistical replication path has exact-head test evidence. Every scientific adapter must be added to the canonical allowlist and run lifecycle.

## 5. Dataset/source integration matrix

| Source | Existing repository work | Current admissibility boundary |
|---|---|---|
| Mammo-MX | Zenodo acquisition/audit, dataset catalog, patient split, BCQE FCM/density path, registry-backed cohort runner | Local rights/privacy/AIME evidence and reproducible patient grouping required; real pilot not yet performed in CI. |
| VinDr-Mammo | PhysioNet access adapter, annotation index, source audit, spatial/cohort templates, streaming retrieval/cache | Restricted DUA; patient-level training blocked without verified longitudinal patient linkage and signed/source-reviewed evidence. |
| CBIS-DDSM | Original audit modules plus newer `datasets/source_adapters/cbis_ddsm.py` | Audit-only until participant crosswalk, rights, annotation and domain mapping verified. |
| INbreast | XML/DICOM audit adapters in original and newer source-adapter branches | Audit-only until written reuse rights, pinned release, coordinate and patient mapping are verified. |
| EMBED | Connectivity profile/access probe | Access-pending; its license/use restrictions must be evaluated for any intended commercial model release. Do not treat connectivity as training authorization. |
| Institution/local cohort | Canonical intake, AIME, expert mask and patient split contracts | Institutional authorization, privacy review, identity handling and reference-standard approval required. |
| Phantom/repeat blocks | Existing physical QA/metrology engines | Separate physical measurement workflow; never use as patient-image model-training data. |

Connector states, task eligibility, legal rights, patient linkage and actual file retrieval remain separate decisions. A successful metadata probe does not equal dataset admission or model-training authorization.

## 6. Storage, streaming and artifact lifecycle

The adopted target from ADR-0039 is **dataset-size-independent raw-image storage**:

- Store stable source/version/asset references, checksums and permitted non-identifying metadata; do not store DICOM PixelData in the pointer catalog.
- Retrieve an exact authorized DICOM asset only when a pathway requests it.
- Use a configurable hard byte ceiling, SHA-256 content-addressed cache, deduplication, LRU, active leases, crash reconciliation and safe re-fetch.
- Persist the durable result/receipt before a cache copy becomes eligible for eviction.
- Protect manifests, result reports, metrics, selected checkpoints/weights and Experiment Registry evidence from raw-cache cleanup.
- Keep independent quotas and usage reports for raw cache, pointer catalog, metadata/annotations, reusable feature cache, durable run artifacts, checkpoints/weights, logs and software.
- Benchmark cache churn across multiple epochs; when the working set exceeds cache size, LRU can trigger repeated downloads. Measure hit/miss ratio, transferred bytes, re-fetch count, evictions and epoch time.
- A generalized tiered archive and artifact restore/rehydration service plus complete checkpoint retention policy remain unimplemented. A registry reference alone does not move or restore an artifact.

**Existing source:** PR #21 streaming asset catalog/cache, PR #22 autonomous worker and Mammo-MX cohort mini-batch cache loader, ADR-0039.

The example of 50.7 GB source data vs 2 GB cache is illustrative only; it corresponds to 96.1% less local raw-image storage than a full raw DICOM mirror, not 96.1% less total platform storage. No real dataset savings trial has been measured.

## 7. Branch and PR preservation register

All source branches remain available. Do not delete/force-push or close them as a shortcut to consolidation.

| PR | Branch/workstream | Role in final architecture | Current repository disposition |
|---|---|---|---|
| #1 | `sprint/S0` | Original notebook sealing, static extraction, Mammo-MX acquisition boundary | Open Draft; preserve G0/S0 provenance. |
| #2 | `sprint/G0-automation` | External backup, quarantine, Windows Sandbox and resumable G0 acceptance | Open; local physical/backup acceptance still required. |
| #3 | `sprint/S1` | Approved bimodal thesis and hybrid deployment strategy | Open Draft; preserve strategy as architecture authority. |
| #4 | `rebuild/research-platform-20261211` | Clean Research OS/platform reconstruction, AIME, metrology, QC, initial registry | Open Draft, unmerged from main. |
| #5 | `rebuild/e0-16-immutable-run-input-snapshot` | Immutable run input snapshots | Open Draft, stacked. |
| #6 | `rebuild/e0-17-execution-provenance-assurance` | Ed25519 executor provenance and attestation | Open Draft, stacked. |
| #7 | `rebuild/e0-18-multirun-replication-recovery` | Replication campaign/recovery | Open Draft, stacked. |
| #8 | `rebuild/e0-19-scientific-replication-aggregation` | Preregistered statistical replication aggregation | Open Draft; workflow blocked before runner allocation in the recorded run. |
| #9 | `rebuild/e0-20-bcqe-first-training-pipeline` | Multi-pathway training foundation, BCQE, detection, segmentation, datasets and adapters | Scientific baseline for consolidation; branch has the most complete multi-pathway package. |
| #10 | `contracts/04-tissue-quantitative-characterization` | BCQE/FCM/TissueSeg/NVCE/MLLE task contracts | Open Draft; preserve contracts and task distinctions. |
| #11 | `feat/detection-intelligence-e021-20261214` | VinDr spatial cohort admission | Open, not merge-ready; recorded full suite had 26 failures. |
| #12 | `feat/data-intelligence-foundation-20261214` | Unified source catalog/task eligibility | Merged into E0.20 branch, **not into main**. Its source work is present in the E0.20 line. |
| #13 | `feat/experiment-intelligence-contracts` | Earlier Experiment Intelligence contract/runtime | Open; preserve schemas and useful runtime, map to one canonical registry. |
| #14 | `feat/image-intelligence-validation` | Earlier Image Intelligence, DICOM/QC/ROI and PhysioNet access | Open Draft; preserve methods and tests, reconcile duplicated ownership with AIME. |
| #15 | `docs/foundation-contracts-v1-final` | Dataset/Image/Task/Experiment/Result interoperability contracts | Open Draft; CI had passing contract/security jobs but failing full-suite job on recorded head. |
| #16 | `feat/tc04-bcqe-fcm-b0-pipeline` | Executable TC04 FCM, NVCE, MLLE, TissueSeg, density and local platform | Open Draft; separate legacy package/service must be migrated through adapters, not discarded or duplicated. |
| #17 | `feat/detection-intelligence-e022-20261214` | Three-family paired detection benchmark and freeze/test controls | Open; divergent branch; no current check run in the audit snapshot. |
| #18 | `feat/cbis-inbreast-source-adapters-20261214` | CBIS-DDSM/INbreast source-native audit adapters | Open Draft; recorded CI passed, real data/rights admission not established. |
| #19 | `feat/detection-cohort-admission-e023-20261214` | Canonical detection cohort admission/privacy gates | Open; divergent from its base, no current check run in the audit snapshot. |
| #20 | `feat/platform-integration-e026-20261214` | 17-module registry, typed ports, storage ports and E0.27 runtime | Open Draft, upstream for #21. |
| #21 | `rebuild/database-connectivity-20261214` | Dataset connectivity, pointer catalog, selective retrieval and bounded cache | Open Draft, upstream for #22; 862 passed/9 skipped on recorded exact head. |
| #22 | `feat/mvp-end-to-end-image-execution-20261215` | Autonomous AIME→BCQE worker and registry-backed Mammo-MX cohort mini-batches | Open Draft; code-bearing head had 868 passed/9 skipped per PR body, but current consolidation needs exact-head revalidation. |
| #23 | `integration/full-platform-consolidation-20261215` | Initial full-platform mergeability probe | Closed unmerged; superseded by the conflict-reconciled E0.20 + runtime merge in PR #24. Preserve as historical evidence; do not retry this branch. |
| #24 | `integration/merged-platform-runtime-20261215` | E0.20 scientific foundation + E0.31 platform/runtime two-parent consolidation | Open Draft; core Linux/Windows/static/type/security/package/traceability and CPU smoke reported passing. |
| #25 | `integration/contracts-v1-20261215` | Dataset/Image/Task/Experiment/Result Foundation Contracts v1 | Open Draft; core contract/runtime tests reported passing. |
| #26 | `integration/aime-contract-bridge-20261215` | Optional AIME → Dataset/Image/Task contract bridge on the canonical DataCatalog/Experiment lifecycle | Open Draft; latest docs-only exact-head checks pending; last code-bearing bridge head had PR traceability, dependency audit and CPU smoke passing. |
| #27 | `integration/tc04-pathway-engines-20261215` | TC04 NVCE/MLLE features, measurements, contracts and regression tests | Open Draft; synchronized to current PR #26 with a two-parent merge; 15-path feature delta, exact-head CI queued. |

Other branch aliases/validation branches to classify and preserve during PR reconciliation:
- `contracts/04-tissue-quantitative-characterization` — PR #10.
- `docs/foundation-contracts-v1` and `docs/foundation-contracts-v1-final` — PR #15 lineage; inspect both refs before cleanup.
- `feat/batch-execution-engine` and `sprint/S0` — same historical code family; identify shared commit before retiring either ref.
- `feat/data-intelligence-foundation-20261214` — PR #12's merged source branch; do not treat its old branch head as the merged PR state.
- `feat/detection-intelligence-e021/e022/e023-20261214` — detection admission/benchmark evolution; compare each against the accepted E0.20 baseline.
- `feat/e0-16-immutable-run-input-snapshot` and `rebuild/e0-16-execution...` aliases — compare same-content branch refs, retain exact source commits.
- `rebuild/ci-e022/e023/e024/e025-validation-20261214` — CI/rebuild snapshots; do not substitute these automatically for the scientific E0.20 line.
- `rebuild/database-connectivity-20261214` — PR #21 source.
- `rebuild/e0-16/e0-17/e0-18/e0-19/e0-20-*` — stacked Research OS/experiment lineage; preserve all parent ancestry.
- `rebuild/research-platform-20261211` — PR #4 reconstruction baseline.
- `sprint/G0-automation`, `sprint/S0`, `sprint/S1` — original preservation and strategy lineage.
- `feat/mvp-052-dag-engine-orchestration` — stale/behind relative to E0.20; inspect unique commits before classifying as superseded.

The list above is the audit-time mapping of known branches. A branch may contain unique commits even if its name appears stale; branch deletion is prohibited until the commit-ancestry and tree comparison confirms the work is preserved elsewhere.

## 8. Ordered integration roadmap

### Gate 0 — Preserve and inventory (no algorithm rewrite)

- Record every branch head SHA, PR base/head SHA, merge state, CI evidence and unique tree paths.
- Keep an exportable Git bundle/backup of source history and the original notebook before any archive/cleanup.
- Map every file and contract to one canonical owner and mark duplicates/legacy adapters.
- Retain all failed/blocked evidence as such; do not rewrite status history to PASS.

**Exit:** complete source map and no unclassified unique branch commit/path.

### Gate 1 — Establish the unified core tree

- Use E0.20 as scientific baseline and reconcile E0.26–E0.31 platform changes.
- Restore or supersede the 11 E0.20-only paths listed above.
- Resolve the 63 common-path differences explicitly, including dataset catalog, task compatibility, source-audit registry, training orchestrator, BCQE FCM trainer, Experiment Registry/result adapter, segmentation integration and validation matrix.
- Integrate PR #18's source adapters without losing the earlier audit implementations.
- Preserve PR #22's ADR-0039 and streaming/cache/worker implementation.
- Make the integrated Python package import and CLI installation consistent.

**Exit:** clean package build, all baseline tests retained, migration tests pass, no duplicate registry/AIME/source catalog ownership.

### Gate 2 — Verify common vertical spine with synthetic fixtures

- Data Intelligence admission → AIME → representation/provenance → Image QC → scanner metadata.
- Feed the same verified image representation into separate tissue/composition and full-field detection adapters.
- Verify every required/optional port, evidence field, abstention and run-context hash in the canonical runtime.
- Keep the test fixtures synthetic and explicitly labeled.

**Exit:** runtime conformance tests for every edge in the vertical slice, durable result/artifact verification and no real-data claim.

### Gate 3 — Integrate tissue/quantitative engines

- Bring PR #16's FCM/NVCE/MLLE/TissueSeg methods under canonical `src/oncoprecision` adapters.
- Keep B0/B1 exploratory FCM, D1–D4 reader-density, TissueSeg pixel masks, NVCE and MLLE separate tasks.
- Reconcile canonical mask manifest, dual-reader agreement, adjudication and split/TEST gates from E0.20 and relevant ADRs.
- Add adapter-level tests and known-answer geometric/feature references.

**Exit:** each task has typed contract, frozen protocol, compatible dataset/reference, independent validation and Registry result adapter. Real training stays blocked until data/reference gates pass.

### Gate 4 — Integrate full-field detection

- Merge the source-admission work from #11 and #19, then benchmark/freeze logic from #17, over the current E0.20/#22 source catalog and runtime.
- Keep VinDr, CBIS and INbreast patient/coordinate/negative-policy audits source-specific.
- Keep box detection distinct from lesion contour segmentation and malignancy.
- Preserve exact validation-only selection and one-time sealed-test release semantics.

**Exit:** source-appropriate admitted cohort, patient-disjoint split, paired benchmark, frozen checkpoint/threshold receipt and external evaluation plan. Do not mark complete before real authorized data acceptance.

### Gate 5 — Integrate scanner/physics/metrology and uncertainty

- Connect scanner/acquisition profiles and separate phantom QA workflows.
- Retain existing uniformity, response/noise, precision, MTF, NPS and DQE engines.
- Add independent known-answer references, physical repeat blocks, traceable calibration, Type A/Type B/GUM coverage and qualified physicist review.

**Exit:** software conformance plus independent physical validation evidence; no standards/clinical claim from unit tests alone.

### Gate 6 — Complete control-plane integration

- Integrate E0.16 immutable input snapshot and E0.17 provenance/attestation.
- Reconcile E0.18 attempt recovery and E0.19 statistical aggregation with the canonical Registry.
- Add one allowlisted execution adapter per scientific task.
- Preserve result reports, artifact hashing, signed evidence and run-state invariants.

**Exit:** every enabled task can register/start/execute/record/verify with the same registry; every unsupported task abstains.

### Gate 7 — Complete storage and operations

- Verify selective retrieval, bounded raw cache, leases, crash recovery, disk guardian and authorized re-fetch.
- Add separate accounting/quotas for metadata, feature caches, durable run artifacts and checkpoints.
- Add artifact archive/restore and model-weight/checkpoint retention policy.
- Benchmark multiple epochs for hit/miss, network transfer, re-fetch and throughput at multiple cache budgets.
- Install and execute Windows worker only after one authorized local single-image acceptance.

**Exit:** one authorized source image runs through the real local pathway, durable result survives raw-cache eviction, exact image can be re-fetched and all artifacts remain verifiable.

### Gate 8 — Research UI, hybrid deployment and external validation

- Build research dossier/overlays/reporting from verified result bundles.
- Implement local deployment, signed model packages, role/identity/audit and controlled central management only after architecture/security review.
- Run authorized institutional validation with task-specific reference standards and approvals.

**Exit:** separate engineering, research, physical, regulatory and clinical readiness decisions; never infer one from another.

## 9. Runtime-edge integration acceptance

Current module-registry states on the #22 line:

- **RUNTIME_CONFORMANCE_VERIFIED (3):**
  - Data Intelligence → Image Intelligence: `ADMITTED_IMAGE_ASSET`.
  - Image Intelligence → Image QC: `IMAGE_REPRESENTATION`.
  - Image Intelligence → Image QC: `IMAGE_METADATA`.
- **CONTRACT_MAPPED_RUNTIME_WIRING_PENDING (30):** every remaining declared edge.

The next integration work must not simply change these strings. For each pending edge, add:
- producer adapter and consumer adapter in the canonical runtime;
- typed contract validation and exact contract version;
- source/result/protocol/run-context evidence;
- required vs optional output behavior;
- negative test for missing/wrong producer, stale hash, wrong geometry/units, missing rights/identity evidence and unsafe path;
- positive conformance test with deterministic fixtures;
- state update only after the relevant test passes in exact-head CI.

A 33-edge fully verified graph is not required before all development can proceed; pathways can be implemented and accepted in independent vertical slices. The registry must remain honest about which edges are wired.

## 10. CI and review policy

Run on the exact consolidation head:
- Linux and Windows supported Python test matrix.
- Ruff, incremental Mypy, Bandit, compileall and dependency vulnerability audit.
- Full pytest + branch coverage.
- Source/wheel build and clean wheel installation/CLI smoke.
- CPU Torch/TorchVision detector/U-Net synthetic forward/loss/training smoke.
- PR change-traceability contract.
- Runtime conformance tests for every edge marked verified.
- Data/PHI/weight/secret artifact policy scan.

If a workflow is blocked before runner allocation, mark it BLOCKED, not passed or failed. If a test suite fails, report the failing tests and distinguish regressions from known baseline failures; do not hide failures by broad skips.

## 11. Current explicit stop conditions

- PR #23 is closed unmerged and superseded by PR #24; do not retry the old divergent merge probe.
- PR #22's previous code-bearing commit had passing synthetic CI according to its PR record, but the latest consolidation head requires a fresh exact-head check.
- E0.20-only source/audit/mask/registry-integration paths are present in the PR #24/#26 tree. Remaining work is API ownership/migration where original and newer CBIS-DDSM/INbreast adapters coexist; preserve both until parity tests pass.
- PR #11 recorded 26 failures in the full suite on its head; its new cohort-admission focused tests passed, but the branch is not merge-ready.
- PR #15 recorded successful contract/security/smoke auxiliary jobs while the full-suite job failed on its recorded head; it must be re-run/reconciled.
- PR #19 has no verified exact-head CI result in the audit snapshot.
- PR #16's independent TC04 runtime has tests, but the full package/services have not been integrated into the canonical platform runtime.
- PR #13's earlier contract/runtime must be reconciled with, not added alongside, the canonical Experiment Registry.
- Real source retrieval, real patient image processing, full-cohort training, physical phantom validation, external generalization, clinical accuracy and local Windows scheduled-worker execution are not established by synthetic CI.

## 12. Definition of done

OncoPrecision is considered architecturally integrated only when:

1. All existing unique branch work is either present in the integration tree or mapped to a tested successor with preserved history.
2. One canonical owner exists for AIME, dataset/task admission, Experiment Registry, storage and platform runtime.
3. All declared pathways have typed I/O, protocol, dataset/label eligibility, task-specific runner, result adapter and test coverage.
4. Every module/edge state reflects the actual source and exact-head tests.
5. The tissue/composition, full-field detection, physics/metrology and pathology-linked branches are distinct but share the common governed image/provenance spine.
6. No protected TEST data, privacy or scientific independence gate is bypassed.
7. One authorized real-image vertical run completes and its result survives cache eviction/re-fetch with independently verified hashes.
8. The entire integrated package passes exact-head CI before any production/main merge.

**North star:** continue from the work already present. Integrate, adapt, validate and extend; do not rebuild OncoPrecision from zero.


## 13. Integration progress ledger — 2026-12-15

This ledger records completed software consolidation increments on top of the original roadmap. It does not close external-data, physical, scientific or clinical validation gates.

| Increment | Integration branch / PR | Verified result | Remaining boundary |
|---|---|---|---|
| E0.32 storage policy | PR #22 source branch, ADR-0039 | Storage classes, bounded raw cache and artifact rehydration requirements recorded | General archive/restore, feature quotas, checkpoint retention and real-dataset savings measurement remain open. |
| E0.33 snapshot cleanup | PR #24 source tree | Linux/Windows cleanup fix; exact PR #24 CI passed | No change to source snapshot threat model or cryptographic anchoring. |
| E0.34 Foundation v1 contracts | PR #25 source branch | Dataset/Image/Task/Experiment/Result schemas, packaged resources, validator and CLI merged structurally into the integration line | Exact PR #25 CI/merge remains separate; optional intake producer bridge was deferred to E0.35. |
| E0.35 AIME contract bridge | `integration/aime-contract-bridge-20261215`, PR #26 pending | Optional AIME Dataset→Image→Task generation, SHA-256 contract bundle, run-integrity inventory and synthetic CLI regression added | Exact-head CI pending; structural PASS does not grant rights or make pathways train-ready. |

### Exact validation evidence for the consolidated E0.20 + E0.31 core (PR #24)

- Linux/Python 3.12: **896 passed, 9 skipped**, branch coverage 72%.
- Windows/Python 3.14: **895 passed, 10 skipped**.
- Ruff, incremental Mypy, Bandit, compileall, source/wheel build, clean wheel install/CLI smoke, dependency audit and PR traceability: PASS.
- CPU Torch/TorchVision detection and U-Net synthetic smoke: PASS.
- The general suite omits optional Torch-dependent tests; a separate CPU workflow installs pinned CPU Torch/TorchVision and runs detector/U-Net synthetic smoke.

### Current integration acceptance boundary

The AIME contract bundle is a documented/output handoff, not proof that all 33 platform-registry connections are executable. The platform registry remains at its last measured status until each additional producer/consumer edge runs through the canonical runtime and passes conformance tests. Pathway-specific model and physical workflows must remain separate and retain their own source, annotation, patient grouping, protocol, endpoint and evidence gates.

No source branch is deleted, no PR is blindly merged, and `main` is not modified by these increments.


## 14. Canonical integration policy — ADR-0040 and current PR chain

ADR-0040 (`docs/decisions/ADR-0040-canonical-integration-line-for-all-pathways.md`) is the governing rule: preserve the E0.20 scientific foundation, consolidate the E0.31 platform/runtime, add Foundation Contracts v1, then connect AIME through the opt-in Dataset/Image/Task contract bridge. Do not create a separate platform or rebuild modules already present.

### Current repository inventory

The initial audit found 32 branches and 22 PRs. The integration process then added four `integration/*` branches and PRs #23–#26. The current inventory is **36 branches and 26 PRs**. PR #23 is closed unmerged and superseded by #24; it remains historical evidence and no source branch was deleted.

New integration branches:
- `integration/full-platform-consolidation-20261215` — E0.20 baseline plus the consolidation plan.
- `integration/merged-platform-runtime-20261215` — E0.20 + PR #22 platform/runtime merge checkpoint.
- `integration/contracts-v1-20261215` — Foundation Contracts v1 layer.
- `integration/aime-contract-bridge-20261215` — current candidate with the opt-in AIME contract bridge.

### Verified E0.20 preservation

The current PR #26 tree contains the E0.20-only CBIS-DDSM and INbreast source audits, ADR-0038 reader agreement, Experiment Registry pathway-integration contract, original dataset modules/scripts/tests, and the newer source-adapter modules/tests. The presence of both generations means the migration/API ownership decision remains to be completed; it does **not** justify deleting historical implementations or duplicating future public APIs.

### Current PR chain and evidence

| PR | Increment | Exact observed status |
|---|---|---|
| #23 | Initial full-platform consolidation mergeability probe | Closed unmerged; superseded by #24. |
| #24 | E0.20 scientific foundation + E0.31 runtime/worker | Open Draft. Linux 3.12: 896 passed/9 skipped; Windows 3.14: 895 passed/10 skipped; core static/type/security/package/audit/traceability and CPU model smoke passed.. |
| #25 | Dataset/Image/Task/Experiment/Result v1 contracts | Open Draft. Core static/tests, Windows, dependency audit, traceability and CPU synthetic smoke passed on recorded head.. |
| #26 | Opt-in AIME `intake --emit-contracts` bridge | Open Draft. Exact current HEAD `69745cbda59192764615b17c2e5b7a3c7296dfb6`; continuous assurance run 49712348214 and CPU synthetic smoke run 49712348228 passed. |

A structural contract bundle PASS means schema/reference consistency only. It does not grant source rights, verify patient identity, establish cohort readiness or execute a scientific model.

### Current integration gate

Continue from PR #26. Do not merge to `main` until exact-head CI completes, the intended source/task owners are unambiguous, and each pathway has its own executable runtime adapter and conformance tests. That was the PR #26 checkpoint state; PR #28 supersedes it with 30 non-malignancy edges runtime-conformance verified and three Malignancy edges blocked by policy.


### Deployment scope

The active platform is local-first. No hosted Worker, provider-specific deployment trigger or cloud runtime is required for the research workflows; future remote infrastructure must be justified by an explicit data, scale, security or operational requirement.


**Exact current PR #26 HEAD:** `69745cbda59192764615b17c2e5b7a3c7296dfb6`; exact-head continuous assurance and CPU synthetic smoke passed (runs `49712348214` and `49712348228).


## 15. TC04 quantitative pathway increment — PR #27 (2026-12-15)

The repository now has **37 branch refs and 27 PRs**. The additional branch is `integration/tc04-pathway-engines-20261215`; its changes are tracked by [PR #27](https://github.com/angelitous/Oncoprecision/pull/27), Draft, targeting the current AIME contract integration line `integration/aime-contract-bridge-20261215` (PR #26).

### What PR #27 preserves/adds

- It has a two-parent merge commit `6666d909f3b4c979308fe8f238a8dfacb0c5daa2`, whose parents are the TC04 integration candidate `4fa31221b71b32219792292594e2e66fa2ab14db` and the original `feat/tc04-bcqe-fcm-b0-pipeline` head `4c625c1c6693a41ae39e3e0532cf951125b504ce`. This explicitly preserves the earlier TC04 history.
- The feature delta versus PR #26's merge base is 15 paths: NVCE feature catalogue/extraction/stability, MLLE planar geometry/measurement, their regression tests, task/feature/result schemas and TC04 module-handoff documentation.
- Canonical package additions: `src/oncoprecision/features/nvce.py`, `src/oncoprecision/measurements/mlle.py`, `tests/test_nvce.py`, and `tests/test_mlle.py`.
- NVCE features are descriptors, not tissue/pathology truth or calibrated uncertainty. MLLE is explicitly 2D; physical units require validated spacing/geometry and no 3D volume is inferred.

### Integration boundary

The TC04 work initially diverged from PR #26 and was 11 commits behind. It has now been synchronized with the current PR #26 tree by merge commit `fbd9c2b5320a1100ca342bbcd74715f1c1557763`, whose first parent is the then-current AIME bridge head `fa52294073dd5fa17cea73dae2d996ed7dabe48b` and whose second parent is the preserved TC04 branch head `6666d909f3b4c979308fe8f238a8dfacb0c5daa2`. A direct comparison from the current PR #26 branch to the synchronized PR #27 branch now reports zero commits behind and the 15 TC04-specific added paths above. The 318-count was historical branch ancestry, not 318 unique new feature changes.

PR #27 current head `4f761f7dac52b3de8c1417dfb8459adc3874ec22` is synchronized to current PR #26 HEAD; CPU smoke and continuous code assurance passed (runs `49713249987` and `49713249996`). NVCE/MLLE are used by PR #28's canonical runtime adapters, with synthetic conformance only.

### Updated canonical integration chain

- PR #24: E0.20 scientific foundation + E0.31 runtime merge.
- PR #25: Foundation Contracts v1.
- PR #26: AIME Dataset/Image/Task contract bridge.
- PR #27: TC04 NVCE/MLLE pathway engines, stacked on PR #26.

All four remain open Drafts. `main` remains untouched and still contains only the original one-file import.


## PR #28 — full runtime conformance and research-space infrastructure

PR #28 continues from the exact PR #27 HEAD without rewriting history or replacing any prior source branch. It registers 18 modules and retains all 33 typed dataflow connections.

Connection conformance:
- 30 connections: RUNTIME_CONFORMANCE_VERIFIED through producer and consumer adapters.
- 0 consumer-only connections. Data Intelligence creates annotation_set and patient_split from canonical SPATIAL_MANIFEST, after AIME/version/rights/asset-review gates and canonical patient-split validation.
- 3 connections touching Malignancy: BLOCKED_BY_POLICY. No Malignancy runtime adapter is registered; runtime skips the edges and Evaluation has no active malignancy input.

Runtime adapters reuse existing package modules and preserve scientific boundaries. The test suite uses synthetic DICOM, annotation/split fixtures and a test-only signed privacy review. Software handoff does not establish a real cohort run, model performance benchmark, equipment acceptance or clinical validation.

The new research_space_infrastructure module is SPECIFIED_ONLY, has no dataflow ports and does not alter the 33-edge graph. Its specification separates secure computing/data handling from the licensed physical phantom/equipment QA environment. Actual room dimensions, electrical/HVAC design, site authorization, shielding, procurement and commissioning remain site-specific and unclaimed.

PR #27 and earlier PRs remain preserved in the stack. Main is unchanged until exact-head CI, source/task gates and independent review pass.


## PR #29 storage provenance and accounting hardening

The follow-up adds shared archive validation so callers cannot bypass provenance rules through direct byte writes: REUSABLE_FEATURE requires source/pathway/transform/configuration identity, and SELECTED_CHECKPOINT requires validation selection evidence plus protocol/configuration/split digests. It also extends storage-report to optional local source-original, feature-cache, software/log and backup roots. An uninitialized archive is reported as NOT_INITIALIZED rather than created as a side effect. The 50.7 GB versus 2 GB comparison remains scoped to raw-image working copies; locally resident source originals must be counted separately.


## Live PR #27–#29 status and synchronization — 2026-12-16

- **PR #27:** current head `4f761f7dac52b3de8c1417dfb8459adc3874ec22`, first parent current PR #26 HEAD `69745cbda59192764615b17c2e5b7a3c7296dfb6`; CPU synthetic smoke and continuous assurance passed.
- **PR #28:** current head `62c0d54317a1d93baddfa29230952bfcc192de2b`, first parent current PR #27 HEAD and second parent prior PR #28 head `186a2cfc8ef2d3d4d108beb1dd390a039ed76ad1`. CPU push smoke passed; continuous assurance and PR-triggered checks remained in progress at the latest poll. It retains 30/33 runtime-conformance-verified non-malignancy edges and three Malignancy policy blocks.
- **PR #29:** prior head `935707ceaddc91d3a79688d6c8295ce53c06cb10` had successful exact-head assurance and CPU smoke (PR runs `49622988792` and `49622988845`). It adds bounded cache reuse, persistent cache counters, configured-path storage accounting and a provenance-checked local immutable artifact archive. It is being synchronized with PR #28's current head `62c0d54317a1d93baddfa29230952bfcc192de2b`; the new head must pass exact-head CI.

The storage example of 50.7 GB versus a 2 GB raw-image cache remains hypothetical and applies only to temporary raw-image copies. Current Mammo-MX cohort DICOMs are already present in an admitted local data_root; no remote-source storage saving has been measured. No PR is merged to `main`.


## PR #30 — Mammo-MX Zenodo version normalization

PR #30 is a focused acquisition-correctness increment stacked on the current PR #29 storage base. It normalizes only Zenodo's optional leading `v`/`V` prefix and surrounding whitespace before checking the pinned version; it does not relax DOI, expected release, license, file inventory, checksum, governance or download-scope controls. Tests mock publisher metadata and validate manifest serialization only.

The prior PR #30 head `78563ff201117a5048e3fab3c5b33231f980bd2d` passed exact-head assurance and CPU smoke (runs `49641184175` and `49641184167`). The current PR #30 branch is being synchronized to PR #29 HEAD `a2b0ee2e0aed53fd7e987ca2eba5727427ce6b03`; new exact-head workflows must pass before promotion. Main remains untouched.


## PR #31 — unified Windows local operational entrypoint

PR #31 is stacked on PR #30 and exposes the existing local-first runtime through scripts/windows/Start-OncoPrecision.ps1. It delegates to the existing .venv, training adapter catalog, Mammo-MX acquisition/admission scripts, streaming CLI, configured storage report and existing Task Scheduler installer. It does not add a parallel queue, cache, storage layer, registry, trainer or scheduler.

The branch preserves the metadata-only acquisition path and private PENDING / REQUIRES_REVIEW DatasetRecord draft. Its prior head 0ad5f6c624d4ab6b19752984dd3a01227d21388f passed exact-head assurance/smoke. The synchronized head based on PR #30 a81089d2e18bbbb372534daad72595d700733587 needs fresh exact-head CI. Windows local execution and all subsequent source/privacy/ethics gates remain unverified.