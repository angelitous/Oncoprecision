# MVP 0.1 — Integration assessment and execution pathway

**Assessment date:** 2026-12-12  
**Authority:** MVP 0.1 Build Specification, phase instructions P0–P15 and the active repository state.  
**Purpose:** reconcile the MVP specification with the implementation that actually exists and establish a gated, bug-resistant development sequence.

## 1. Executive assessment

MVP 0.1 is specified as one integrated research platform with two connected but distinct paths:

1. **Patient-image path:** authorized dataset → governance and linkage → AIME/DICOM → scanner profile → image QC → ROI/BCQE/NVCE/MLLE and full-field detection → conditional pathology-linked malignancy → uncertainty/QC → evaluation → local dossier/viewer.
2. **Equipment/physics path:** phantom protocol and traceable measurements → uniformity, response/noise, MTF, NPS and DQE → metrological uncertainty → equipment-QA evidence and qualified review.

These paths share scanner-profile and QA-record references. A phantom result is not a patient-image result; equipment QA is not per-image QC.

The active branch already contains substantial engineering, especially intake/governance, AIME, scanner characterization, phantom analysis, DQE and uncertainty tooling. It does **not** yet contain an end-to-end MVP. Existing metrics and mathematical primitives must not be described as trained or validated models.

The MVP specification is the product authority. The master pipeline remains the architecture authority. The machine-readable validation matrix is the status/release-gate authority. The execution backlog is the work queue. The state file records current evidence. This assessment connects them; it is not a competing architecture.

## 2. Fixed MVP 0.1 scope

### Included
- Conventional 2D full-field digital mammography (FFDM), only for explicitly supported DICOM SOP classes, transfer syntaxes and pixel encodings.
- Controlled local-folder intake, rights/academic-use gate, pseudonymous patient hierarchy and source/derived provenance.
- Scanner/acquisition characterization with DICOM tag and unit lineage.
- Per-image technical QC, anatomy/ROI, baseline breast-composition analysis, feature/measurement records, full-field detection/localization, uncertainty, cross-stage QC, evaluation and a local research dossier/viewer.
- A separate phantom/equipment QA path with traceable evidence and physicist-review states.
- Local research execution; no patient-image or PHI export by default.

### Explicitly excluded from MVP 0.1
- DBT, multiframe/tomosynthesis and 3D reconstruction.
- CT/Hounsfield-unit physics or CT reconstruction concepts.
- Production PACS/DICOMweb write integration. Local folder intake is the initial boundary.
- Cloud upload of patient images/PHI, autonomous clinical triage, diagnosis or treatment advice.
- Continuous self-retraining or production threshold adaptation.
- Universal image-quality/tissue-intensity thresholds without evidence.
- Claims of complete IEC 62220-1-2 conformity or full DQE(u,v) from the current axial-curve outputs.
- Automatic equipment acceptance from patient images or DICOM metadata alone.

Remote dataset-recovery connectors are not a prerequisite for MVP 0.1: approved data can be acquired through a controlled local import. They remain a later adapter when scale, source APIs and licensing justify them.

## 3. Current implementation versus MVP phases

The following states reflect source inspection and the machine-readable matrix on the assessment date. “Partial” means only the stated components exist; it does not imply the entire phase is complete.

