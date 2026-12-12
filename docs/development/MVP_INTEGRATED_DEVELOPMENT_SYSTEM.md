# MVP 0.1 — Integrated development system

**Purpose:** turn the MVP 0.1 specification into a dependency-aware implementation pathway and eliminate common AI-assisted/vibe-coding failure modes.

## 1. Authority and source of truth

Use one authority per concern:

- Product scope, intended use, release tiers and Definition of Done: MVP_0_1_BUILD_SPEC.md.
- Phase implementation tasks: MVP_PHASE_INSTRUCTIONS_P0_P5.md, P6_P10.md and P11_P15.md.
- Architecture and module identity: MASTER_PIPELINE_AND_PHASES.md.
- Current capability/evidence state: docs/STATE.md and validation/master_validation_matrix.json.
- Ordered implementation queue: MVP_EXECUTION_BACKLOG.md.
- Engineering and code-review process: DEVELOPMENT_PROTOCOL.md and CONTINUOUS_CODE_ASSURANCE.md.

Do not create a parallel pipeline or replace existing tested modules simply because a new AI-generated design looks cleaner. Changes in scope require an ADR and synchronized updates to this authority set.

## 2. Product boundary

MVP 0.1 is a retrospective research prototype for conventional 2D FFDM. It is not a medical device, does not provide diagnosis/triage/treatment and is not for clinical use. DBT, CT, production PACS/DICOMweb, cloud transfer of PHI, autonomous self-retraining and unsupported universal thresholds are outside scope.

The patient-image path and equipment/physics path remain distinct. They connect through scanner-profile and QA-evidence references only. Per-image QC must never be substituted for equipment QA.

## 3. Current engineering assessment

The repository has working engineering primitives for dataset intake/governance, DICOM/AIME, scanner characterization, phantom/equipment QA, uniformity, response/noise, repeatability, MTF, NPS, two separate DQE formulations, Type A/Type B/GUM uncertainty, ROI candidates, FCM, QC aggregation and evaluation metrics.

The platform is still incomplete:
- Intake requires source-specific dataset audits/adapters and verified rights/label semantics.
- AIME has an explicit baseline support matrix; it is not general DICOM support.
- ROI remains a heuristic prototype, and FCM remains an unsupervised primitive.
- NVCE and MLLE are not integrated engines.
- Detection has evaluation primitives but no trained full-field detector.
- Malignancy remains blocked without lesion/patient-linked histopathology.
- Model uncertainty/OOD, complete QC policy registry and a manifest-driven evaluation runner remain incomplete.
- No complete local viewer, case dossier UI or institutional deployment is present.
- Physical QA/DQE code is not physical validation; real acquisition blocks and traceable evidence are still required.

Do not rewrite the existing metrology or intake work. Integrate contracts and validate it against independent references.

## 4. Staged implementation pathway

| Tier | Purpose | Critical dependencies |
|---|---|---|
| MVP-0A | Data/acquisition dossier | P0 research pathway, P1 rights/linkage, P2 DICOM semantics, scanner profile and image QC. |
| MVP-0B | Anatomy/composition/quantification | Expert reference masks, synthetic known-answer suite, P5–P8 modules and no leakage. |
| MVP-0C | Full-field detection | Audited spatial annotations, patient-level split, tile provenance and locked FROC test. |
| MVP-0D | Integrated local research MVP | All prior tiers, uncertainty/QC/evaluation, local viewer/report and privacy-preserving runtime. |
| MVP-0E | Physical assurance software ready for external validation | Existing phantom/DQE modules, independent numerical reference benchmarks, repeatability/GUM protocol and traceable acquisition kit. |

MVP-0D may explicitly report malignancy NOT_AVAILABLE only if the histopathology gate fails. This is an honest conditional module, not a missing negative classification.

The dataset-recovery-connectors module is not required in MVP 0.1: local controlled-folder intake is the initial integration boundary. Production PACS/DICOMweb connectors remain deferred until a partner endpoint and security requirements exist.

## 5. Dependency graph and concurrency

- P0 and P1 establish the study protocol, dataset rights, patient linkage and annotation meaning.
- P2 establishes the image representation on which every image module depends.
- P3 scanner/phantom engineering can proceed in parallel where it does not depend on the selected patient dataset; its physical results remain separately gated.
- P4 image QC follows P2; technical hard stops must precede anatomy/model stages.
- P5 ROI and P6 BCQE require expert masks/references before validation claims.
- P7 NVCE and P8 MLLE can proceed as separate modules once image/mask/coordinate contracts are fixed.
- P9 detection requires spatial labels, patient splits and coordinate-safe full-field/tiled processing; ROI cannot suppress candidates.
- P10 malignancy is a separate conditional path and remains blocked until pathology linkage passes.
- P11 uncertainty and P12 QC contracts are introduced early and integrated into every available stage.
- P13 evaluation must consume frozen manifests rather than notebook state or hard-coded paths.
- P14 local interface follows stable result contracts; P15 deployment follows measured dependency/compute/security requirements.

