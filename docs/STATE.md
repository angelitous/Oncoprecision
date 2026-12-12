# OncoPrecision — active state

**Reconstruction baseline:** 2026-12-11  
**Active branch:** rebuild/research-platform-20261211  
**Product status:** research prototype only; not a medical device; not for clinical use.

## Approved direction
- Thesis: finding detection/localization and malignancy classification are separate tasks with separate reference standards.
- Market: Mexico-first collaboration/validation; globally extensible.
- Deployment: hybrid, local institutional inference and optional central management; no PHI/image export by default.
- Product: Detection Intelligence + Validation & Assurance Intelligence over shared infrastructure.
- Canonical full target pipeline: docs/architecture/MASTER_PIPELINE_AND_PHASES.md.

## Current implementation state (P1/AIME + Phase 3 engineering foundation)
- **P1 Data Intake & Governance: PARTIAL / ENGINEERING IMPLEMENTED.** Typed dataset registry, unknown-by-default license/use fields, atomic JSON persistence, recursive file scanning, SHA-256 manifests, exact-content duplicate grouping, keyed HMAC pseudonyms for patient/study/series/instance linkage, privacy-minimized intake records and governance/validation reports.
- **AIME: PARTIAL / ENGINEERING IMPLEMENTED.** Strict 2D digital mammography SOP Class gating; transfer-syntax decoding is delegated to pydicom, with the full syntax/codec matrix still unverified; 8/16-bit single-sample MONOCHROME1/2 baseline; signed/unsigned decode checks; metadata extraction; explicit DBT, Breast Projection image-set, multiframe, presentation, derived and unknown-SOP rejection; preserved decoded source pixels; versioned modality and explicit VOI derived representations; image profiles and provenance.
- **Phase 3 Scanner Characterization: PARTIAL / ENGINEERING IMPLEMENTED.** DICOM-declared scanner-class signature using manufacturer/model/software and non-unique detector descriptors; image-level acquisition facts with source tags and units (geometry, breast compression, X-ray generation/filtration, exposure index and detector descriptors). No serial/device ID is serialized. This is a class signature, not unique device identity.
- **Equipment / Phantom QA evidence: PARTIAL / ENGINEERING IMPLEMENTED.** Versioned protocol scope, phantom identity, acquisition-condition provenance, measurements with units/method/optional uncertainty, explicitly approved criteria with document/version/section + model/software applicability, SHA-256 evidence references, and medical-physicist review/sign-off requirements. Atomic immutable JSON registry and deterministic criteria evaluator are implemented.
- **Phantom Image Analysis: PARTIAL / ENGINEERING IMPLEMENTED.** IAEA HHS No. 47 §4.2.10 45 mm PMMA image-receptor uniformity extractor calculates per-ROI MPV/SD, local uniformity and conditional global uniformity from a reviewed analysis mask. It uses detector-plane ImagerPixelSpacing, requires acquisition/phantom attestations and abstains when geometry/context is insufficient. Continuous metrics can be transferred into the Equipment QA registry; no tolerance or equipment PASS/FAIL is generated. No ACR fibre/speck/mass visual scoring, MTF/DQE/HVL/dose/AEC metrology or physical phantom validation is implemented.
- **Image-level QC: PARTIAL.** Existing QC is preserved and now receives DICOM/image-level results. The current image profile reports histogram, observed range, constant image and potential code-value clipping. It is technical QC, not diagnostic quality assessment.
- **Research path: PARTIAL.** `oncoprecision intake` composes registry → manifest/intake → governance → AIME → image profile → provenance → QC → structured output. Existing `inspect` and ROI candidate remain available.

## Rebuild gates
| Gate | State | Exit criteria |
|---|---|---|
| R0 — clean foundation | PASS | Clean package, docs, tests and CI. |
| R1 — P1 intake/AIME | PARTIAL | Synthetic engineering path implemented; external datasets, rights, codec matrix, 2D mammography IOD edge cases and institutional privacy review pending. |
| R2 — physics/scanner/image QC | PARTIAL | DICOM-declared scanner/acquisition profile, independent equipment-QA evidence registry/evaluator and IAEA §4.2.10 continuous uniformity extractor implemented; real phantom comparison, physical metrology, multi-vendor domain validation and validated image QC remain pending. |
| R3 — ROI/anatomy | PROTOTYPE | Heuristic candidate only; expert masks and U-Net/nnU-Net comparison pending. |
| R4 — BCQE | PARTIAL | Classic FCM primitive only; adaptive variants, tissue mapping and validation pending. |
| R5 — NVCE/MLLE | NOT STARTED | Feature/calibration experiments and validated 2D measurements. |
| R6 — detection | NOT STARTED | Patient-grouped cohort, spatial labels, detector and FROC. |
| R7 — malignancy | BLOCKED | Verified lesion/patient-linked histopathology references. |
| R8 — uncertainty/QC | PARTIAL | Basic QC aggregation and FCM entropy; complete OOD, ensemble, calibration and policy validation pending. |
| R9 — evaluation/generalization | PARTIAL | Metric primitives and split check; external cohort, confidence intervals and subgroup analysis pending. |
| R10 — research demo | PARTIAL | Intake/AIME structured JSON and DICOM-to-profile-to-ROI candidate; viewer/detector path pending. |
| R11 — hybrid deployment | NOT STARTED | Local inference, integration, security and regulatory requirements. |

