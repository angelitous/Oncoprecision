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
- **Spatial Resolution / MTF: PARTIAL / ENGINEERING IMPLEMENTED.** IAEA HHS No. 47 §4.2.11 single-edge directional MTF extractor accepts only the conventional 2D Digital Mammography X-Ray Image Storage For Processing SOP Class (rejects For Presentation and DERIVED image types), a reviewed edge ROI and externally linearized pixel matrix. It fits a physical slanted edge, oversamples ESF, derives LSF and FFT-normalized MTF, and reports MTF50/20 plus MTF at 2.5/5/7.5 cycles/mm when within directional detector Nyquist. Image/tool/exposure/linearization/pipeline provenance is retained and continuous outputs feed Equipment QA. No IEC compliance, baseline comparison, manufacturer acceptance threshold or physical validation is claimed.
- **Noise Power Spectrum (NPS/NNPS): PARTIAL / ENGINEERING IMPLEMENTED.** Single-level 2D NPS over a reviewed 50×50 mm region, default 256×256 sub-ROIs with 50% overlap, optional 2D quadratic trend removal, 14-bin horizontal/vertical profiles and NNPS. A separate seven-level orchestrator validates 1/8 through 8× reference incident-air-kerma levels, acquisition/processing invariants and detector-calibration continuity with an auditable offset-only exception. It retains all seven curves independently; DQE/NEQ, physical detector validation and physicist review remain pending.
- **DQE: PARTIAL / ENGINEERING IMPLEMENTED — NNPS-BASED RESEARCH FORMULATION.** Produces horizontal and vertical curves for seven levels using two orthogonal presampling MTF measurements, externally characterized spectrum-specific q0, detector-plane KAD, and directional NNPS. Requires calibrated-dosimeter provenance, detector-plane geometry correction, matched beam quality and first-HVL measurement/reference, one shared manual MTF exposure-setting reference, calibration/processing invariants, uncertainty references and an independence attestation for RSS propagation. The formula follows Marshall et al. (2011) Eq. (2); it is not the exact IEC 62220-1-2 W_in/W_out calculation described by Dobrzyńska et al. (2022). No IEC conformity, regulatory, clinical or equipment-acceptance claim is made; physical validation remains pending. The serialized result retains q0 beam quality, first HVL, KAD/dosimeter/geometry, MTF artifact and exposure references.
- **IEC W_in/W_out DQE: PARTIAL / ENGINEERING IMPLEMENTED.** `iec_dqe.py` applies the same calibrated inverse STP to raw For Processing flat-fields and orthogonal MTF edge images, then calculates `DQE = MTF² × (SNR_in² × K_AD) / NPS_out` at seven exposure levels. K_AD is linked to exact NPS level/acquisition IDs and requires calibrated-dosimeter, detector-plane correction, measurement-position and uncertainty references. It emits 14 one-dimensional horizontal/vertical axial curves (7 levels × 2 directions), not a full two-dimensional DQE(u,v) map. The NNPS-based research DQE remains a separate method. No complete IEC conformity, physical accuracy, clinical validity or equipment acceptance is claimed.
- **IEC DQE uncertainty: PARTIAL / ENGINEERING IMPLEMENTED.** Adds mutually exclusive first-order uncertainty routes: legacy RSS only under explicit referenced independence attestation, or per-frequency GUM covariance using 14 records (7 exposure levels × 2 axes) of 4×4 correlation matrices for MTF, SNR_in², K_AD and NPS_out. Matrices are bound to exact NPS frequency grids and checked for real finite coefficients, symmetry, unit diagonal, [-1,1] bounds and positive semidefiniteness. Each curve retains marginal components, matrices, signed covariance contribution and source reference. Cross-frequency/cross-exposure covariance, empirical correlation estimation, degrees of freedom, complete GUM budget and Monte Carlo/nonlinear propagation remain pending.
- **Image-level QC: PARTIAL.** Existing QC is preserved and now receives DICOM/image-level results. The current image profile reports histogram, observed range, constant image and potential code-value clipping. It is technical QC, not diagnostic quality assessment.
- **Research path: PARTIAL.** `oncoprecision intake` composes registry → manifest/intake → governance → AIME → image profile → provenance → QC → structured output. Existing `inspect` and ROI candidate remain available.