| MVP phase | Current state | What exists | Blocking work / next acceptance evidence |
|---|---|---|---|
| P0 Research OS | SPECIFIED / partial governance | Research charter, protocol, ADRs, development framework and backlog | Create endpoint-specific pathway records, decision/evidence registry, frozen endpoints and stop rules. |
| P1 Intake & governance | PARTIAL | Typed registry; explicit ACCEPTED / REJECTED / REQUIRES_REVIEW contract; documented license/use/consent/ethics/privacy evidence fields; SHA-256 manifests, duplicate grouping, HMAC pseudonyms and per-file decisions | External authentication of authorization evidence; selected dataset rights/linkage/label/privacy audit; institutional de-identification and pixel-level privacy review. |
| P2 AIME/DICOM | PARTIAL | Mammography SOP gates, Part 10 consistency, baseline 8/16-bit single-frame decode, representation lineage and hash-linked per-file decode failure outcomes | Freeze the supported-object matrix for an approved source; independent decoder/known-answer comparison; complete adversarial and source-required codec coverage. |
| P3 Physics/scanner/equipment QA | PARTIAL | Scanner-class facts with tag/unit provenance and a dataset-level class registry; QA evidence contracts, uniformity, response/noise, precision, MTF, NPS, separate DQE routes and IEC uncertainty/pilot tooling | Integrate all equipment/phantom results into a versioned evidence registry; independent numerical benchmarks; real traceable acquisitions and physicist concordance remain external physical evidence. |
| P4 Image QC | PARTIAL | Versioned 1.1.0 technical rules with IDs/severity for dimensions, pixel encoding, frame/grayscale layout, finite values, spacing, intensity summary and potential stored-code clipping | Add task-specific artifact/truncation/view/domain checks with evidence-sourced policies and an adjudicated fault benchmark. |
| P5 ROI/anatomy | PROTOTYPE | Otsu/largest-component ROI candidate and structural checks | Expert masks/adjudication, MLO pectoral handling, posterior/peripheral coverage and full-field lesion-preservation benchmark. |
| P6 BCQE | PARTIAL | Classic Fuzzy C-Means primitive | Compare B0/B1 variants, reference-mapped tissue labels, uncertain fraction and cross-domain stability. FCM membership is not probability or histology. |
| P7 NVCE | NOT IMPLEMENTED | Scope and requirements documented | Versioned feature registry, reproducible features, stability/domain tests and leakage-safe calibration experiments. |
| P8 MLLE | NOT IMPLEMENTED | Scope and requirements documented | 2D measurements, coordinate/spacing semantics, unit guards and repeatability/agreement reference. |
| P9 Detection | NOT IMPLEMENTED | IoU, matching, FROC and patient-split primitives | Audit spatial labels; freeze one primary class; build full-field/tiled detector; validate coordinate round trips; locked patient-level FROC test. |
| P10 Malignancy | BLOCKED | Classification metric primitives | Only unblock with permitted lesion-to-patient-to-exam histopathology linkage and pathology review. BI-RADS is not a substitute. |
| P11 Uncertainty | PARTIAL | FCM-membership entropy and metrological DQE uncertainty tools | Add model calibration, segmentation/detection uncertainty, OOD and risk/coverage; do not combine unlike uncertainty into one score. |
| P12 QC orchestration | PARTIAL | Typed QC state/checks and event-style aggregation | Complete event contracts, versioned policy registry, bounded/idempotent recovery and end-to-end event replay. |
| P13 Evaluation | PARTIAL | Detection/classification metrics, patient-split checks and experiment manifests | Manifest-driven runner, cluster-aware confidence intervals, subgroup reports and reproducible cohort dossiers. |
| P14 Research UI/reporting | NOT IMPLEMENTED | CLI JSON outputs | Local source/derived viewer, aligned overlays, QC/uncertainty/provenance timeline and JSON/HTML/PDF dossier. |
| P15 Deployment/security | SPECIFIED | Local/hybrid direction and governance | Clean local runtime, least privilege, audit, rollback, offline/network tests and no outbound PHI verification. |

### Important existing-code boundaries

- Current AIME support is not “all DICOM”; its verified baseline is explicitly narrower. Unsupported codecs/classes must abstain or quarantine.
- ROI is a heuristic prototype, not validated anatomy segmentation.
- FCM is an unsupervised mathematical primitive, not a breast-tissue classifier.
- Detection evaluation functions do not constitute a trained detector.
- Classification metrics do not constitute a malignancy model.
- The existing IEC W_in/W_out output is fourteen one-dimensional axial curves, not full two-dimensional DQE(u,v).
- Empirical repeatability tools and a Type B/GUM builder are software/protocol work. They do not fabricate real acquisition blocks, certify calibration documents or prove physical independence.
- A green CI result establishes only the behavior covered by tests; it does not establish physical accuracy or clinical performance.

## 4. MVP release tiers and dependency order

The same platform is delivered incrementally. Each tier inherits the earlier tier; a later tier cannot bypass an earlier data/contract gate.