## Implemented source components
- Dataset registry contracts and atomic JSON store; unknown licenses/permissions never default to allowed.
- SHA-256 file inventory and deterministic content-manifest digest; duplicate content grouping.
- HMAC-SHA256 pseudonymous patient, Study, Series and Instance references; no raw paths or raw IDs in manifests.
- Governance report for PHI-tag presence, private tags, burned-in annotation uncertainty and residual limitations; no de-identification claim.
- DICOM reader gated by Digital Mammography X-Ray Image Storage For Presentation/For Processing SOP Classes; explicit support states for DBT, Breast Projection image-set, multiframe, presentation objects, derived objects and unsupported SOP classes.
- Scanner characterization emits a deterministic vendor/model/software/detector-class fingerprint (not a unique device ID), DICOM acquisition facts with tag/unit provenance, and a separate QC report that keeps phantom/equipment QA as REVIEW_REQUIRED until independent evidence is linked.
- Equipment QA records are stored separately from per-image QC; a numeric comparison is only evaluable against explicit, versioned, model/software-scoped criteria approved by a medical physicist. A final PASS requires a recorded physicist acceptance and hashed evidence.
- The IAEA uniformity extractor emits LU/GU and ROI statistics only, requires 45 mm PMMA/AEC/operator attestations, and prefers ImagerPixelSpacing for detector-plane ROI geometry. Reviewed mask and flat-field applicability are explicit inputs. Extracted metrics can become QAMeasurements; criteria and sign-off remain a separate QA decision.
- Pixel encoding checks for BitsAllocated/BitsStored/HighBit, signedness, samples and MONOCHROME1/2; decoded source array is read-only.
- pydicom-backed modality LUT/rescale and optional VOI-derived representations with representation hashes and transform provenance. No automatic inversion or VOI windowing.
- Image profile histogram, range, constant-image flag and potential clipping at the stored code-value bounds.
- Dataset intake CLI and end-to-end JSON output; existing ROI, FCM, uncertainty, QC and evaluation primitives retained.

## Verification status
- Latest implementation/test commit: `9cde11bac7497bcbf88ba9c620b2955a9fd37501`.
- GitHub Actions push run [48932526671](https://github.com/angelitous/Oncoprecision/actions/runs/48932526671): successful.
- GitHub Actions pull-request run [48932522973](https://github.com/angelitous/Oncoprecision/actions/runs/48932522973): successful.
- Ruff configured checks: all passed.
- Pytest: **61 passed**.
- Evidence is software engineering validation on synthetic DICOM fixtures and synthetic phantom pixel arrays only. No physical phantom, paired physicist reference analysis, repeatability/reproducibility, independent scanner metrology, diagnostic performance, regulatory compliance or clinical validity is claimed.

## Immediate next implementation
1. Expand standards-backed DICOM fixtures for implicit/explicit VR and endian variants, LUT edge cases, malformed pixel metadata and decoder/codec availability; record the exact supported transfer-syntax matrix.
2. Verify Mammo-MX source/version/license and annotation/patient-linkage semantics before cohort import or model training.
3. Complete institutional privacy review, including private tags, pixel-burned text, overlays, presentation objects and associated documents.
4. Validate the IAEA uniformity extractor against a real 45 mm PMMA acquisition and a physicist-reviewed reference result; estimate repeatability and reproducibility before any equipment acceptance use.
5. Add the separate IAEA §4.2.9 response/noise multi-exposure evaluator after defining exposure/kerma traceability and the exact processing domain.
6. Continue expert-reference ROI/anatomy experiments in parallel; ROI is not a gate for the full-field lesion path.

## Data and safety
- Never commit DICOM, patient CSVs, original identifiers/UIDs, identity keys, clinical reports or private data.
- BI-RADS is radiological assessment, not histopathology.
- Missing annotations are unknown, not negative.
- ROI is never the sole hard filter for lesion analysis.
- Preserve decoded source pixels and record every derived representation.
- No training/tuning on held-out test data.
- Synthetic fixtures test software behavior, not clinical efficacy.
