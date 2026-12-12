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
- **Phantom Image Analysis: PARTIAL / ENGINEERING IMPLEMENTED.** IAEA HHS No. 47 §4.2.10 45 mm PMMA image-receptor uniformity extractor calculates per-ROI MPV/SD, local uniformity and conditional global uniformity from a reviewed analysis mask. It uses detector-plane ImagerPixelSpacing, requires acquisition/phantom attestations and abstains when geometry/context is insufficient. Continuous metrics can be transferred into the Equipment QA registry; no tolerance or equipment PASS/FAIL is generated.
- **Response / Noise Analysis: PARTIAL / ENGINEERING IMPLEMENTED.** IAEA HHS No. 47 §4.2.9 multiexposure 45 mm PMMA engine analyzes 8–10 manual exposures, response MPV regression, Eq. (9) per-exposure indices, ROI SD² noise regression and R². DR response uses incident air kerma; CR requires manufacturer-documented linear/log response, externally normalized pixels, same plate/readout mode and reciprocal noise axis. Kerma/mAs source references and image SHA-256 provenance are retained. No dosimetry, normalization, tolerances, baseline or automatic equipment PASS/FAIL are implemented.
- **Phantom Precision Analysis: PARTIAL / ENGINEERING IMPLEMENTED.** Balanced one-way random-effects ANOVA over repeated acquisitions estimates within-session repeatability SD, between-session variance and within-facility temporal intermediate-precision SD. The study fixes facility/scanner/operator/phantom/protocol/metric/pipeline, retains per-observation measurement/image/environment provenance and abstains on invalid or unbalanced designs. Inter-operator, inter-scanner and inter-laboratory reproducibility, physical validation and acceptance thresholds remain pending.
- **Image-level QC: PARTIAL.** Existing QC is preserved and now receives DICOM/image-level results. The current image profile reports histogram, observed range, constant image and potential code-value clipping. It is technical QC, not diagnostic quality assessment.
- **Research path: PARTIAL.** `oncoprecision intake` composes registry → manifest/intake → governance → AIME → image profile → provenance → QC → structured output. Existing `inspect` and ROI candidate remain available.

## Rebuild gates
| Gate | State | Exit criteria |
|---|---|---|
| R0 — clean foundation | PASS | Clean package, docs, tests and CI. |
| R1 — P1 intake/AIME | PARTIAL | Synthetic engineering path implemented; external datasets, rights, codec matrix, 2D mammography IOD edge cases and institutional privacy review pending. |
| R2 — physics/scanner/image QC | PARTIAL | DICOM-declared scanner/acquisition profile, independent equipment-QA evidence registry/evaluator, IAEA §4.2.10 uniformity extractor and §4.2.9 response/noise regression engine implemented; real phantom agreement, dosimetry, repeatability/reproducibility, multi-vendor validation and diagnostic image QC remain pending. |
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
- The IAEA response/noise extractor analyzes DR/CR multiexposure series with one fixed ROI and fits MPV response and SD² noise models. It retains exposure setting/kerma references and image SHA-256 per series point; CR normalization and response transforms are externally documented requirements, not in-code transforms. Fitted metrics can become QAMeasurements.
- The phantom precision engine uses balanced one-way random-effects ANOVA to separate within-session repeatability from between-session temporal variation for one fixed facility/scanner/operator scope. It preserves observation provenance and exports continuous `QAMeasurement` values; it does not claim inter-laboratory reproducibility or issue acceptance.
- Pixel encoding checks for BitsAllocated/BitsStored/HighBit, signedness, samples and MONOCHROME1/2; decoded source array is read-only.
- pydicom-backed modality LUT/rescale and optional VOI-derived representations with representation hashes and transform provenance. No automatic inversion or VOI windowing.
- Image profile histogram, range, constant-image flag and potential clipping at the stored code-value bounds.
- Dataset intake CLI and end-to-end JSON output; existing ROI, FCM, uncertainty, QC and evaluation primitives retained.

## Verification status

- **Latest precision source commit:** `f648f2ab06b96e00f7b9fe3d585464bb95d1d390` (the branch has subsequent documentation commits).
- **New precision implementation:** source `f648f2a`; test suite `ab76b7e`; QA/ADR/state/roadmap documentation committed on the same branch.
- **Last previously verified baseline:** commit `cdeabaad5d8f0ee3705c68bddca50da7806a0681`; GitHub Actions push run [48933405731](https://github.com/angelitous/Oncoprecision/actions/runs/48933405731) and pull-request run [48933408900](https://github.com/angelitous/Oncoprecision/actions/runs/48933408900) succeeded with Ruff checks and 73 tests.
- **Current precision changes:** the new precision test file is committed, but GitHub Actions returned no workflow runs or status checks for the current head at the time of this update. The new test cases have not been represented as passing; a complete post-change CI result is still required.
- No local test run is claimed. The existing 73-test result applies only to the pre-precision baseline.
- Any successful synthetic software tests do not establish physical phantom agreement, dosimeter traceability, qualified physicist concordance, repeatability in a real scanner, inter-facility reproducibility, diagnostic performance, regulatory compliance or clinical validity.

## Immediate next implementation
1. Expand standards-backed DICOM fixtures for implicit/explicit VR and endian variants, LUT edge cases, malformed pixel metadata and decoder/codec availability; record the exact supported transfer-syntax matrix.
2. Verify Mammo-MX source/version/license and annotation/patient-linkage semantics before cohort import or model training.
3. Complete institutional privacy review, including private tags, pixel-burned text, overlays, presentation objects and associated documents.
4. Validate both IAEA §4.2.10 uniformity and §4.2.9 response/noise outputs against real PMMA acquisitions and physicist-reviewed reference analyses; include traceable dosimetry, repeatability and reproducibility.
5. Implement manufacturer-documented CR normalization/response handling only after a concrete equipment manual and reference acquisition are available.
6. Expand multi-vendor and transfer-syntax coverage; continue expert-reference ROI/anatomy experiments in parallel.

## Data and safety
- Never commit DICOM, patient CSVs, original identifiers/UIDs, identity keys, clinical reports or private data.
- BI-RADS is radiological assessment, not histopathology.
- Missing annotations are unknown, not negative.
- ROI is never the sole hard filter for lesion analysis.
- Preserve decoded source pixels and record every derived representation.
- No training/tuning on held-out test data.
- Synthetic fixtures test software behavior, not clinical efficacy.