## Rebuild gates
| Gate | State | Exit criteria |
|---|---|---|
| R0 — clean foundation | PASS | Clean package, docs, tests and CI. |
| R1 — P1 intake/AIME | PARTIAL | Synthetic engineering path implemented; external datasets, rights, codec matrix, 2D mammography IOD edge cases and institutional privacy review pending. |
| R2 — physics/scanner/image QC | PARTIAL | DICOM scanner/acquisition profile; equipment-QA evidence registry/evaluator; IAEA §4.2.10 uniformity, §4.2.9 response/noise, §4.2.11 For Processing slanted-edge MTF; single-/seven-level NPS; temporal precision; separate NNPS-based research DQE and IEC W_in/W_out DQE with first-order covariance-aware uncertainty support | Physical phantom/detector and qualified-physicist validation; traceable STP/SNR_in²/spectrum/HVL and K_AD metrology; full two-dimensional DQE(u,v), complete IEC 62220-1-2 validation, complete GUM budget, empirical/cross-frequency/cross-exposure covariance, Monte Carlo/nonlinear propagation, repeatability/reproducibility, multi-vendor and diagnostic image QC |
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

- **Latest validated IEC DQE source/test commit:** `d69049b6ab1364657383630627aeea86d01adb45`.
- **IEC equation path:** `src/oncoprecision/phantom/iec_dqe.py`; W_in/W_out uses inverse-STP output NPS, two orthogonal presampling MTF inputs and seven detector-plane K_AD records.
- **Uncertainty API:** `IECDQERelativeCovariance` and the optional `uncertainty_covariance` parameter are exported from `oncoprecision.phantom`.
- **Supported uncertainty models:** (1) first-order RSS only with explicit referenced input-independence attestation; or (2) first-order GUM relative-covariance propagation using 14 records (7 exposure levels × 2 directions), each carrying one 4×4 correlation matrix per NPS frequency bin.
- **Correlation components and sensitivity:** input order is MTF, SNR_in², K_AD, NPS_out; signed log-sensitivity is (2, 1, 1, -1). Correlation matrices are real/finite, bounded, symmetric, unit diagonal and positive semidefinite, and their frequency axes must exactly match the associated NPS profile.
- **Audit outputs:** each DQE curve retains the four marginal relative standard uncertainties, selected correlation matrices, covariance contribution to relative variance and covariance source reference. RSS attestation and covariance references are kept in separate fields.
- **GitHub Actions push run:** [49002362115](https://github.com/angelitous/Oncoprecision/actions/runs/49002362115) — successful on code/test head `d69049b`.
- **GitHub Actions pull-request run:** [49002355729](https://github.com/angelitous/Oncoprecision/actions/runs/49002355729) — successful on code/test head `d69049b`.
- Ruff configured checks: **all passed** in both runs.
- Pytest: **314 passed** in both runs.
- **Uncertainty boundary:** this is first-order per-frequency propagation. The correlation values are externally supplied, not estimated by the platform. Cross-frequency/cross-exposure covariance, empirical correlation estimation, degrees-of-freedom/effective coverage, complete GUM budget and Monte Carlo/nonlinear propagation remain pending.
- **DQE output boundary:** fourteen 1D directional axial curves (7 levels × horizontal/vertical); no full DQE(u,v) surface.
- CI uses synthetic fixtures. It does not establish physical DQE accuracy, dosimeter/spectrum traceability, qualified physicist concordance, IEC conformity, clinical performance or regulatory validity.

## Immediate next implementation
1. Expand standards-backed DICOM fixtures for implicit/explicit VR and endian variants, LUT edge cases, malformed pixel metadata and decoder/codec availability; record the exact supported transfer-syntax matrix.
2. Verify Mammo-MX source/version/license and annotation/patient-linkage semantics before cohort import or model training.
3. Complete institutional privacy review, including private tags, pixel-burned text, overlays, presentation objects and associated documents.
4. Validate uniformity, response/noise, MTF, NPS, seven-level NPS, NNPS-based research DQE and IEC W_in/W_out DQE against physical acquisitions and independent qualified-physicist reference outputs. Include STP inverse-response, spectrum/SNR_in², first-HVL, orthogonal MTF, detector-plane K_AD, geometry correction and dose-traceability evidence.
5. Extend the IEC DQE output from the current fourteen horizontal/vertical axial cuts to a defensible full two-dimensional DQE(u,v) implementation only after the required 2D MTF and 2D NPS treatment is specified and validated; complete the GUM uncertainty budget with covariance assessment.
6. Keep the NNPS-based research DQE clearly labeled as a distinct research formulation. Neither DQE path may drive clinical, regulatory or equipment acceptance decisions until independently validated and authorized.
7. Implement manufacturer-documented CR normalization/response handling only after a concrete equipment manual and reference acquisition are available; expand multi-vendor and transfer-syntax coverage in parallel.

## Data and safety
- Never commit DICOM, patient CSVs, original identifiers/UIDs, identity keys, clinical reports or private data.
- BI-RADS is radiological assessment, not histopathology.
- Missing annotations are unknown, not negative.
- ROI is never the sole hard filter for lesion analysis.
- Preserve decoded source pixels and record every derived representation.
- No training/tuning on held-out test data.
- Synthetic fixtures test software behavior, not clinical efficacy.