## 6. Model selection is downstream of evidence

Do not start by choosing Faster R-CNN, U-Net or a foundation model. First verify:
1. source permissions and use limitations;
2. patient/exam/image/lesion linkage;
3. annotation semantics and reader agreement;
4. endpoint and reference standard;
5. patient-grouped split before patches or augmentation;
6. baseline and statistical analysis plan;
7. compute, resolution and memory profile;
8. validation-only selection and sealed-test evaluation.

The first detector class is selected by eligible spatial annotation counts and quality, not convenience. ROI model selection is based on expert masks and regional coverage, not global Dice alone.

## 7. Implementation cycle

Each work item is one small vertical slice:
1. inspect existing call graph/contracts/related tests;
2. define behavior, scope and acceptance criteria;
3. verify scientific/API/dataset evidence;
4. select or update ADR/protocol;
5. implement smallest safe change;
6. add known-answer, boundary, failure and regression tests;
7. run continuous code assurance;
8. independently inspect full diff;
9. update matrix, architecture, backlog and STATE in the same PR;
10. record exact commit, CI evidence and remaining limitations.

No audit loop is allowed without a code change, test, decision or named blocker.

## 8. Definition of done for each module

A module is not “done” because a class exists or an import passes. It needs:
- explicit input/output contract and version;
- documented source/derived representation and provenance;
- deterministic failure/UNKNOWN/ABSTAIN behavior;
- unit, integration, edge and regression tests;
- known-answer or independent reference benchmark where the module is numerical/scientific;
- patient/annotation/label semantics and privacy controls where data are involved;
- evidence-backed acceptance report and limitations;
- state/matrix/architecture updates.

## 9. Anti-vibe-coding rules

Prohibited:
- duplicating an existing tested registry, metric or pipeline;
- inventing API methods, citations, datasets, licenses, benchmark values or clinical labels;
- broad exception swallowing or silent fallbacks;
- missing values silently converted to zero/negative;
- unitless measurements or unverified physical geometry;
- mocks presented as integration evidence;
- test leakage or splitting after tiling;
- ROI as a hard exclusion boundary;
- BI-RADS used as histopathology;
- giant mixed-scope PRs and speculative infrastructure;
- code/docs claims that exceed the tests and measurements.

See CONTINUOUS_CODE_ASSURANCE.md for severity, static/security gates and full-diff review.

## 10. Target before INCAN transfer

The target is MVP-0D plus an MVP-0E software package that passes independent numerical/reference benchmarks and clean local installation. The actual institution-specific phantom measurements, certificate authenticity, equipment-specific physicist agreement and external-domain performance are validation tasks at the receiving site after required institutional approval.

A green software CI does not establish physical accuracy, clinical validity, IEC conformity, equipment acceptance or permission for clinical use.


## 11. P0 Research OS implementation status

The first executable P0 slice uses strict JSON contracts without new runtime dependencies. Run oncoprecision research validate-workspace from the repository root. It binds the evidence registry, a pathway, its protocol and the master matrix.

Passing verifies schema/contract consistency and repository traceability only. VERIFIED means source provenance was inspected; it does not establish scientific truth, legal authorization, institutional privacy approval, physical accuracy or clinical validity.

Only the controlled dataset-intake/governance pathway is seeded. The other endpoint pathways, external source audit, signed freeze and immutable experiment registry remain open. Keep P0 PARTIAL until the remaining outputs exist.


## 12. Research catalog, protocol freezes and experiment registry

Validate six pathway/protocol pairs with oncoprecision research validate-catalog. Source audits distinguish browser-reviewed metadata from exact fetched-byte hashes, and dataset licenses/DUAs from institutional authorization. Retrieval is HTTPS allowlisted, limited to 2 MiB and metadata-only.

Protocol freezing creates a separate immutable snapshot and receipt; the DRAFT remains unchanged. A primary endpoint change requires a new protocol and experiment. Experiment manifests require frozen protocol hashes plus dataset/split/preprocessing/config/code/environment/seeds/endpoints/reference/statistical-plan hashes. The local SQLite store uses append-only triggers and hash-chained events. It is tamper-evident, not WORM/signed, and must not contain patient data.