| Tier | Scope | Added requirements | Key exit evidence |
|---|---|---|---|
| MVP-0A | Data and acquisition foundation | P0–P4 core | Rights-approved local cohort, DICOM support matrix, source/derived provenance, scanner profile and per-image technical QC dossier. |
| MVP-0B | Anatomy/composition/quantification | P5–P8 | Expert masks, ROI/BCQE comparisons, feature registry and unit-safe 2D measurement references. |
| MVP-0C | Full-field detection | P9 | One frozen finding endpoint, patient-independent splits, trained baseline and locked test FROC/error review. |
| MVP-0D | Integrated research MVP | P11–P15 | Reproducible case dossier, local viewer, stage events, uncertainty/abstention, evaluation runner and secure local runtime. |
| MVP-0E | Physical assurance software package | P3 phantom/metrology path | Independent known-answer/reference benchmarks, repeatability/GUM tooling and an acquisition protocol ready for institutional physical validation. |

**Conditional malignancy rule:** MVP-0D may carry a BLOCKED malignancy module only when the dossier explicitly reports NOT_AVAILABLE with reason NO_VALID_LESION_LINKED_HISTOPATHOLOGY_REFERENCE. It must never emit BENIGN or NEGATIVE by default. If a valid pathology cohort becomes available, the module receives its own dataset, protocol, model and validation gate.

**Pre-INCAN transfer target:** MVP-0D plus the software/reference-benchmarked MVP-0E package. Actual institution-specific phantom acquisitions, calibration-certificate authenticity, dosimeter traceability and qualified physicist concordance are the external physical-validation work that the transfer is intended to enable. This distinction must be visible in the report; software readiness is not physical validation.

The FULL_PLATFORM gate in the master matrix remains a separate, broader future-system target. It includes modules outside MVP 0.1 and must not be confused with the staged MVP gates.

## 5. Dependency-aware implementation sequence

1. **E0 — Development control:** freeze the scope and contracts, enable continuous CI/static/security checks, and require traceability for every change.
2. **P0/P1 — Research and data:** create endpoint pathway records and audit the chosen public dataset(s) before any training.
3. **P2 — AIME:** establish the exact supported FFDM input contract and known-answer/adversarial decode fixtures.
4. **P3 — Engineering integration:** preserve the current metrology code, integrate its records into the shared provenance/QC contract and benchmark numerical routines independently. Run this workstream in parallel with P1/P2 where it has no data dependency.
5. **P4 — Image QC:** finish the deterministic technical-QC layer before anatomy or detector training.
6. **P5/P6 — ROI and BCQE:** establish expert masks first; compare the classical ROI and FCM baselines to the reference. No U-Net or supervised tissue claim before the mask/reference gate.
7. **P7/P8 — NVCE and MLLE:** build small, prespecified, unit-safe registries after the relevant masks, annotations and feature representations are available. These can proceed in parallel when contracts are independent.
8. **P9 — Detection:** audit spatial annotations and patient linkage; then build one baseline. Preserve full-field analysis regardless of ROI.
9. **P10 — Malignancy:** work only on pathology cohort discovery and linkage verification while blocked; do not build a proxy-label classifier.
10. **P11/P12 — Uncertainty and QC:** implement the event and uncertainty contracts early, then integrate them stage by stage. Do not defer them until all algorithms are complete.
11. **P13–P15 — Evaluation/UI/deployment:** build a frozen-manifest runner, then the viewer/report and controlled local runtime. No cloud/PACS/database expansion without a documented need.

Do not begin by selecting Faster R-CNN, U-Net or a large foundation model. Model selection follows annotation audit, baseline definition, compute profiling and a recorded ADR.

## 3.1 MVP-0A integration increment — 2026-12-12

The repository now implements a deeper local vertical path without changing the existing module boundaries:

- Governance now expresses explicit admission states and requires a complete declared evidence record before AIME processing.
- The pipeline reports an outcome for every unique source hash. An AIME decode failure is isolated to its file, with a stable code and pseudonymous linkage; sibling files continue independently.
- The output includes a scanner-class registry, a per-study dossier for each pseudonymized patient/study pair (or a per-instance unlinked dossier), a dossier manifest and a final intake_report.json.
- Per-image technical QC is versioned (1.1.0) and includes severity/rule identifiers. Code-value boundary occupancy is a warning only.
- The CLI writes the final intake report last. The report is the completion marker; intermediate artifacts without it do not constitute a complete run.

This is an implementation/synthetic-verification increment, not a full MVP-0A release. Real dataset rights and annotation audits, institutional privacy approval, independent AIME/decoder references, scanner/physics benchmarks and the research operating-system/experiment-evidence contracts remain open. MVP-0A must therefore remain NOT_READY_FOR_EXTERNAL_VALIDATION.