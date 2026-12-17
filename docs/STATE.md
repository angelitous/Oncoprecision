# OncoPrecision — active state

**Reconstruction baseline:** 2026-12-15  
**Active integration branch:** feat/automated-dataset-training-campaign-20261216 (sequential dataset/task campaign; stacked on the PR #32 B0 evidence branch)  
**Product status:** research prototype only; not a medical device; not for clinical use.

## Approved direction
- Thesis: finding detection/localization and malignancy classification are separate tasks with separate reference standards.
- Market: Mexico-first collaboration/validation; globally extensible.
- Deployment: hybrid, local institutional inference and optional central management; no PHI/image export by default.
- Product: Detection Intelligence + Validation & Assurance Intelligence over shared infrastructure.
- Canonical full target pipeline: docs/architecture/MASTER_PIPELINE_AND_PHASES.md.

## Current implementation state (P1/AIME + Phase 3 engineering foundation)
- **P1 Data Intake & Governance: PARTIAL / ENGINEERING IMPLEMENTED.** Typed dataset registry, unknown-by-default license/use fields, atomic JSON persistence, recursive file scanning, SHA-256 manifests, exact-content duplicate grouping, keyed HMAC pseudonyms for patient/study/series/instance linkage, privacy-minimized intake records and governance/validation reports. Academic AIME processing now fails closed unless the record is VALIDATED, has a non-unknown license ID and reference, explicit academic permission, rights holder, permitted-use scope, redistribution and research restrictions, authorization date/evidence reference, responsible intake party, resolved consent/ethics states, and an accepted de-identification state. Admission is serialized as ACCEPTED, REJECTED or REQUIRES_REVIEW; BLOCKED/PROHIBITED rights produce ABSTAIN.
- **AIME: PARTIAL / ENGINEERING IMPLEMENTED.** Strict 2D digital mammography SOP Class gating; required Part 10 Media Storage SOP Class UID, Media Storage SOP Instance UID and Transfer Syntax UID are checked, and the two SOP identity UIDs are compared with dataset values; Implicit VR Little Endian, Explicit VR Little Endian and Deflated Explicit VR Little Endian are covered by 16-bit fixtures; Deflated Explicit VR compresses the complete data set and does not imply encapsulated Pixel Data support, while compressed Pixel Data codec/handler combinations remain unverified; 8/16-bit single-sample MONOCHROME1/2 baseline; signed/unsigned decode checks; metadata extraction; explicit DBT, Breast Projection image-set, multiframe, presentation, derived and unknown-SOP rejection; preserved decoded source pixels; versioned modality and explicit VOI derived representations; image profiles and provenance.
- **Phase 3 Scanner Characterization: PARTIAL / ENGINEERING IMPLEMENTED.** DICOM-declared scanner-class signature using manufacturer/model/software and non-unique detector descriptors; image-level acquisition facts with source tags and units (geometry, breast compression, X-ray generation/filtration, exposure index and detector descriptors). No serial/device ID is serialized. This is a class signature, not unique device identity.
- **Equipment / Phantom QA evidence: PARTIAL / ENGINEERING IMPLEMENTED.** Versioned protocol scope, phantom identity, acquisition-condition provenance, measurements with units/method/optional uncertainty, explicitly approved criteria with document/version/section + model/software applicability, SHA-256 evidence references, and medical-physicist review/sign-off requirements. Atomic immutable JSON registry and deterministic criteria evaluator are implemented.
- **Phantom Image Analysis: PARTIAL / ENGINEERING IMPLEMENTED.** IAEA HHS No. 47 §4.2.10 45 mm PMMA image-receptor uniformity extractor calculates per-ROI MPV/SD, local uniformity and conditional global uniformity from a reviewed analysis mask. It uses detector-plane ImagerPixelSpacing, requires acquisition/phantom attestations and abstains when geometry/context is insufficient. Continuous metrics can be transferred into the Equipment QA registry; no tolerance or equipment PASS/FAIL is generated.
- **Response / Noise Analysis: PARTIAL / ENGINEERING IMPLEMENTED.** IAEA HHS No. 47 §4.2.9 multiexposure 45 mm PMMA engine analyzes 8–10 manual exposures, response MPV regression, Eq. (9) per-exposure indices, ROI SD² noise regression and R². DR response uses incident air kerma; CR requires manufacturer-documented linear/log response, externally normalized pixels, same plate/readout mode and reciprocal noise axis. Kerma/mAs source references and image SHA-256 provenance are retained. No dosimetry, normalization, tolerances, baseline or automatic equipment PASS/FAIL are implemented.
- **Phantom Precision Analysis: PARTIAL / ENGINEERING IMPLEMENTED.** Balanced one-way random-effects ANOVA over repeated acquisitions estimates within-session repeatability SD, between-session variance and within-facility temporal intermediate-precision SD. The study fixes facility/scanner/operator/phantom/protocol/metric/pipeline, retains per-observation measurement/image/environment provenance and abstains on invalid or unbalanced designs. Inter-operator, inter-scanner and inter-laboratory reproducibility, physical validation and acceptance thresholds remain pending.
- **Spatial Resolution / MTF: PARTIAL / ENGINEERING IMPLEMENTED.** IAEA HHS No. 47 §4.2.11 single-edge directional MTF extractor accepts only the conventional 2D Digital Mammography X-Ray Image Storage For Processing SOP Class (rejects For Presentation and DERIVED image types), a reviewed edge ROI and externally linearized pixel matrix. It fits a physical slanted edge, oversamples ESF, derives LSF and FFT-normalized MTF, and reports MTF50/20 plus MTF at 2.5/5/7.5 cycles/mm when within directional detector Nyquist. Image/tool/exposure/linearization/pipeline provenance is retained and continuous outputs feed Equipment QA. No IEC compliance, baseline comparison, manufacturer acceptance threshold or physical validation is claimed.
- **Noise Power Spectrum (NPS/NNPS): PARTIAL / ENGINEERING IMPLEMENTED.** Single-level 2D NPS over a reviewed 50×50 mm region, default 256×256 sub-ROIs with 50% overlap, optional 2D quadratic trend removal, 14-bin horizontal/vertical profiles and NNPS. A separate seven-level orchestrator validates 1/8 through 8× reference incident-air-kerma levels, acquisition/processing invariants and detector-calibration continuity with an auditable offset-only exception. It retains all seven curves independently; DQE/NEQ, physical detector validation and physicist review remain pending.
- **DQE: PARTIAL / ENGINEERING IMPLEMENTED — NNPS-BASED RESEARCH FORMULATION.** Produces horizontal and vertical curves for seven levels using two orthogonal presampling MTF measurements, externally characterized spectrum-specific q0, detector-plane KAD, and directional NNPS. Requires calibrated-dosimeter provenance, detector-plane geometry correction, matched beam quality and first-HVL measurement/reference, one shared manual MTF exposure-setting reference, calibration/processing invariants, uncertainty references and an independence attestation for RSS propagation. The formula follows Marshall et al. (2011) Eq. (2); it is not the exact IEC 62220-1-2 W_in/W_out calculation described by Dobrzyńska et al. (2022). No IEC conformity, regulatory, clinical or equipment-acceptance claim is made; physical validation remains pending. The serialized result retains q0 beam quality, first HVL, KAD/dosimeter/geometry, MTF artifact and exposure references.
- **IEC W_in/W_out DQE: PARTIAL / ENGINEERING IMPLEMENTED.** `iec_dqe.py` applies the same calibrated inverse STP to raw For Processing flat-fields and orthogonal MTF edge images, then calculates `DQE = MTF² × (SNR_in² × K_AD) / NPS_out` at seven exposure levels. K_AD is linked to exact NPS level/acquisition IDs and requires calibrated-dosimeter, detector-plane correction, measurement-position and uncertainty references. It emits 14 one-dimensional horizontal/vertical axial curves (7 levels × 2 directions), not a full two-dimensional DQE(u,v) map. The NNPS-based research DQE remains a separate method. No complete IEC conformity, physical accuracy, clinical validity or equipment acceptance is claimed.
- **IEC DQE uncertainty: PARTIAL / ENGINEERING IMPLEMENTED.** The base DQE API supports first-order RSS only under explicit referenced independence attestation, or per-frequency GUM covariance from 14 externally justified 4×4 correlation records. A separate empirical engine now estimates Type A covariance from complete independent repeated blocks and runs paired empirical Monte Carlo. It also reports STP slope/intercept correlations against MTF, SNR_in², K_AD and NPS_out. No physical repeated blocks have yet been supplied; empirical values remain unmeasured. Common Type B sources/PDFs, a complete GUM/JCGM 101 budget, global cross-frequency/exposure covariance matrices, degrees-of-freedom/effective coverage and independent physical validation remain pending.
- **IEC DQE repeat-study operations: IMPLEMENTED / PHYSICAL BLOCKS PENDING.** Added a Fisher-z precision-based independent-block planner with optional Bonferroni family-wise control; versioned strict JSON schema/loader; `oncoprecision plan-iec-dqe-repeat-study`; and `oncoprecision analyze-iec-dqe-repeat-study`. The manifest requires at least three distinct hashed STP calibration source acquisitions per block, a study-declared reference first-HVL and relative tolerance, and unique gap-free acquisition sequence indices 1–9 across two directional MTF and seven NPS/K_AD acquisitions. The analysis output records the exact manifest SHA-256. The planner's worked examples are 173 blocks for one primary condition × six pairs, and 514 for 14 axial curves × 128 frequency bins × six pairs at 95% family-wise confidence and target absolute correlation CI half-width 0.20; these are approximate precision-design examples, not universal recommendations or power calculations.
- **Image-level QC: PARTIAL.** Existing QC is preserved and now receives DICOM/image-level results. The current image profile reports histogram, observed range, constant image and potential code-value clipping. The integrated AIME route now emits a versioned QC ruleset (1.1.0) with stable rule IDs, informational/warning/hard-failure severity mapping, dimensions/encoding/frame/grayscale/intensity/clipping checks and per-file reasons. It is technical QC, not diagnostic quality assessment.
- **Research path: PARTIAL.** `oncoprecision intake` composes registry → manifest/intake → governance/rights gate → AIME → image profile → provenance → QC → structured output. Rights that are unknown, incomplete or prohibited retain the P1 manifest/registry record but ABSTAIN before AIME pixel decoding. The CLI persists dataset_manifest.json, governance_report.json, dataset_validation.json, pixel_representation_manifest.json, scanner_registry.json, per-study JSON dossiers, study_dossiers_manifest.json, research_output.json and the final intake_report.json. A file-level result records every file as NOT_ATTEMPTED, QUARANTINED, ABSTAINED, PROCESSED or PROCESSED_WITH_REVIEW, retaining hash-linked reasons when an individual decode fails. The final intake report is written last and acts as the completed-run marker. Existing inspect and ROI candidate remain available.

## Rebuild gates
| Gate | State | Exit criteria |
|---|---|---|
| R0 — clean foundation | PASS | Clean package, docs, tests and CI. |
| R1 — P1 intake/AIME | PARTIAL | Registry, content-hash manifest, pseudonymous hierarchy, explicit academic-rights gate, strict conventional 2D reader, non-destructive representations and CLI end-to-end JSON route implemented/tested synthetically. | External dataset rights/annotation review, institutional de-identification/privacy review, codec/transfer-syntax validation matrix, broader 2D IOD edge cases and physical image validation remain pending. |
| R2 — physics/scanner/image QC | PARTIAL | DICOM scanner/acquisition profile; equipment-QA evidence registry/evaluator; IAEA §4.2.10 uniformity, §4.2.9 response/noise, §4.2.11 For Processing slanted-edge MTF; single-/seven-level NPS; temporal precision; NNPS-based research DQE; IEC W_in/W_out DQE with first-order covariance and empirical complete-block Monte Carlo; prospective repeat-study sample-size planner; strict manifest schema/loader and CLI | Real independent repeat blocks and qualified-physicist review; traceable STP/HVL/spectrum/K_AD source measurement validation; fixed Type B probability models; full GUM/JCGM 101 coverage/effective degrees of freedom; full DQE(u,v), complete IEC 62220-1-2 conformity, multi-vendor/reproducibility and diagnostic image QC remain pending |
| R3 — ROI/anatomy | PROTOTYPE | Heuristic candidate only; expert masks and U-Net/nnU-Net comparison pending. |
| R4 — BCQE | PARTIAL | Classic FCM primitive only; adaptive variants, tissue mapping and validation pending. |
| R5 — NVCE/MLLE | NOT STARTED | Feature/calibration experiments and validated 2D measurements. |
| R6 — detection | PARTIAL | Three-family paired box-detector benchmark; exact dataset/split/AIME hashes; validation-only candidate/checkpoint/threshold selection; one shared sealed-test release; FROC, image/patient sensitivity and confidence calibration. Real cohort admission remains blocked. |
| R7 — malignancy | BLOCKED | Verified lesion/patient-linked histopathology references. |
| R8 — uncertainty/QC | PARTIAL | Basic QC aggregation and FCM entropy; complete OOD, ensemble, calibration and policy validation pending. |
| R9 — evaluation/generalization | PARTIAL | Metric primitives and split check; external cohort, confidence intervals and subgroup analysis pending. |
| R10 — research demo | PARTIAL | Intake/AIME structured JSON and DICOM-to-profile-to-ROI candidate; viewer/detector path pending. |
| R11 — hybrid deployment | NOT STARTED | Local inference, integration, security and regulatory requirements. |

## Implemented source components
- Dataset registry contracts and atomic JSON store; unknown licenses/permissions never default to allowed. AIME is blocked until an identified license, evidence reference, VALIDATED record and academic ALLOWED permission are all present.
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
- Dataset intake CLI and end-to-end JSON output; registry, manifest, governance and dataset-validation outputs persist separately. CLI integration tests verify both authorized image processing and rights-gate abstention without calling the AIME reader.

## Verification status

- **Latest P1/AIME source/test integration:** `f517e692de483b80b319541256407b5e0d1ba297`; P1/AIME remains as previously verified and unchanged by this Phase 3 repeat-study implementation.
- **Latest empirical IEC DQE repeat-study source/test head:** `93a1e1e2ed994e8b1c6f67541f8e1d22d75d779e`.
- **Empirical engine:** `src/oncoprecision/phantom/iec_empirical_uncertainty.py`; Type A covariance, STP slope/intercept diagnostics, zero-variance correlation handling and paired empirical Monte Carlo from complete independent blocks.
- **Repeat-study planner:** `src/oncoprecision/phantom/iec_uncertainty_design.py`; Fisher-z confidence-interval precision design with optional Bonferroni adjustment. It is not a power calculation.
- **Manifest/schema:** `src/oncoprecision/phantom/iec_empirical_uncertainty_io.py` and `schemas/iec-dqe-repeat-study.schema.json`; strict versioned JSON, duplicate-key/unknown-field rejection, exact manifest SHA-256.
- **Protocol:** `docs/qa/IEC_DQE_REPEATABILITY_PROTOCOL.md`; complete block/session procedure, STP/MTF/NPS/K_AD acquisition, HVL scope, randomized acquisition order, prospective sample-size examples, abstention conditions and interpretation boundaries.
- **Traceability gates:** at least three unique hashed STP calibration source acquisitions per block; measured first-HVL within a study-declared reference/tolerance; unique gap-free sequence indices 1–9 across two MTF and seven NPS/K_AD acquisitions.
- **CLI:** `oncoprecision plan-iec-dqe-repeat-study` and `oncoprecision analyze-iec-dqe-repeat-study`. The analysis result binds to the exact input manifest SHA-256 and the CLI summary contains no direct paths or measurement identifiers.
- **GitHub Actions push run:** [49011165260](https://github.com/angelitous/Oncoprecision/actions/runs/49011165260) — successful on source/test head `93a1e1e`.
- **GitHub Actions pull-request run:** [49011169932](https://github.com/angelitous/Oncoprecision/actions/runs/49011169932) — successful on the same source/test head.
- Ruff configured checks: **all passed** in both runs.
- Pytest: **374 passed** in both runs.
- Synthetic fixtures validate software contracts and arithmetic only. **No physical repeated mammography blocks have been supplied**, so no experimental correlation values, detector DQE accuracy or physical repeatability result is claimed.
- The empirical distribution is limited to observed Type A complete-block variability. Shared fixed Type B PDFs, effective degrees of freedom/coverage, complete GUM/JCGM 101 evaluation and physical independent reference comparison remain pending.
- The DQE output remains fourteen 1D axial curves (7 exposure levels × horizontal/vertical); no full DQE(u,v) surface, full IEC conformity or clinical/equipment acceptance is claimed.

## IEC DQE pilot capture package — engineering slice added 2026-12-12

- Added the pilot kit generator and CSV-to-manifest assembler in `iec_dqe_pilot_kit.py`.
- CLI: `create-iec-dqe-pilot-kit`, `assemble-iec-dqe-pilot-capture`, `preflight-iec-dqe-pilot`.
- Generates five pseudonymous block slots by default, 45 randomized acquisition positions (2 MTF + 7 NPS/K_AD per block), STP source hash rows, long-form MTF/NPS profiles, seven NPS/K_AD level rows per block, a 16-family Type B candidate inventory and a block decision log.
- The study owner must prospectively fill reference first HVL and tolerance; no dosimetry or Type B uncertainty values are synthesized.
- Assembler cross-checks actual acquisition log, planned randomization, artifact groups, block metadata, frequencies and NPS level links; it writes the strict schema-v1 manifest only after the existing strict loader accepts it.
- Block preflight retains each record as ACCEPT_FOR_PILOT, QUARANTINE or REJECT. Study status is READY_FOR_PILOT_ANALYSIS only if every submitted block is accepted, scope/provenance gates pass and at least five independent blocks are present.
- The pilot-specific CLI `analyze-iec-dqe-pilot-repeat-study` verifies the sidecar and reruns the block preflight immediately before estimation; a HOLD does not emit empirical DQE results.
- Added `iec_dqe_type_b_inventory.py` and CLI `build-iec-dqe-gum-budget-from-inventory`: only APPLICABLE/NO/APPROVED rows become Type B inputs; reviewed non-applicable and Type-A-only rows are retained as exclusions. UNASSESSED rows, invalid certificates, missing evidence, unsupported PDFs and duplicate dependence groups block the builder.
- Builder SHA-256-binds the approved inventory, empirical Type A result, Fisher-z design, repeat-study manifest and capture sidecar; it imports Type A covariance and nominal component means from the verified exposure × axis × frequency point. It never assigns PDFs, degrees of freedom or sensitivities automatically.
- The GUM Monte Carlo CLI now requires the inventory-provenance sidecar plus the original kit, repeat manifest, Type A result and design plan. It rechecks all hashes, study IDs, dependence-assessment reference and exact Type B source IDs before simulation; verification metadata is retained in the output artifact.
- Immediately before Monte Carlo, it also re-reads and re-evaluates the Type B inventory CSV and compares the full approved source records and reviewed exclusions with the GUM manifest; value/PDF drift is blocked even when source IDs remain unchanged.
- This is an exploratory feasibility workflow, not confirmatory evidence, device validation or IEC conformity. Failed blocks are retained and are never silently omitted.

## IEC DQE GUM/JCGM 101 budget — engineering slice added 2026-12-12

- Added the one-point GUM uncertainty engine and strict JSON loader, schema `schemas/iec-dqe-gum-budget.schema.json`, CLI `oncoprecision analyze-iec-dqe-gum-budget`, focused tests, protocol and ADR-0016.
- The budget combines Type A repeat-block relative covariance with a declared Type B inventory. Supported zero-centred Type B PDFs: normal, rectangular, symmetric triangular and U-shaped (arcsine).
- A common calibration source affecting several DQE inputs is represented by one four-component relative-influence vector. Unmodelled Type A/Type B or Type B inter-source correlations cause abstention.
- Type A/Type B and Type B inter-source independence declarations require a dependence-assessment evidence reference; Type B sources require a non-empty note documenting the assigned PDF and uncertainty evaluation.
- The estimand is explicit: SINGLE_BLOCK or MEAN_OF_INDEPENDENT_BLOCKS; covariance is divided by n only for the mean.
- The CLI requires the exact empirical Type A result JSON; it verifies SHA-256, component order, independent block count, and unique selection by exposure × axis × frequency, then cross-checks any covariance copy against the selected bin.
- The empirical Type A bin now exports its four component means alongside covariance. The GUM loader imports both from the same hash-linked bin; manually copied nominal MTF/SNR²/K_AD/NPS values are optional and are rejected if they disagree.
- The CLI also requires the SHA-256-linked Fisher-z study design. `PILOT` results are marked `PILOT_ONLY`; `CONFIRMATORY` analyses abstain below the predeclared block target. Design plan, empirical Type A result and GUM manifest must share the same study ID.
- Reports first-order GUM covariance, Welch–Satterthwaite effective degrees of freedom, expanded uncertainty and an exact-equation Monte Carlo equal-tail interval for the declared coverage probability.
- The initial Monte Carlo model uses a multivariate-normal Type A input PDF and independent explicit Type B marginals. It does not yet propagate covariance-estimation uncertainty, empirical Type A tails or cross-frequency/exposure covariance.
- Successful calculations remain REVIEW_REQUIRED. Physical source-model review and detector validation are not claimed. This does not unlock DQE(u,v).
- Metrology references include JCGM 100:2008/Amd.1:2026 and GUMsuite:2026 as listed by the BIPM.

## Master validation matrix — full-platform release control added 2026-12-12

- Added a machine-readable registry of 25 modules at `docs/validation/master_validation_matrix.json` and detailed reference `docs/validation/MASTER_VALIDATION_MATRIX.md`.
- Added `schemas/master-validation-matrix.schema.json`, strict loader/evaluator `src/oncoprecision/validation/matrix.py` and CLI `oncoprecision validate-master-validation-matrix`.
- The validator checks stable module IDs, allowed states, state consistency, required fields, safe repository-relative evidence paths and full-package readiness.
- Current disposition is deliberately `NOT_READY_FOR_INCAN_VALIDATION`: modules remain partial, specified, not implemented or blocked; none is declared reference-benchmarked.
- The release gate requires every required module to be implemented, independently reference-benchmarked, supported by repository evidence and without open scope gaps. INCAN external validation follows this gate; it is not a substitute for development.
- Malignancy classification remains blocked until an approved lesion/patient-linked histopathology cohort exists. Clinical use remains unauthorized.
- Last verified CI before this matrix change: commit `38356bbeb1d7e5054f66b36742eace70dda6ca75`, 417 tests passed and Ruff passed. The matrix validator still requires CI on the new commit.

## Immediate next implementation
1. Expand standards-backed DICOM fixtures for compressed Pixel Data transfer syntaxes/codecs (JPEG, JPEG-LS, JPEG 2000 and RLE where needed), malformed file-meta and pixel metadata, LUT edge cases, odd-length/padding behavior and decoder availability. Current native/dataset-level syntax fixtures cover Implicit VR LE, Explicit VR LE and Deflated Explicit VR LE. Keep retired Explicit VR Big Endian outside the baseline unless a legacy interoperability requirement is approved.
2. Verify Mammo-MX source/version/license and annotation/patient-linkage semantics before cohort import or model training.
3. Complete institutional privacy review, including private tags, pixel-burned text, overlays, presentation objects and associated documents.
4. Validate uniformity, response/noise, MTF, NPS, seven-level NPS, NNPS-based research DQE and IEC W_in/W_out DQE against physical acquisitions and independent qualified-physicist reference outputs. Include STP inverse-response, spectrum/SNR_in², first-HVL, orthogonal MTF, detector-plane K_AD, geometry correction and dose-traceability evidence.
5. Run an authorized physical pilot using `docs/qa/IEC_DQE_REPEATABILITY_PROTOCOL.md`; preserve complete independent sessions, three-or-more hashed STP calibration source acquisitions, measured HVL/K_AD/kerma evidence and randomized acquisition-order indices. Use `oncoprecision plan-iec-dqe-repeat-study` to prespecify the correlation-precision family and sample size before confirmatory acquisition, then analyze the signed/pseudonymized manifest with `oncoprecision analyze-iec-dqe-repeat-study`. Five blocks is only the algebraic minimum, not a study-size recommendation. After physical Type A covariance is available, quantify fixed common Type B PDFs, effective coverage/degrees of freedom and the complete GUM/JCGM 101 model.
6. Extend the IEC DQE output from the current fourteen horizontal/vertical axial cuts to a defensible full two-dimensional DQE(u,v) implementation only after the required 2D presampling MTF and 2D NPS treatment is specified and validated.
7. Keep the NNPS-based research DQE clearly labeled as a distinct research formulation. Neither DQE path may drive clinical, regulatory or equipment acceptance decisions until independently validated and authorized.
8. Implement manufacturer-documented CR normalization/response handling only after a concrete equipment manual and reference acquisition are available; expand multi-vendor and transfer-syntax coverage in parallel.

## Data and safety
- Never commit DICOM, patient CSVs, original identifiers/UIDs, identity keys, clinical reports or private data.
- BI-RADS is radiological assessment, not histopathology.
- Missing annotations are unknown, not negative.
- ROI is never the sole hard filter for lesion analysis.
- Preserve decoded source pixels and record every derived representation.
- No training/tuning on held-out test data.
- Synthetic fixtures test software behavior, not clinical efficacy.


## MVP 0.1 — executable build specification

The full phase-by-phase MVP is governed by:
- `docs/product/MVP_0_1_BUILD_SPEC.md`
- `docs/product/MVP_PHASE_INSTRUCTIONS_P0_P5.md`
- `docs/product/MVP_PHASE_INSTRUCTIONS_P6_P10.md`
- `docs/product/MVP_PHASE_INSTRUCTIONS_P11_P15.md`
- `docs/product/MVP_EXECUTION_BACKLOG.md`

MVP 0.1 is a retrospective research platform for conventional 2D FFDM, not a clinical product. It combines a patient-image path and an independent phantom/equipment-QA path. The equipment/physics branch contains significant existing code (uniformity, response/noise, repeatability, MTF, NPS/NNPS, two DQE formulations, empirical Type A, GUM and pilot capture tooling); work must integrate and validate that code, not rewrite it. Physical validation and physicist review remain outstanding.

The release is staged as MVP-0A (data/acquisition), MVP-0B (anatomy/composition), MVP-0C (detection), MVP-0D (integrated research MVP) and MVP-0E (physical assurance evidence). Malignancy remains conditional on lesion/patient-linked histopathology. Each phase PR must update source, tests, validation matrix, master map and this state.


## MVP 0.1 specification and CI evidence — 2026-12-12

The MVP build contract and phase instructions are committed under `docs/product/`:
- `MVP_0_1_BUILD_SPEC.md`
- `MVP_PHASE_INSTRUCTIONS_P0_P5.md`
- `MVP_PHASE_INSTRUCTIONS_P6_P10.md`
- `MVP_PHASE_INSTRUCTIONS_P11_P15.md`
- `MVP_EXECUTION_BACKLOG.md`

The specification preserves existing intake/AIME and mammography metrology implementations, separates patient-image QC from phantom/equipment QA, and defines detection and malignancy as distinct tasks. It defines staged release tiers MVP-0A through MVP-0E.

**CI on MVP specification commit** `693983fcf8df8f253d60d9f1d9cc3b00a7f90c4c`:
- editable install: PASS;
- Ruff correctness checks: PASS;
- pytest: **425 passed**;
- GitHub Actions PR run: [49021094316](https://github.com/angelitous/Oncoprecision/actions/runs/49021094316).

This is repository/software verification only. It is not evidence of detector performance, physical DQE accuracy, external generalization or clinical validity.


## MVP 0.1 integrated development system — 2026-12-12

- Compared the MVP Build Specification, all P0–P15 phase instructions, execution backlog, architecture map, development protocol and validation matrix against the actual repository code/tests.
- Confirmed partial engineering exists for intake/governance, AIME, scanner characterization, phantom/equipment QA, uniformity, response/noise, MTF, NPS, two DQE routes, Type A/Type B/GUM uncertainty, ROI candidates, FCM, QC aggregation and evaluation primitives.
- Confirmed no complete MVP yet: ROI is a heuristic prototype; BCQE is an FCM primitive; NVCE/MLLE, full-field detector training, the local viewer, end-to-end evaluation runner and local institutional runtime remain incomplete; malignancy is blocked without eligible lesion-linked histopathology.
- Added cumulative MVP-0A–MVP-0E release tiers to the machine-readable matrix and target-tier evaluation to the CLI. FULL_PLATFORM remains a separate broader future gate. Dataset-recovery connectors are outside MVP 0.1 because controlled local-folder intake is the first boundary.
- MVP-0D permits malignancy to remain BLOCKED only when a dossier explicitly reports NOT_AVAILABLE with reason NO_VALID_LESION_LINKED_HISTOPATHOLOGY_REFERENCE; it must never default to BENIGN or NEGATIVE.
- Added mandatory full-diff review, regression tests, static/type/security analysis, dependency audit, branch-coverage reporting, package smoke tests and PR traceability controls.
- The expanded CI workflow is pending verification on its new commit. The baseline at commit 49549ef5d1de78ce59391eb93f18df0c6c277b4e passed the previous Ruff/pytest workflow with 425 tests. Do not claim the expanded checks pass until their own workflow run is green.
- Actual phantom acquisitions, calibration-certificate authenticity, dosimeter traceability and qualified physicist concordance remain separate external physical-validation evidence.


## Ruff bug-pattern fixes and defensive matrix validation — 2026-12-12

- The expanded Ruff gate initially flagged a repository-wide inherited import-order backlog plus unused loop bindings and adjacent-pair `zip` calls without explicit length semantics.
- Import-order-only I001 findings were excluded from the global gate to avoid unrelated mass formatting; unused imports remain covered by Ruff F rules.
- Fixed FCM iteration-count binding, removed unused MTF/repeat-block loop bindings, and declared `strict=False` for intentionally unequal adjacent-pair iterables.
- Hardened master-matrix parsing against non-object release tiers, conditional policies and malformed out-of-scope entries; added regression tests.
- Registered the matrix schema/loader tests against the Research Operating System row and incremented the matrix version to 1.0.1.
- Full CI after these fixes remains pending; no new static-analysis, type-check, security, coverage or package-build result is claimed until the new workflow run finishes.


## Mypy target adjustment — 2026-12-12

- Ruff bug-pattern checks and production pip-audit passed in the expanded CI. Mypy initially stopped in the installed NumPy 2.5 type stubs because the project configured Python 3.11 parsing while CI installs Python 3.12.
- Updated Mypy target to Python 3.12, matching the actual CI runtime; the package requirement remains Python >=3.11.
- Added ADR-0019. Python 3.11 runtime/install testing is still a separate gap and is not claimed as verified by the current Python 3.12 workflow.
- Re-run of CI is pending.


## Incremental static typing scope — 2026-12-12

- Ruff correctness/bug-pattern checks pass after the first fixes; production dependency audit also passed.
- A broad Mypy check reported 184 existing typing findings across 17 modules. The findings include legacy CLI variable reuse and DQE/NPS provenance types; they are not assumed to be runtime defects, and no global suppression was added.
- Mypy is now an enforced incremental gate for the validation-matrix module and PR change-contract checker only. Broader package typing remains explicit technical debt, to be reduced module-by-module with contract and regression work (ADR-0020).
- The package metadata still declares Python >=3.11; current CI uses Python 3.12. A dedicated 3.11 runtime/install job remains unimplemented.
- Expanded CI verified on commit `997e48e38c0c5b94097937ef479b6e5bd055dbf2`: Push run [49023095106](https://github.com/angelitous/Oncoprecision/actions/runs/49023095106) and PR run [49023099499](https://github.com/angelitous/Oncoprecision/actions/runs/49023099499) both succeeded.
- Verified checks: Ruff correctness/bug-patterns PASS; incremental Mypy target PASS (matrix validator + PR contract only); Bandit PASS; production `pip-audit` PASS; compileall PASS; pytest **437 passed**; branch coverage **81%**; source/wheel build PASS; clean wheel install and CLI help smoke PASS; PR change-contract job PASS.
- Mypy coverage is intentionally incremental: a broad pre-scope run found 184 existing typing findings in 17 legacy modules. They are recorded as technical debt, not silently suppressed or reclassified as runtime defects. Python 3.11 runtime is not verified by this Python 3.12 CI workflow.
- Branch-protection settings were not readable through the connected GitHub API (permission-limited); required-check enforcement in repository settings remains to be configured/verified by the repository owner.
- PR #4 remains open/Draft and is not merged. CI success is engineering evidence only, not physical DQE validation, detector performance, clinical validity, IEC conformity or equipment acceptance.

## MVP-0A integration increment — 2026-12-12

Implementation boundary: the existing P0–P4 modules were integrated; no parallel intake/AIME architecture was created.

- Governance contract: dataset admission now has the explicit ACCEPTED / REJECTED / REQUIRES_REVIEW states. The research-use gate requires a validated record, known license and reference, explicit rights holder and use scope, redistribution/research restrictions, authorization date and evidence reference, responsible intake party, resolved consent and ethics states, and a verified-for-research or synthetic-no-patient-data status. Missing evidence remains review-required. A declared rejection is rejected. The application does not authenticate an external document or certify ethics approval.
- File-level processing trace: every unique content hash now has an explicit outcome. A failure in AIME keeps its source hash, stable reason code and pseudonymous patient/study/series/instance links; it does not prevent another file from processing. Identical binary files remain one content object with a duplicate count; distinct DICOM instances remain separate.
- Study dossier: the pipeline groups files by the HMAC-pseudonymized patient/study pair. Files without a study identifier receive an isolated UNLINKED_INSTANCE dossier and are never merged on an absent key. A dossier binds source hashes, admission state, image representations, pixel hashes, scanner-profile references, QC and processing decisions. Dossier hashes exclude only the generation timestamp.
- Scanner registry: per-image DICOM-declared facts are aggregated into class profiles. A class profile remains explicitly different from a unique physical device identity; physical QA is not inferred.
- Technical QC: ruleset 1.1.0 records stable rule IDs, version and severity. Dimension mismatch, unsupported pixel encoding, unsupported grayscale layout, invalid frame count, empty/non-finite data and invalid spacing can hard-fail; code-value boundary occupancy is only a warning, not an artifact or diagnostic-quality claim.
- CLI completion: the local intake command writes per-study dossier artifacts and a final intake_report.json after the other outputs. If that final report is absent, a run must not be treated as completed.
- Validation boundary: these changes are software contracts and synthetic-fixture behavior only. P1/AIME, scanner characterization, image QC and orchestration remain PARTIAL; the MVP-0A tier is not release-ready. Dataset-specific legal/ethical authorization, institutional privacy review, approved real-cohort testing, codec coverage beyond the tested baseline, independent technical references and benchmark evidence remain pending.

## Research Operating System P0 — first executable vertical slice — 2026-12-12

- Added src/oncoprecision/research_os.py with strict standard-library validation for evidence registries, pathway records and research protocols.
- Added oncoprecision research validate-workspace to validate all three records and cross-reference them against the master validation matrix.
- The validator rejects duplicate JSON keys, non-finite values, missing/unknown fields, unresolved evidence IDs, path traversal, missing internal evidence files, matrix/path mismatches and protocol/pathway mismatches.
- Research-cohort protocols require patient-level grouping, patient-grouped train/validation/sealed-test partitions and no test access before freeze. Synthetic software fixtures and phantom blocks use distinct non-patient policies.
- Preregistered/frozen protocols require a deterministic content hash and freeze-record reference.
- Seeded one controlled dataset-intake pathway with three internal repository evidence records and a DRAFT synthetic software protocol. These records do not claim external legal, institutional, scientific or clinical validation.
- Added ADR-0022. No runtime dependency was added.
- Added 11 Research OS tests covering valid workspace, unknown evidence, matrix traceability, path traversal, patient split policy, protocol hash integrity, duplicate JSON keys, CLI reporting and strict fields.
- P0 remains PARTIAL. Other endpoint pathways, external source auditing, experiment registry and signed preregistration remain unimplemented.


### P0 engineering verification — 2026-12-12

- GitHub Actions push run [49030567990](https://github.com/angelitous/Oncoprecision/actions/runs/49030567990) passed on code/test head 9506a15b9bc715411dd8c88d578508bda22deda6.
- GitHub Actions PR run [49030572501](https://github.com/angelitous/Oncoprecision/actions/runs/49030572501) passed on the same head.
- Full suite: **456 passed**; branch coverage **82%**.
- Ruff, incremental Mypy, Bandit, compileall, production pip-audit, source/wheel build, clean wheel installation and CLI smoke test passed.
- PR change-traceability contract passed.
- This verifies repository software contracts only. P0 remains PARTIAL / UNIT_AND_SYNTHETIC_TESTED; MVP-0A and the overall platform are not declared release-ready.


## P0 research catalog and experiment governance — 2026-12-12

- Added machine-readable pathways/protocols for ROI, BCQE, full-field detection, histopathology-linked malignancy and physics/equipment QA. Existing dataset intake/governance remains the sixth catalog entry.
- Reference standards are task-specific: adjudicated masks; reader density categories versus pixel masks/phantom calibration; radiologist localization; lesion-linked histopathology; traceable physical measurements. ROI cannot suppress full-field candidates; missing labels do not become negatives; BI-RADS is not pathology.
- Malignancy remains BLOCKED until a rights-approved lesion-to-patient-to-specimen mapping cohort is verified. Mammo-MX biopsy subset and VinDr-Mammo radiologist-only/no-pathology reference are explicit.
- Added source-audit ledger for CLAIM 2024/2026, STARD-AI, DICOM PS3.4 2026e, IAEA HHS 47, IEC 62220-1-2, JCGM 100/101/102, Mammo-MX, VinDr-Mammo/PhysioNet DUA, CBIS-DDSM and relevant ROI/VBD method literature.
- Browser-reviewed seed records have null raw-byte hashes; controlled retrieval can hash exact metadata response bytes without downloading PDF, DICOM, images or datasets.
- Added protocol freeze snapshots/receipts and SQLite experiment registry binding protocol/data/split/config/preprocessing/code/environment/seeds/endpoints/reference/statistical-plan hashes. Run events are append-only and hash-chained.
- P0 remains PARTIAL. No ROI masks, BCQE segmentation cohort, detection model, pathology-linked malignancy cohort or physical phantom results are claimed. Freeze receipts are unsigned and SQLite is not WORM.


## P0 integrated Research OS — verification and remaining evidence gates — 2026-12-12

- Six machine-readable pathway/protocol pairs are now catalogued: controlled intake/governance, ROI anatomy, BCQE composition, full-field detection, histopathology-linked malignancy and physics/equipment QA. Each specifies its own measurand/reference standard, population, endpoint, split unit, stop conditions and limitations.
- Master validation matrix is v1.0.4. Source evidence registry contains 19 records (3 internal implementation/test/policy records plus 16 external source records); the source-audit registry links all 16 external records to their canonical reference, identifier/version, review depth, rights state and claim scope.
- Seed source entries are explicitly marked BROWSER_REVIEWED_NO_RAW_HASH with null response-byte digest because exact publisher response bytes were not retained. The controlled retriever hashes future bounded metadata responses; it does not download PDFs, DICOM, images or datasets.
- Research CLI includes validate-catalog, retrieve-source and freeze-protocol. Experiment CLI includes register/start/record-artifact/record-deviation/finish/verify. Experiment manifests bind frozen protocol, dataset/split/audit, preprocessing/config, code commit/tree, environment, seeds, endpoints, reference standard and statistical-plan hashes.
- Run events are application-level append-only with sequence/previous-hash links and state/schema validation. A privileged actor can still rewrite the database/schema; this is tamper-evident local SQLite, not WORM storage or cryptographic signing.
- Protocol freezing creates a new snapshot and receipt without modifying the DRAFT. PREREGISTERED requires a supplied HTTPS/DOI registration reference. Receipts are unsigned; trusted timestamps and external signatures are not implemented.
- **GitHub Actions push:** [49034186756](https://github.com/angelitous/Oncoprecision/actions/runs/49034186756) — PASS on code/test head `be5931a80d6ec6941983bd52b8b7d4f65761ddb7`.
- **GitHub Actions PR:** [49034190897](https://github.com/angelitous/Oncoprecision/actions/runs/49034190897) — PASS on the same code/test head.
- Full test suite: **475 passed**; branch coverage: **81%**.
- Ruff, incremental Mypy, Bandit, compileall, production dependency pip-audit, source/wheel build, clean wheel install and CLI smoke: PASS.
- PR traceability check: PASS.
- P0 remains **PARTIAL / UNIT_AND_SYNTHETIC_TESTED**. No external reader masks, BCQE pixel-reference cohort, detector benchmark, pathology-linked malignancy cohort or physical phantom measurements are claimed. Malignancy remains BLOCKED pending lesion-to-specimen pathology linkage.

## MVP-0A.1 — Run Integrity & Reproducibility Assurance — 2026-12-13

- Architecture baseline was confirmed at branch head `7c530a3ea634c46369415c7db6b587f8d7b528d0`: the single existing flow remains local intake → fail-closed governance → AIME → scanner characterization → image technical QC → study dossiers → pixel artifact persistence → final intake report. No second ingestion or processing path was introduced.
- The new verifier consumes only persisted artifacts; it does not call DICOM readers or rerun pipeline stages. The new CLI subcommand is `oncoprecision intake verify-run`, with optional `--source-dir`.
- The run-integrity sidecar binds canonical JSON content and exact NPY file bytes; NPY arrays are independently loaded with `allow_pickle=False` and checked against dtype, shape and the existing dtype/shape/contiguous-pixel digest convention. The final report binds the sidecar hash and remains the last completion marker.
- Unit/integration/adversarial/admission/determinism tests are integrated. Latest full-suite evidence on the code-equivalent tree: **504 passed**, global branch coverage **80%**, verifier module coverage **75%**. Push workflow [49162098352](https://github.com/angelitous/Oncoprecision/actions/runs/49162098352) and PR workflow [49162105707](https://github.com/angelitous/Oncoprecision/actions/runs/49162105707) both completed successfully; PR change-contract, Ruff, incremental Mypy, Bandit, `compileall`, `pip-audit`, source/wheel build and clean wheel-install CLI smoke passed.
- The run-integrity sidecar is unsigned local evidence, not a digital signature, trusted timestamp or WORM control. A privileged actor able to rewrite every artifact can recompute all hashes. Pixel hashes do not establish de-identification; technical QC is not diagnostic quality.
- **Software status:** MVP-0A.1 run-integrity implementation and synthetic software verification are complete for the supported schema-1.0 artifact contract. The matrix remains `PARTIAL` / `UNIT_AND_SYNTHETIC_TESTED`; passing CI is not release authorization.
- **Release boundary:** no real cohort, institutional data rights, privacy approval, independent DICOM decoder comparison, codec expansion, physical equipment QA, clinical or regulatory validation is claimed. MVP-0A remains not release-ready for external research or clinical use. The local sidecar is unsigned and mutable; whole-run privileged rewrites can recompute hashes.

## MVP-0B.1 — Evidence-bound experiment bundle registration — 2026-12-13

- Added `src/oncoprecision/experiments/bundle.py`: strict pre-registration validator over a completed intake run with source inventory MATCH, frozen/preregistered protocol and receipt, READY_FOR_IMPLEMENTATION pathway, evidence/source-audit registry, master matrix, endpoint contract, supplied split manifest and recomputed split audit, preprocessing/config/statistical-plan hashes, current Git commit/tree and runtime environment.
- Added `experiment audit-split`, `experiment validate-bundle` and `experiment register-verified`. The validator does not create/reassign splits, train models, retrieve DICOM or infer missing labels.
- The Registry's `register_verified()` reruns bundle validation itself immediately before inserting the immutable experiment manifest and first hash-chained `BUNDLE_VERIFIED` event. `RUN_STARTED` is allowed only after that receipt; generic `record_event()` cannot forge `BUNDLE_VERIFIED`. CLI metadata-only `experiment register` is disabled. The library's lower-level metadata-only `register()` remains for compatibility but cannot create a runnable or PASS-verified experiment.
- Supported bundle scopes in this cut: `SYNTHETIC_SOFTWARE_FIXTURES` (hashed test-case groups, explicitly not a clinical test set) and `RESEARCH_COHORT` (patient-pseudonym grouping, exact group coverage, non-empty TRAIN/VALIDATION/TEST partitions). `PHANTOM_MEASUREMENTS` is deliberately rejected pending a separate independent-acquisition-block contract. Malignancy remains BLOCKED.
- **GitHub Actions push:** [49166545347](https://github.com/angelitous/Oncoprecision/actions/runs/49166545347) — PASS on code/test head `b1c9cc87410fa73534038b98a538566d3af2e2bd`.
- **GitHub Actions PR:** [49166549999](https://github.com/angelitous/Oncoprecision/actions/runs/49166549999) — PASS on the same code/test head, including PR traceability contract.
- Full suite: **518 passed**; global branch coverage **80%**; `experiments/bundle.py` coverage **71%**; intake verifier coverage **75%**. Ruff, incremental Mypy, Bandit, `compileall`, production dependency `pip-audit`, source/wheel build and clean wheel-install CLI smoke: PASS.
- **Evidence boundary:** all new bundle integration tests use synthetic fixtures. No real research cohort, patient data, DUA/rights documents, external reader-reference masks, pathology linkage, physical acquisitions, model training or PACS connection was used or validated. The dataset release/version remains operator-declared because intake currently records dataset identity/content hashes but not an independently audited external release identifier.
- **Security and scientific limitations:** freeze receipts and SQLite are unsigned and not WORM; a privileged actor able to rewrite all local files/database can recompute hashes. The validator proves local content/reference consistency, not authenticity of rights/ethics documents, patient identity truth, label/reference truth, clinical validity, metrological traceability or regulatory conformity.
- **Research OS status:** remains `PARTIAL` / `UNIT_AND_SYNTHETIC_TESTED`. The implementation supplies the reproducibility/registration gate, not the missing scientific datasets or task-specific reference standards. ROI, BCQE, Detection and Physics/QA retain their independent evidence gaps; Malignancy remains BLOCKED until audited lesion-to-specimen histopathology linkage exists.


## MVP-0B.2 — verified experiment execution and result evidence (2026-12-13)

**Implementation status: PARTIAL; CI validated on code head `a6920415f9db34341bcd4dad62ccb30b8d341382` (2026-12-13).** The work extends the MVP-0B.1 evidence-bound bundle admission; it does not replace it or implement a scientific pathway runner.

- Added src/oncoprecision/experiments/execution.py with result-report schema 1.0, deterministic execution-context receipt, endpoint inventory/reference-standard checks, explicit evaluability/limitations, path/symlink guardrails and independent SHA-256/byte-size recomputation for every result artifact.
- start_verified_run() revalidates the registered bundle immediately before run start and binds the run ID, runner/host class, manifest/bundle, runtime, random seeds and start timestamp to the RUN_STARTED event. The generic event API rejects a full verified RUN_STARTED receipt, and registry verification recomputes its canonical execution-context hash. Legacy metadata-only RUN_STARTED remains verifiable for compatibility but cannot be used to register results.
- record_verified_results() refuses legacy metadata-only starts, validates the strict result report and local artifact bytes, then appends result ARTIFACT_RECORDED events, RESULTS_RECORDED and RUN_COMPLETED in one SQLite transaction. Generic event recording cannot forge RESULTS_RECORDED or successful RUN_COMPLETED.
- A successful result requires the primary endpoint to be ESTIMATED, every endpoint to exactly match the frozen endpoint inventory and reference-standard ID, and all artifact paths/hashes/byte sizes to verify. Secondary endpoints may be NOT_EVALUABLE only with explicit endpoint/run limitations and COMPLETE_WITH_LIMITATIONS status.
- verify_result_evidence() and CLI experiment verify-results reopen the result report and artifacts after registration to detect file drift. experiment verify remains a registry/database/event-chain check; it does not reopen external artifact paths.
- Added CLI commands experiment start-verified, experiment record-results and experiment verify-results. The legacy start event remains for compatibility but cannot register result evidence. finish no longer accepts RUN_COMPLETED; successful completion goes exclusively through verified results.
- Added tests/test_experiment_execution.py for synthetic success, limited secondary endpoint, reference-standard mismatch, primary-endpoint abstention, exact endpoint inventory, context drift, artifact hash drift, unsafe paths, sensitive keys, legacy-run refusal, runner metadata constraints, event-forgery prevention and post-registration byte drift.
- Added docs/research/EXPERIMENT_EXECUTION_CONTRACT.md and ADR-0026; updated the experiment registry guide, README, master architecture map and machine-readable validation matrix to v1.0.8.

**Scientific and implementation boundaries:**
- The contract is an evidence/lifecycle control plane. It does not execute model training/inference, image processing, expert-reader adjudication, physical acquisition or task-specific statistical analyses. A pathway-specific runner must supply the report and files.
- Tests are synthetic software fixtures, not a research cohort, independent reference benchmark, physical metrology experiment or performance result.
- No clinical performance, detector accuracy, pathology validity, physical QA acceptance or generalization claim is made. Malignancy remains BLOCKED without audited lesion-to-specimen histopathology correspondence.
- A single immutable experiment identity admits one run in this increment; repeat execution requires a new experiment identity. Multi-run replication and orchestration are future extensions.
- Result files remain in local storage and SQLite stores their hashes/metadata rather than copies. The local event chain and hash receipts are unsigned and not WORM.

**Verification (code head `a6920415f9db34341bcd4dad62ccb30b8d341382`):**
- Push CI: run `49169483884` — passed. PR CI: run `49169489230` — passed.
- Full suite: **532 passed** in 30.49 s; global branch coverage **80%**; `experiments/execution.py` branch coverage **76%**.
- Ruff, incremental Mypy, Bandit, compileall, MVP-0A tier evaluation command, full tests, source/wheel builds and clean wheel install/CLI smoke passed.
- Production dependency vulnerability audit (pip-audit) passed on push and PR.
- PR traceability contract passed; all workflow jobs completed successfully.

The bundle is revalidated immediately before RUN_STARTED, but the local source filesystem is not locked for the duration of a run. A pathway runner must execute against the exact immutable/captured input snapshot and preserve sufficient provenance to demonstrate which input bytes it actually consumed.


## MVP-0B.3 — deterministic synthetic pathway execution adapter (2026-12-13)

**Implementation status: PARTIAL; CI validated on code/test head `c97055da8276f8941a7e127053dd94eb0c0d74c8` (2026-12-13).** This increment supplies the first concrete, allowlisted adapter for the Research OS execution contract. It does not add a scientific image-analysis algorithm or a clinical runner.

- Added src/oncoprecision/experiments/pathway_runner.py. It prepares an experiment only after complete bundle validation, resolves the config_path using the bundle's safe repository-relative path rules, and requires the exact runner ID/version and assertion inventory frozen by the config SHA-256.
- The initial allowlisted runner is synthetic-contract-assertions-v1 (version 1.0) and is limited to pathway dataset-intake-governance with data scope SYNTHETIC_SOFTWARE_FIXTURES.
- The runner evaluates five deterministic assertions: bundle/manifest binding, config/seed binding, recomputed split-audit reconciliation, endpoint/reference-standard binding and current intake/source verification. It reloads the hash-bound config at execution time and rejects mutation of runner ID/version/assertions in the prepared in-memory plan.
- Every endpoint receives a fraction of passing configured assertions. The result artifact stores the detailed assertion IDs, check IDs, expected/observed values and PASS/FAIL states. These fractions are software-contract outputs, not diagnostic or physical metrics.
- The runner writes runner-summary.json with stable, path-free content plus result-report.json compatible with MVP-0B.2. The summary bytes are deterministic for identical frozen inputs and assertion outcomes; result-report timestamps remain run-specific. The random-seed mapping is bound and recorded but not consumed because this runner is non-stochastic.
- Added CLI experiment run-pathway, which performs preflight, creates or reuses the BUNDLE_VERIFIED receipt through idempotent register_verified(), verifies a new safe run-root path, calls start_verified_run(), executes the runner, records verified results and calls verify_result_evidence() in one command. Assertion failures are retained as evidence and return a non-zero CLI code.
- Existing run directories are not overwritten; symlinked existing parent components are rejected; run roots cannot overlap the verified intake/source directories; and the optional CLI JSON summary must be a new path outside the run root. Unsupported runner IDs, versions and check IDs fail closed; no arbitrary imports, eval or shell commands are executed from configuration.
- Added tests/test_pathway_runner.py for end-to-end registry lifecycle, deterministic summary bytes, context mismatch, bundle/config drift, existing output preservation, symlink-parent rejection, the integrated CLI workflow and sanitized RUN_FAILED closure after a post-start runner exception.
- Added docs/research/PATHWAY_EXECUTION_ADAPTER_CONTRACT.md and ADR-0027; updated the execution contract, README, architecture map, backlog and validation matrix (1.0.9).

**Scientific and security boundaries:**
- This is an executable software integration reference, not a model trainer or image-analysis pathway. It does not process diagnostic mammograms or generate ROI, BCQE, Detection, Malignancy, QC, MTF/NPS/DQE or physical phantom endpoints.
- The initial assertions recheck provenance and software invariants already declared by the synthetic contract. Passing them is not independent scientific validation and their fractions are not sensitivity, specificity, Dice, FROC or other biomedical performance.
- No real patient cohort, reader annotation, pathology reference, scanner acquisition, phantom result or independent physical measurement is consumed or produced.
- Source/intake/config inputs are revalidated before execution output generation, but the filesystem is not snapshotted or locked for the complete process. A future cohort/physical adapter must capture immutable inputs and bind the exact consumed byte inventory.
- The registry and hashes remain local, unsigned and non-WORM. Malignancy remains BLOCKED pending lesion-to-specimen pathology linkage.

**Verification (code/test head `c97055da8276f8941a7e127053dd94eb0c0d74c8`):**
- Push CI: run `49194432311` — passed. PR CI: run `49194436882` — passed.
- Full suite: **547 passed** in 20.61 s; global branch coverage **80%**; `experiments/pathway_runner.py` branch coverage **83%**.
- MVP-0A tier evaluation command, Ruff, incremental Mypy, Bandit, compileall, full tests, source/wheel builds and clean wheel install/CLI smoke passed.
- Production dependency vulnerability audit (pip-audit) passed on push and PR; PR traceability contract passed.
- The CLI run-pathway integration covers fresh registry admission, verified run start, synthetic assertion execution, atomic result recording, post-registration artifact re-verification, and sanitized RUN_FAILED closure when the runner raises after start.

The runner has no clinical/physical endpoint and does not lock filesystem inputs as an immutable snapshot for the entire execution. These remain explicit limitations and future work.


## E0.16 — immutable run input snapshot (2026-12-13)

**Implementation status: IMPLEMENTED AND CI-VERIFIED on final PR HEAD `256eeb0f8d695bcd10f125c38cd8126f53aa9a13` (2026-12-13 local date).** This increment closes the MVP-0B.3 limitation that the run adapter revalidated live files but did not preserve the exact input bytes for the duration of execution.

- Added `src/oncoprecision/experiments/input_snapshot.py`. It captures all repository files referenced by the validated experiment bundle, plus the complete verified intake-run and source-directory inventories.
- Every captured regular file is hashed while copying; the source stream is read twice and file identity/size/timestamps are checked around the reads. Symlinks and non-regular files fail closed. The default total capture limit is 2 GiB (`--snapshot-max-bytes` can set a lower or higher explicit limit); the file-count ceiling is 100,000.
- A local content-addressed blob store deduplicates identical bytes. A separate workspace preserves the relative structure needed by the existing validator and adapter. The canonical snapshot manifest is path-minimized: opaque input IDs, scope, SHA-256, byte size and aggregate metadata; original paths are not written into the manifest or registry.
- The integrated `experiment run-pathway` now creates `run-root/input-snapshot` before `RUN_STARTED`, independently compares the captured inventory with the still-live inputs, rebinds the adapter to the snapshot workspace, and starts the registry event with `input_snapshot_sha256` included in the execution-context digest.
- The runner reads manifest, bundle/config, split, source and intake artifacts from the snapshot workspace. It re-verifies the snapshot around execution and output generation. The result report includes the snapshot hash and records `input-snapshot/manifest.json` as a verified result artifact. `record_verified_results()` and `verify_result_evidence()` re-open and re-hash the complete snapshot blob/workspace inventory before accepting or re-verifying the result.
- Added `tests/test_input_snapshot.py` for path minimization, inventory completeness, original-source drift, workspace-byte tampering, byte-limit cleanup, and a full synthetic run where the live source folder is modified after `RUN_STARTED` while execution still succeeds from the captured snapshot.

**Assurance boundary and residual limitations:**
- This is a per-file stable capture, not a filesystem-wide atomic point-in-time snapshot. Two reads and metadata checks reject observed per-file mutation during copy; a concurrently changing directory may still represent a set of files captured across a time interval. The live inventory is re-compared immediately before admission/start, and the run then consumes only the captured copy.
- The blob store/workspace are local files. Read-only permissions are defense-in-depth, not WORM. Hashes detect accidental or unprivileged drift but do not authenticate the actor or provide signatures, trusted timestamps, remote anchoring or protection from a privileged local administrator.
- The snapshot manifest omits original paths, but the local workspace retains relative filenames to support existing validators. Keep the entire run root private and local; never commit snapshots, datasets, DICOM, PHI, restricted weights or secrets.
- Synthetic software-contract fixtures are still the only executable adapter. No mammography model, ROI/BCQE, detection, malignancy, MTF/NPS/DQE or physical QA endpoint is added. This change is not research-efficacy, diagnostic, clinical, metrological or regulatory validation.

### Verification evidence (E0.16)

- GitHub Actions push run: [49196816255](https://github.com/angelitous/Oncoprecision/actions/runs/49196816255) — **SUCCESS** on the implementation commit.
- Full suite: **552 passed** in 27.18 s; global branch coverage **80%**; pathway-runner branch coverage **81%**.
- Ruff, incremental Mypy, Bandit, `compileall`, source/wheel build, clean wheel installation and CLI smoke test: **PASS**.
- Production dependency vulnerability audit (`pip-audit`): **PASS**.
- The initial PR-trigger gap was resolved by extending `.github/workflows/ci.yml` to include `rebuild/**`. Final PR run [49197091373](https://github.com/angelitous/Oncoprecision/actions/runs/49197091373) passed the change-traceability and protected-artifact contract on the final HEAD.
- PR #5 remains Draft and unmerged; no merge or deployment was performed.


## E0.17 — execution provenance and snapshot assurance (2026-12-13)

**Implementation status: IMPLEMENTED AND CI-VERIFIED on PR #6 HEAD `42deb78f7d381038c47745e209009db45d85d1ce` (2026-12-13 local date).** E0.17 adds a cryptographically verifiable executor receipt to the E0.16 immutable-input run path. The signed path is mandatory for the integrated `experiment run-pathway` CLI; direct-library E0.16 snapshot tests remain supported as a compatibility boundary.

- Added `src/oncoprecision/experiments/provenance.py` with Ed25519 key generation, administrator enrollment, explicit executor IDs, runner allowlists, validity windows, key revocation, signing-key permission checks, and a canonical detached execution-attestation envelope.
- Private signing keys are required to remain outside the repository, source, intake and run-root trees captured by E0.16. POSIX private-key permissions are restricted to owner read/write; the separate public trust store must not be group/world writable. Verification rejects using the trust-store copy inside the run root as the current trust anchor. An optional key passphrase is read from an environment variable, never from CLI arguments.
- The run-start receipt now binds `executor_id`, public-key fingerprint (`executor_key_id`), the exact trust-store byte digest and a cryptographically random nonce into `execution_context_sha256`. The attestation also binds the `RUN_STARTED` event hash, frozen manifest and bundle, snapshot digest, allowlisted runner/version, runtime/seeds, execution interval, canonical result-report payload and output-artifact set.
- `run-root/provenance-trust-store.json` preserves the exact public trust policy used at start. `run-root/execution-attestation.json` is a detached Ed25519 signature artifact. The final result report includes hashes/sizes for both artifacts; the attestation signs the canonical report payload with its own artifact entry excluded to avoid circular hashing.
- `record-results` and `verify-results` require the current administrator-managed trust store for attested runs. They revalidate the complete snapshot, all result artifacts, canonical statement, Ed25519 signature, the start-event binding, executor/runner policy and current key revocation status before accepting or re-verifying results. The SQLite chain additionally binds the attestation and trust-store artifact receipts to the run identity.
- Added `tests/test_execution_provenance.py` for key enrollment, wrong executor/runner rejection, private-key permissions, key revocation, no-overwrite key generation, signed CLI execution and prevention of private-key capture. Existing CLI adapter tests now run through the signed flow.

**Assurance and trust limitations:**
- `executor_id` is operator-declared and administrator-enrolled; it is not inferred from hostname or username. The signature demonstrates possession of an enrolled private key, not proof of a specific physical machine, secure boot state, unmodified interpreter, or trusted execution environment.
- `attested_utc` is the local wall clock. There is no TSA/RFC 3161 timestamp, monotonic trusted clock, remote transparency log, external witness, WORM store, HSM/TPM binding or multi-party approval in this increment.
- The current trust-store file is a public-key trust anchor supplied separately to the verifier and must be provisioned/protected by an administrator outside captured input trees. A local privileged actor who can replace both the trust store and registry remains inside the threat model boundary; the local registry is not an immutable remote ledger.
- Ed25519 authenticates the signed statement bytes; it does not authenticate scientific truth, data rights, labels, patient linkage, model validity or physical measurements. Only the synthetic dataset-intake/governance adapter is enabled; no mammography inference or clinical/physical endpoint is added.
- E0.16 per-file capture limitations continue to apply: the snapshot is not a filesystem-wide atomic point-in-time snapshot. Local artifacts are not WORM.

**Dependency:** `cryptography` is a production dependency for maintained Ed25519 key serialization and signing. The dependency range is bounded to `<52`; PyPI listed 51.0.1 as the latest release on December 4, 2026 (see the [PyPI release history](https://pypi.org/project/cryptography/) and [project changelog](https://github.com/pyca/cryptography/blob/main/CHANGELOG.rst)).



### Verification evidence (E0.17)

- GitHub Actions PR run [49201076167](https://github.com/angelitous/Oncoprecision/actions/runs/49201076167) and push run [49201071738](https://github.com/angelitous/Oncoprecision/actions/runs/49201071738): **SUCCESS** on final implementation HEAD `42deb78f7d381038c47745e209009db45d85d1ce`.
- Full suite: **559 passed** in **27.64 s**. Branch-enabled coverage report: **79% global**; `provenance.py` **71%**, `pathway_runner.py` **82%**, `execution.py` **77%**, `registry.py` **76%**.
- Ruff correctness/bug-pattern checks, incremental Mypy, Bandit, compileall and MVP-0A matrix evaluation: **PASS**.
- Source distribution and wheel build, clean wheel installation and CLI `--help` smoke test: **PASS**.
- Production dependency audit (`pip-audit`): **PASS**; CI resolved `cryptography 51.0.1`.
- PR-specific change/traceability/protected-artifact contract: **PASS**.
- PR #6 remains Draft and unmerged; PR #5 remains the unmodified E0.16 base. No merge or deployment was performed.



## E0.18 — multi-run replication and bounded execution recovery

E0.18 adds a replication campaign around the E0.17 single-run registry without weakening or migrating its verified event-state machine. One campaign is bound to one already registered immutable experiment manifest and its verified bundle digest. Each attempt receives a unique `run_id`, an isolated `registry.sqlite3`, a distinct run root and a deterministic idempotency key. The campaign ledger is a separate append-only SQLite event chain; it records reservations, start receipts, terminal results/failures and role-attributed retry authorizations. Each attempt continues to use the E0.17 signed run-pathway lifecycle and its own event hash chain.

The campaign verifier cross-checks the manifest/bundle identity, attempt/run ID, RUN_STARTED event digest, executor/key/trust-store identity, input-snapshot digest, result-report digest and RUN_COMPLETED event digest against the corresponding per-attempt registry. Existing run IDs are never executed again. Replicate slots are bounded (1–100) and attempts per replicate are bounded (1–5). A retry is permitted only after a failed terminal attempt and a separate authorization event that carries a reason code and authorizing role. Failed evidence is retained; a retry uses a new attempt ID, run ID, registry and run root.

Recovery is reconciliation, not resume. It can close an attempt that never reached RUN_STARTED, and it can reconcile an already recorded RUN_COMPLETED/RUN_FAILED/RUN_ABORTED event into the campaign ledger. A live or uncertain RUN_STARTED execution is not terminated automatically: `recover-replication-attempt` first reports that operator confirmation is required; `--confirm-executor-stopped` is an explicit assertion that the executor process has stopped before the controller appends RUN_FAILED. Reconciliation of an already completed signed attempt requires the current administrator trust store and verifies result bytes/signature before campaign completion is appended.

**Enabled boundary:** campaigns currently admit only the deterministic synthetic dataset-intake/governance adapter. Seed policy is `MANIFEST_FIXED`: every attempt binds the immutable manifest seed digest, and the enabled adapter declares `randomness_used=false`. This establishes repeatable software-contract execution and recovery mechanics; it is not stochastic model replication, statistical independence, model benchmarking, mammography inference or clinical/physical validation. Campaign and per-attempt SQLite files are append-only/tamper-evident at the application layer, not WORM or a remote transparency service; a privileged actor capable of rewriting local storage remains within the threat boundary.

**Implementation paths:** `src/oncoprecision/experiments/replication.py`, `tests/test_experiment_replication.py`, and `docs/decisions/ADR-0030-multi-run-replication-and-bounded-recovery.md`. The operational interface is `experiment create-replication-campaign`, `experiment run-pathway --campaign-dir --replicate-index`, `experiment authorize-replication-retry`, `experiment recover-replication-attempt` and `experiment verify-replication-campaign`.



### Verification evidence (E0.18)

- Final implementation HEAD: `1927a617806d58005b71e1fdc05331bf734e2aad`.
- GitHub Actions push run [49209186414](https://github.com/angelitous/Oncoprecision/actions/runs/49209186414) and PR run [49209195548](https://github.com/angelitous/Oncoprecision/actions/runs/49209195548): **SUCCESS** on the final implementation HEAD.
- Full suite: **568 passed** in **41.57 s**; branch coverage **78% global**; `replication.py` **64%** branch coverage.
- PASS: Ruff, incremental Mypy, Bandit, compileall, MVP-0A validation matrix evaluation, and the campaign/attempt SQLite symlink-rejection tests.
- PASS: source distribution and wheel build, clean wheel installation, CLI `--help` smoke test, production `pip-audit` and PR traceability/protected-artifact contract.
- Retry authorization records an operator-declared role string; local institutional identity authentication, RBAC enforcement and independent/multi-party approval are not implemented.
- PR #7 remains open and Draft, based on E0.17. PRs #4, #5 and #6 remain open and Draft; none of PRs #4–#7 is merged. No production deployment was performed.

**Interpretation:** these checks establish software and provenance-control behavior for the deterministic synthetic governance pathway only. They do not demonstrate statistical model replication, mammography algorithm performance, external research benchmarking, equipment/phantom validation or clinical validity.


## E0.19 — preregistered scientific replication and result aggregation

E0.19 adds a separate analysis layer over E0.18 replication campaigns. It deliberately distinguishes operational execution repeatability from inferential scientific replication. The current synthetic dataset-intake/governance runner remains fixed-seed and declares `randomness_used=false`; `experiment analyze-replication-campaign` therefore returns a `DESCRIPTIVE_ONLY` endpoint-consistency summary for synthetic campaigns. It does not compute a mean, variance, standard error, confidence interval, p-value or population estimate from repeated executions of deterministic software assertions.

For future scientific pathways, a strict schema-1.0 analysis plan must be the exact statistical-analysis-plan bytes frozen in the immutable experiment manifest. It preregisters the target and minimum replicate counts, fixed-N stopping, fail-closed missingness, the primary continuous endpoint and its unit/method, the two-sided Student-t interval, and the identity digest for each planned independent replicate unit. Research-cohort units map to disjoint patient cohorts; phantom units map to independent acquisition blocks. Raw patient identifiers, DICOM UIDs and absolute paths are excluded.

Every scientific result report must include one signed replication-unit-assignment artifact bound to experiment/manifest/run/replicate identity and a predeclared unit digest, plus IDs of unit-specific evidence artifacts included in the signed result artifact set. The analysis code verifies the campaign with the current administrator trust store, verifies the exact plan hash, checks all unit/evidence artifact digests, and accepts exactly one final result per logical replicate slot. A retry is an attempt belonging to its original slot and can never increase the inferential N.

The implemented schema-1.0 estimand is the unweighted mean of replicate-level continuous primary-endpoint estimates. The interval uses the between-replicate sample SD and Student-t critical value with (N-1) degrees of freedom. Within-run endpoint `sample_size` is not used as a replicate count or weight. Missing, failed, non-evaluable or unauditable replicate slots block inference; no imputation or available-case denominator reduction is performed. Secondary endpoints, multiplicity adjustment and alternative estimands are not implemented.

**Current boundary:** E0.19's inference engine and admission contracts are implemented as a future scientific pathway interface, but E0.18 currently creates campaigns only for the synthetic governance runner. Therefore the currently executable end-to-end campaign path produces descriptive-only results. No patient cohort or phantom scientific replication campaign has yet been admitted; the inferential result path is not yet validated against a real mammography or physical-QA runner. Signed unit declarations and hashes support auditability but do not independently establish scientific independence, representativeness, correct labels or measurement validity. Student-t inference assumes independent replicate estimates and an approximately normal sampling distribution; small-N intervals may be unstable.

**Implementation paths:** `src/oncoprecision/experiments/replication_analysis.py`, `tests/test_replication_analysis.py`, `tests/test_experiment_replication.py`, `docs/research/REPLICATION_ANALYSIS_CONTRACT.md`, and `docs/decisions/ADR-0031-scientific-replication-and-result-aggregation.md`. The CLI is `experiment analyze-replication-campaign`.

**Validation state:** E0.19 is present in Draft PR #8 but is not yet CI-verified. The latest available push/PR workflows on branch HEAD `b4491ae4159fa812c16137d5b7516257ddb25536` ([push 49212121001](https://github.com/angelitous/Oncoprecision/actions/runs/49212121001), [PR 49212127711](https://github.com/angelitous/Oncoprecision/actions/runs/49212127711)) terminated before runner allocation: every executed job had zero steps, `runner_id=0`, no runner name and no downloadable job logs. This prevents distinguishing an account/repository execution restriction from a hosted-runner provisioning failure; the public GitHub Status page showed Actions operational at the time. No passing test count, coverage or static-analysis claim is made for E0.19.




## E0.20 — multi-dataset, multi-pathway training and benchmark platform

**Scope:** the shared orchestration and experiment layer for the full OncoPrecision MVP 0.1; it is not one classifier or one dataset. Product status remains a research prototype, not a medical device and not for clinical use.

### Current implementation state

**Shared research/training infrastructure**
- Task/dataset compatibility registry and strict evidence-gated preflight across 11 task families.
- Adapter registry with explicit implementation states; unsupported or partial tasks cannot be silently routed to another model.
- CLI catalog/plan/run enumerates the registered tasks and applies source, task, AIME and runtime gates. The Mammo-MX source profile is now deliberately AUDIT_ONLY: its D1-D4 CNN and B0/B1 FCM runners exist, but neither is dispatchable until the Zenodo ZIP-member retrieval path is integrated with ADR-0039. VinDr remains PARTIAL_NOT_EXECUTABLE for patient-level detection; no fake trainer fallback is used.
- Hash-linked task, split, configuration, source, code and artifact provenance.

**BCQE**
- Mammo-MX reader-density D1-D4: a non-pretrained four-class CNN research baseline exists, with patient-grouped split, validation checkpoint selection and one-time sealed-test receipt. It predicts source reader density, not tissue segmentation or pathology. Real campaign dispatch is BLOCKED because the baseline still requires the complete local DICOM tree; no range-based Zenodo member provider/streaming DataLoader is integrated.
- BCQE unsupervised composition: B0 intensity FCM and B1 intensity/local-mean/local-standard-deviation FCM. It ignores D1-D4 and BI-RADS as targets, uses training-only centers, validation-only fixed-center inference, records fuzzy membership ambiguity and seed stability, and writes hash-linked artifacts. Its cache-backed mini-batch loader currently copies from already-local source paths; it does not rehydrate Mammo-MX from Zenodo ZIP members, so the real campaign path remains blocked.
- The separate FCM protocol is docs/research/pathways/bcqe-composition/FCM_PROTOCOL.json and remains DRAFT. Test-patient DICOM files are partitioned but not hashed, decoded or visualized until a protocol freeze.
- Supervised tissue segmentation software exists as a target-specific U-Net baseline, but execution remains BLOCKED until dual-reader, adjudicated pixel-level tissue masks and its frozen protocol are admitted.

**Detection Intelligence**
- VinDr-Mammo source adapter audits reader boxes, source coordinates, DICOM headers and negative semantics. BI-RADS 1 without a box is only an explicit negative candidate; unannotated BI-RADS 2 remains UNKNOWN. The audit does not access test DICOM files.
- VinDr-Mammo remains PARTIAL_NOT_EXECUTABLE for detector training: the public schema provides study/exam identifiers, not a verified stable longitudinal patient identifier. Study ID is not accepted as a substitute for patient ID.
- Canonical spatial manifest and split contracts enforce hashes for AIME/rights/source/annotation/patient linkage/coordinate semantics/negative policy, exact source bounds and three distinct annotation states (POSITIVE, KNOWN_NEGATIVE, UNKNOWN).
- Patient-level splits are deterministic, label-blind and require each class plus explicit negative references in each partition. UNKNOWN images are excluded from supervised loss and reference metrics.
- A generic non-pretrained TorchVision Faster R-CNN MobileNetV3-Large-FPN trainer is implemented in src/oncoprecision/training/detection.py, with validation-only checkpoint/score-threshold selection, class-specific FROC, patient-cluster bootstrap and one-time sealed-test receipt. It validates the frozen snapshot through Research OS and consumes the same canonical freeze receipt; it records both the semantic protocol digest and raw protocol-file SHA-256.
- The detector protocol docs/research/pathways/full-field-detection/PROTOCOL.json is DRAFT. No real detector training, real FROC result or clinical performance is claimed. The dedicated CPU-only CI job builds Faster R-CNN and exercises synthetic forward/loss; no real mammography cohort has been used.



### E0.22 — paired Detection Intelligence benchmark (2026-12-14)

- Three independently initialized detector candidates: Faster R-CNN MobileNetV3-Large-FPN, Faster R-CNN ResNet50-FPN-V2 and RetinaNet ResNet50-FPN-V2. RetinaNet's zero-based internal foreground IDs map to the canonical one-based reader taxonomy.
- Every candidate shares the same frozen dataset protocol, patient split, input normalization, random seed and optimizer/epoch budget. It freezes the best checkpoint, score thresholds and confidence calibration from validation only.
- The benchmark freeze record binds the exact spatial-manifest SHA-256, patient-split SHA-256 and accepted AIME DatasetRecord SHA-256. Candidate manifests also include the exact dataset-record hash, code commit/tree, checkpoint hash and validation-selected thresholds.
- The coordinator verifies all candidate checkpoints/manifests and identical split/budget signatures before creating one shared one-time test receipt. Only then are test DICOM paths resolved. Test results are descriptive; candidate choice remains validation-only.
- Operational CLI: scripts/detection_benchmark.py with freeze, preflight and train subcommands. Preflight checks governance, exact source hashes, patient partitions and train/validation files without resolving test paths. The legacy scripts/detection_train.py dispatch contract remains unchanged.
- The benchmark template remains DRAFT. No real cohort has passed all rights/AIME, stable patient-identity, coordinate-semantics and explicit known-negative gates. Public VinDr-Mammo study/exam identifiers do not prove longitudinal patient identity; unannotated BI-RADS 2 remains UNKNOWN.
- This is not a real training result. No real detector checkpoint or real-cohort FROC is claimed. Bounding-box localization only; point localization, lesion masks, independent characterization, epistemic/aleatoric uncertainty, OOD/domain shift and external-domain validation remain future work.
- Malignancy training remains BLOCKED until image–lesion–patient–specimen–histopathology correspondence is independently audited.

**Segmentation / mask intelligence**
- Canonical adjudicated-mask manifest is implemented with separate task families, per-target protocol/freeze hashes, explicit ANNOTATED/KNOWN_NEGATIVE/UNKNOWN/NOT_APPLICABLE states, source-grid uint8 artifacts and patient-grouped splits.
- A reusable non-pretrained 2D U-Net runner is implemented in src/oncoprecision/training/segmentation.py and scripts/mask_train.py. It validates AIME/Research OS/freeze/split before loading Torch; normalizes modality-domain DICOM values and excludes PixelPadding; trains one target per protocol with source-grid tiles and CE+soft-Dice loss; ignores invalid/unknown/not-applicable pixels; selects checkpoints using equal-patient foreground Dice on validation; and claims a one-time sealed-test receipt before resolving test pixels or masks.
- Outputs include aggregate metrics, equal-patient summaries, patient-cluster bootstrap and hash-linked code/dataset/split/protocol/checkpoint/test provenance. Patient HMAC values are not serialized in metrics or run summaries.
- The runner is implemented as software, but the whole-breast, pectoral, tissue and lesion mask protocols remain DRAFT. No local expert-mask cohort has passed AIME/rights/privacy/patient-linkage/dual-reader adjudication. No real U-Net training or performance result is claimed.

**Other pathways**
- ROI anatomy has a candidate Otsu/largest-component method and target-specific whole-breast/pectoral U-Net software baselines. No expert-mask cohort is admitted, so real training remains blocked.
- The lesion-contour U-Net software baseline exists but remains blocked because no admitted patient-linked contour cohort exists. NVCE feature stability engine and MLLE measurement registry remain NOT_IMPLEMENTED.
- Malignancy has binary metric utilities only; no image-lesion-patient-specimen-pathology trainer. Reader boxes or BI-RADS cannot substitute for histopathology.
- Physical/equipment QA remains a separate MTF/NPS/DQE and GUM/uncertainty workflow requiring phantom acquisitions, calibration and qualified physicist review.
- Calibration/OOD/abstention remains partial; no integrated risk-coverage/OOD runner.

POTENTIAL_AFTER_AUDIT is not admission or permission. A real dataset may execute only when its source/task compatibility, AIME record, rights/privacy/local authorization and task-specific reference evidence all pass.

### Dataset boundaries

- **Mammo-MX:** reader-density CNN and exploratory BCQE FCM only, after full cohort integrity and accepted local AIME governance. D1-D4 are not pixel tissue masks; unbiopsied patients are not pathology-negative.
- **VinDr-Mammo:** reader-localization boxes under credentialed PhysioNet DUA. No histopathology; the public annotation schema does not prove longitudinal patient identity.
- **CBIS-DDSM/INbreast:** candidate sources pending independent rights, source, annotation, patient-linkage and coordinate audits.
- **Local expert-mask cohort:** required for supervised whole-breast/pectoral and tissue-component segmentation, with local authorization and dual-reader adjudication.
- **Phantom/repeat blocks:** physical QA only.

### Validation state

- Current validated HEAD: `747beb49edd6c4bd9c607859ed14b7672fc62c5c`; PR Actions [49337033135](https://github.com/angelitous/Oncoprecision/actions/runs/49337033135) and push Actions [49337018340](https://github.com/angelitous/Oncoprecision/actions/runs/49337018340) both completed successfully.
- Main quality job: **753 passed, 9 skipped**. Ruff, incremental Mypy, Bandit, compileall, sdist/wheel build, clean wheel installation and CLI smoke all passed.
- Dedicated CPU-only PyTorch/TorchVision job passed. It exercised U-Net model forward/loss, the synthetic one-epoch train/validation/sealed-test integration, and Faster R-CNN model construction/forward/loss. All model tests use synthetic DICOM/mask fixtures only.
- Production dependency vulnerability audit and PR traceability contract passed.
- PR #9 remains Draft/open/not merged. No merge, production deployment or real-cohort training was performed.

Passing synthetic software tests does not establish data rights, scientific validity, detector/segmentation performance on real mammograms, external generalization, physical conformity or clinical utility. Real-data admission and external/physical validation gates remain open.

**Primary implementation/evidence paths:** docs/research/MULTI_DATASET_MULTI_PATHWAY_TRAINING_ARCHITECTURE.md, docs/research/registry/task_dataset_compatibility.json, docs/research/registry/training_adapter_registry.json, src/oncoprecision/training/orchestrator.py, scripts/training_orchestrator.py, src/oncoprecision/training/bcqe_fcm.py, src/oncoprecision/datasets/vindr_mammo.py, src/oncoprecision/datasets/spatial.py, src/oncoprecision/training/detection.py, src/oncoprecision/datasets/masks.py, src/oncoprecision/training/segmentation.py, scripts/mask_dataset.py, scripts/mask_train.py, docs/decisions/ADR-0033-canonical-spatial-annotation-and-patient-splits.md, docs/decisions/ADR-0034-first-full-field-detector-and-sealed-test.md, docs/decisions/ADR-0035-canonical-adjudicated-mask-manifest.md, and .github/workflows/ci.yml.

## Target-specific U-Net mask segmentation

**Implemented software infrastructure:**
- Canonical adjudicated-mask manifest and validator: `src/oncoprecision/datasets/masks.py`.
- JSON Schema: `docs/schemas/canonical-mask-manifest.schema.json`.
- Patient-grouped mask split CLI and independent reader agreement audit: `scripts/mask_dataset.py`.
- Dual-reader acquisition, blinding, target-specific boundaries, adjudication, agreement interpretation and freeze SOP: `docs/data/expert-mask-annotation-sop.md`.
- Every adjudicated mask binds at least two distinct pseudonymous reader inputs with individual byte hashes, plus a structured adjudicator/method/outcome record. The loader verifies the original reader arrays, not just the consensus file. `audit-readers` reports pairwise Dice/IoU and pixel agreement.
- One non-pretrained 2D U-Net engine for one target per run: `src/oncoprecision/training/segmentation.py`, CLI `scripts/mask_train.py`.
- Dispatcher route exists for ROI anatomy, BCQE tissue components and lesion contours. It requires compatibility, accepted AIME, exact mask manifest/split, a frozen Research OS protocol and canonical freeze receipt before importing Torch or opening DICOM/mask files.
- Separate DRAFT protocols exist for whole-breast, MLO pectoral, four-class tissue components and lesion contours. The target IDs and target families are not interchangeable.

**Scientific/data status:**
- No institutionally approved expert-mask cohort has been admitted yet. No real U-Net training or segmentation performance result has been produced.
- Mammo-MX D1-D4 and B0-B6 remain reader labels, not pixel-mask references.
- VinDr-Mammo reader boxes are not lesion contours and do not establish longitudinal patient identity; they do not unlock lesion-mask training.
- UNKNOWN and NOT_APPLICABLE pixels are excluded from loss/metrics; explicit KNOWN_NEGATIVE requires target-specific evidence. DICOM pixel padding is also ignored.
- Checkpoint selection uses validation macro mean patient Dice. Evaluation reports per-class Dice/IoU/sensitivity and patient-cluster bootstrap intervals. Test DICOM/mask files are accessed only after checkpoint freeze and one-time receipt claim.
- Standard lightweight CI keeps PyTorch optional; a separate CPU-only job installs PyTorch/TorchVision and runs the synthetic U-Net plus Faster R-CNN model smoke. The full synthetic U-Net train/validation/sealed-test integration passed in that job. All fixtures use synthetic DICOM/masks, not real expert cohorts.

## 01 — Data Intelligence & Dataset Foundation

**Implementation status: PARTIAL / unified source catalog implemented; software CI verified.** The source-profile registry covers Mammo-MX, VinDr-Mammo, CBIS-DDSM, INbreast, local expert-mask cohorts and phantom repeat blocks. Each external profile is linked to reviewed source-audit record IDs, and the catalog checks the primary URL and identifier against the audit registry.

The `oncoprecision.datasets.catalog` layer composes source profiles, source-audit references, task/dataset compatibility, source-adapter implementation state, the authoritative AIME `DatasetRecord` admission, pinned release checks and literal-boolean source/task evidence. The `oncoprecision-data catalog` command discovers profiles and task bindings; `oncoprecision-data eligibility` returns a fail-closed decision and its missing gates. Neither command downloads datasets, creates patient crosswalks, authenticates DUA documents or authorizes research.

**Dataset disposition:**
- Mammo-MX: existing acquisition/audit and research algorithms; the source profile is IMPLEMENTED_AUDIT_ONLY for cohort execution. D1-D4 remains scientifically compatible only with reader-density agreement; B0/B1 FCM remains exploratory. Both are operationally blocked until E0.20.18 connects Zenodo ZIP-member re-fetch to the existing bounded cache and a source-independent cohort loader. BI-RADS B0-B6 and density D1-D4 are separate reader endpoints, not pixel masks or pathology.
- VinDr-Mammo: existing annotation adapter remains audit-only. PhysioNet v1.0.0 access is restricted to registered users who sign the DUA; public study/exam IDs do not establish longitudinal patient identity.
- CBIS-DDSM: TCIA v1 candidate only. The 1,566-participant / 6,671 DICOM PatientID crosswalk and source-specific annotation/pathology mapping must be audited before patient-level splits or training. Digitized film remains a distinct acquisition domain.
- INbreast: candidate only. The reviewed literature describes DICOM plus OsiriX XML polygons, but no specific dataset license is identified; written reuse terms and XML-to-DICOM mapping remain outstanding.
- Local expert masks: the existing canonical mask validator/splitter can validate supplied, adjudicated artifacts; it does not admit a reader cohort by itself.
- Phantom repeat blocks: physical metrology only, not patient-image training.

**Implementation paths:** `src/oncoprecision/datasets/catalog.py`, `src/oncoprecision/datasets/catalog_cli.py`, `docs/research/registry/dataset_source_profiles.json`, `docs/research/registry/source_audit_registry.json`, `docs/research/registry/task_dataset_compatibility.json`, `tests/test_data_intelligence_catalog.py`, and `docs/research/DATA_INTELLIGENCE_FOUNDATION.md`. The `oncoprecision-data` console script is registered in `pyproject.toml`.

**Current boundary:** CBIS-DDSM and INbreast source-specific import/annotation adapters are not implemented and remain blocked. VinDr remains blocked from patient-level detector execution until a stable participant identity strategy is demonstrated. Accepted AIME admission and task-specific evidence remain mandatory. No real patient dataset was imported or trained by this catalog implementation.


**Software CI evidence (2026-12-14):** PR workflow [49337381173](https://github.com/angelitous/Oncoprecision/actions/runs/49337381173) passed on feature commit `a6cd39ac782bf523ee0f69dc945eb8e09d0c78c2`: 764 passed, 9 skipped, 72% total branch coverage; Ruff, incremental Mypy, Bandit, compileall, source/wheel build, clean wheel installation/CLI smoke, production dependency audit and PR traceability all passed. The separate CPU-only PyTorch/TorchVision synthetic U-Net and detector smoke passed. These are software tests and synthetic fixtures only; no real mammography cohort was admitted or trained.


## MVP-0B.3 — Task training result adapter

**Implemented:** one bridge from pathway-specific run manifests to the existing append-only Experiment Registry:
- src/oncoprecision/experiments/training_result.py reads the active verified run context, loads endpoint/metric bindings only from the hash-bound experiment config, checks endpoint contract statements, re-hashes the run manifest and artifacts, and builds the standard result-report 1.0.
- ExperimentRegistry.get_active_run_context() returns the verified manifest, BUNDLE_VERIFIED receipt and RUN_STARTED receipt only when the registry state machine/hash chain passes and the run is still active.
- CLI: oncoprecision experiment record-training-result.
- Registration reuses record_verified_results() and verify_result_evidence(); no separate results database or direct event insertion was introduced.
- The result builder re-hashes the exact bundle bytes against BUNDLE_VERIFIED and rejects a training run whose created_utc/finished_utc precede RUN_STARTED.
- JSON Schema for the frozen mapping lives in docs/schemas/training-result-adapter.schema.json and is kept aligned with the runtime adapter contract by tests.
- Runtime values, named random seeds, model/training config, code commit/tree, protocol, dataset and split hashes are compared with immutable manifest/config values. The exact endpoint inventory and protocol statements must match the frozen endpoint contract.
- Artifact inventory includes the task run manifest, artifacts declared by that manifest and only auxiliary outputs preregistered in the config. Reports are stored outside Git.

**Evidence boundary:** synthetic adapter integration tests exercise the verified lifecycle, hash checks and tamper rejection. They do not demonstrate model validity or a real patient-cohort run. Every experiment must preregister its own endpoint-to-metric binding; the adapter does not choose or rename a metric after observing results. FCM runs with test_access_status=NOT_ACCESSED can only report their frozen validation endpoints and must never be represented as sealed-test performance.

**Next integration:** add and verify task-specific adapter configurations for FCM, Faster R-CNN, and each frozen U-Net target when those experiment bundles are assembled. Density classification, segmentation, localization and pathology remain separate tasks and endpoint inventories.


## Dataset source audit update — 2026-12-14

The Research OS source/evidence/compatibility ledgers now distinguish:
- Mammo-MX Zenodo CC BY 4.0 public record, 3,368 patients/13,659 examinations, DICOM/Metadata.csv and acquisition metadata; local privacy/authorization and pseudonymous patient linkage remain required.
- VinDr-Mammo Restricted registered-user + project DUA 1.5.0, not the separate Credentialed category; source gives four-view DICOM and reader boxes but no pathology ground truth or verified longitudinal patient identifier. Detector remains PARTIAL_NOT_EXECUTABLE.
- CBIS-DDSM 1,566 participants, 10,239 images and 6,671 DICOM PatientIDs; the participant crosswalk is mandatory. Digitized-film domain remains distinct from native FFDM, and ROI boxes are not universal lesion contours.
- INbreast 115 cases/410 FFDM DICOM images and specialist XML contours; the reviewed FAIR paper reports no specific license terms. Written rights terms and coordinate/patient-linkage audit are required before admission.

src/oncoprecision/research_sources.py now recognizes RESTRICTED_REGISTERED_USER_AND_DUA as distinct from RESTRICTED_CREDENTIAL_AND_DUA. The updated source-audit and compatibility records remain candidate evidence; they do not admit a dataset or replace the local AIME gate.


## E0.26 — Platform integration foundation

**Implemented on branch `feat/platform-integration-e026-20261214`:** the platform module inventory now declares 17 modules, typed producer/consumer ports, 33 dataflow edges, and a separate Experiment Intelligence control-plane map. A standard-library validator verifies module identities, repository paths, compatible port contract types, acyclic data dependencies, storage adapter states and the authoritative architecture path. A local SHA-256 content-addressed object store provides write-once development storage with hash/size verification and path/symlink checks. Typed ports are specified for metadata repository, identity vault, DICOM archive and audit sink; only the local object store is implemented in this increment.

**Purpose:** make the dependencies and ownership of Blocks 01–05 explicit before selecting external persistence providers. This does not connect PostgreSQL, S3/MinIO, PACS/DICOMweb, FHIR or an identity vault. The existing experiment registry remains the authority for experiment/run lifecycle; no duplicate experiment registry is introduced.

**Validation boundary:** new structural registry and local storage tests are synthetic software tests. A passing module/port graph does not prove every runtime producer/consumer handoff is implemented. Real cohort admission, real training, external validation and clinical validity remain unclaimed. CI must run on the PR before integration.


## E0.27 — Runtime Integration & Cross-Module Conformance

E0.27 adds a fail-closed in-process integration runtime at src/oncoprecision/integration/runtime.py. Module adapters are explicitly injected and their input/output contract maps must match the canonical module registry. The runtime validates producer identity, contract type/version, edge evidence, output-port completeness, DAG order and execution context (run ID, dataset-snapshot hash, frozen-protocol hash, source commit and seed). Registry metadata is not allowed to import code or execute arbitrary commands.

Two adapters are registered and conformance-tested:
- image_intelligence: verifies a structured upstream admission receipt, an allowlisted local file path and source SHA-256 before invoking the existing DICOM reader; creates stored and modality pixel representations, non-identifying image metadata and provenance in memory.
- image_qc: consumes the image representation and metadata, calls the existing image profile and technical-QC engines, and emits QC report/decision objects with explicit non-diagnostic claim limits.

Exactly two edges, IMAGE_REPRESENTATION and IMAGE_METADATA from Image Intelligence to Image QC, are marked RUNTIME_CONFORMANCE_VERIFIED. The Data Intelligence → Image Intelligence edge is not claimed end-to-end because the Data Intelligence producer adapter is still pending; the runtime only verifies the downstream consumer against an explicitly supplied admission envelope. The remaining edges stay pending.

The runtime does not own experiment lifecycle; Experiment Intelligence remains the authority. It does not persist pixels or create a new experiment registry. It does not authenticate real DUAs/consents, connect external databases/PACS/FHIR/object storage, access a real dataset, or establish diagnostic or clinical validity. Synthetic fixtures test software behavior only.


### E0.27 addendum — signed Data Intelligence intake producer

The runtime now supports explicitly supplied external inputs for source modules and partial adapter outputs with declared required ports. The data_intelligence adapter reuses the existing dataset intake/manifest engine and DatasetRecord gate. It always emits a PHI-minimized dataset snapshot; it emits an ADMITTED_IMAGE_ASSET only when the selected source hash is in the current manifest, intake status is VALID, the existing academic rights gate is PASS, and a trusted Ed25519 reviewer signs an unexpired privacy attestation bound to the exact dataset manifest and source object hash. The signed statement explicitly covers DICOM headers/private tags, overlays and burned-in pixel text.

The existing intake report still reports deidentification_verified=False and REVIEW_REQUIRED. Asset-scoped review does not rewrite the dataset-level report. Without a valid attestation, no admitted asset is produced, Image Intelligence abstains on missing upstream output, and the DICOM pixel decoder is not called. No dataset labels, patient split, pathology linkage or task eligibility are fabricated. A synthetic test key is test-only and does not authorize institutional data.

## E0.28 — Dataset connectivity preparation (2026-12-14)

**Branch:** rebuild/database-connectivity-20261214  
**Pull request:** #21 (draft; base feat/platform-integration-e026-20261214).  
**Scope:** Read-only source metadata/access probes and source-audit adapter integration. No real dataset downloads or imports were executed.

The source connectivity registry is deliberately separate from the canonical task/dataset compatibility registry. It covers Mammo-MX, VinDr-Mammo, CBIS-DDSM, INbreast and EMBED Open Data without asserting that all five are authorized, task-compatible or training-ready. The existing canonical catalog still contains its own six research profiles; EMBED is not yet admitted into that task catalog.

| Source | Connector state | Readiness boundary |
|---|---|---|
| Mammo-MX | CONNECTOR_IMPLEMENTED | Zenodo record metadata probe; source acquisition/sample audit is not verified in this branch. |
| VinDr-Mammo | ACCESS_PENDING | PhysioNet CLI access-status probe requires authenticated=true and can_download=true; a successful process exit alone is insufficient. Longitudinal patient key remains unverified. |
| CBIS-DDSM | ACCESS_PENDING | NBIA v4 collection metadata probe requires a bearer token. Local CSV/DICOM/ROI adapter is IMPLEMENTED_AUDIT_ONLY; participant-to-DICOM PatientID crosswalk and source governance remain pending. |
| INbreast | BLOCKED | Local XML/DICOM adapter is IMPLEMENTED_AUDIT_ONLY; written reuse terms and pinned source release are not verified. |
| EMBED Open Data | ACCESS_PENDING | HITI-approved account/temporary AWS credentials required. DUA limits access to non-commercial research in academic/non-profit organizations and prohibits commercial release of models, weights or embeddings made using EMBED. |

Connectivity probes are metadata/access-only. They do not download patient images, annotations or archives. No real access probe was run using account credentials in this implementation increment. Synthetic fixtures test software contracts only.

Storage and identity boundaries remain those already specified in the module registry: local content-addressed object storage is a development implementation; metadata repository, institutional DICOM archive, audit sink and identity-vault ports are not backed by external production services in this branch.

**Independent decisions:**

- GO_FOR_DATABASE_CONNECTIVITY: NO
- GO_FOR_REAL_DATA_INGESTION: NO
- GO_FOR_MODEL_TRAINING: NO

These decisions remain NO until source rights/access, patient-level identity/grouping, storage/identity services, data contracts, experiment provenance and exact-head CI are independently evidenced. A connector or provider metadata probe cannot promote the ingestion or model-training gate.

**E0.28 CI evidence (code-bearing commit `e4f4702ac191b856c82f74910646a8ee863e2414`):** assurance run [49414401218](https://github.com/angelitous/Oncoprecision/actions/runs/49414401218) PASS; 845 passed, 9 skipped (Torch unavailable for those optional tests), 73% branch coverage, package build and installed CLI smoke PASS, dependency audit PASS. Detection CPU synthetic smoke run [49414401314](https://github.com/angelitous/Oncoprecision/actions/runs/49414401314) PASS. Later `14b7456` state/report commits are docs-only; they do not alter tested source/tests. Exact final-head CI remains a release check.


## E0.29 — On-demand image retrieval and bounded cache

**Branch:** `rebuild/database-connectivity-20261214` (PR #21, Draft).  
**Implementation:** `src/oncoprecision/datasets/streaming_assets.py`, `streaming_cli.py`, and `tests/test_streaming_assets.py`.

A persistent SQLite asset catalog stores stable image references, source paths, split/label metadata, and optional source SHA-256 values; it does not store DICOM PixelData. The VinDr annotation importer requires accepted AIME governance and the exact recorded DUA/access attestation, indexes the two annotation CSVs without downloading images, and marks test assets as sealed.

The PhysioNet CLI adapter performs an access-status check and requests exactly one canonical `images/<study_id>/<image_id>.dicom` path on a cache miss. The optional extra is `physionet>=0.11,<0.12`. The CLI uses the user's own saved PhysioNet session; no passwords are passed in arguments or stored by OncoPrecision.

The local cache is content-addressed, deduplicated, capped by a hard byte budget, LRU-evicted, and lease-protected. Cache publication can atomically pin an asset; initialization reconciles filesystem/database crash gaps and removes orphan cache files; corrupt/missing unleased copies can be safely evicted and re-fetched from the authorized source. Symlinked cache roots/indexes/objects are rejected. It verifies source hash, cached size and hash. The processor API requires a durable result-writer callback. It must write a run-scoped artifact and return a non-empty immutable artifact reference before the engine appends the per-asset record or permits eviction. The record stores input/output digests plus that artifact reference against an existing Experiment Registry run ID. The final run result must enumerate the artifact so the existing `ExperimentRegistry.record_verified_results()` / `verify_result_evidence()` lifecycle can validate it; no second experiment lifecycle was added. A successful call can explicitly evict the local asset while preserving its pointer and provenance, allowing later retrieval by stable asset key. Bulk cache cleanup is dry-run unless `--execute` is supplied.

**Current validation boundary:** only synthetic fixtures are covered; no real VinDr DICOM was retrieved. The processor is an injection seam and is not yet wired to all scientific pathways or to a full training DataLoader. VinDr patient-level detector training remains blocked because the published study/exam identifiers do not prove longitudinal patient independence. Test assets are not retrievable through this engine. No cloud storage, R2 subscription, paid infrastructure or remote upload is required.

**Next integration:** connect the verified streaming processor API to a pathway-specific DataLoader only after the task-specific split/identity gates are approved. Validate with one authorized non-test image, confirm the result record/checkpoint, verify cache release and re-fetch by asset key, then scale to an approved pilot cohort.


## E0.30 — Autonomous local streamed-image worker

**Implementation branch:** `feat/mvp-end-to-end-image-execution-20261215`; **PR:** #22 (Draft; not merged).  
**Code:** `src/oncoprecision/training/streamed_bcqe.py`, `src/oncoprecision/training/autonomous.py`, `src/oncoprecision/datasets/streaming_cli.py`, `tests/test_autonomous_training.py`, and `scripts/windows/Install-OncoPrecisionAutonomousWorker.ps1`.

The existing streaming engine now has a concrete AIME → BCQE B0/B1 exploratory image processor, a run-scoped writer that verifies the active Experiment Registry run context, and a bounded per-image feature loader. The autonomous controller adds a persistent SQLite job queue with deterministic idempotency keys, atomic claims, expiring leases, retry/backoff, recovery after worker interruption, and per-job transition events. It automatically enumerates catalogued training-split references; sealed test assets are never enqueued.

The local disk guardian checks free space and run-artifact budgets. When free space falls below the configured floor it evicts only eligible unleased raw-image cache objects; it never deletes source files, derived run artifacts, checkpoints, queue state or the Experiment Registry. The Windows installer can run the local worker at user logon using the user's existing PhysioNet CLI session.

**Important scope boundary:** this worker performs per-image AIME decoding and exploratory B0/B1 FCM fits. It does not claim cohort model training, tissue labels, density prediction or clinical validity. VinDr patient-level training remains blocked until a longitudinal patient identity/grouping strategy is independently verified. The actual Mammo-MX cohort FCM trainer remains the separate patient-grouped cohort pathway in `src/oncoprecision/training/bcqe_fcm.py`.

**Validation boundary:** exact-head CI PASS on commit `e18436f6fdeffc11d9336b11aec374ccee9a2c21` (868 passed, 9 skipped, 0 failed). Ruff, MyPy, Bandit, compileall, MVP-0A matrix, package build, clean wheel/CLI smoke, dependency audit and PR change-contract all passed; the CPU synthetic detection smoke also passed. CI uses a generated synthetic Part 10 DICOM fixture and fake source provider. No real DICOM retrieval, patient-image processing, R2 activation or paid infrastructure is performed by CI. The first local authorized-image run remains a separate acceptance step.


## E0.31 — Registry-backed Mammo-MX BCQE cohort execution

**Implementation branch:** `feat/mvp-end-to-end-image-execution-20261215`; **PR:** #22 (Draft; not merged).  
**Code:** `src/oncoprecision/training/bcqe_fcm.py`, `src/oncoprecision/experiments/training_result.py`, `scripts/training_orchestrator.py`, and `tests/test_bcqe_fcm_integration.py` / `tests/test_training_result_adapter.py`.

The existing Mammo-MX patient-grouped B0/B1 cohort runner can now consume the exact PATIENT split manifest and split-audit file selected by an active verified Experiment Bundle. It maps the bundle's SHA-256 group keys to the audited AIME patient pseudonyms, requires exact one-to-one patient coverage and non-empty TRAIN/VALIDATION/TEST partitions, and does not regenerate the split. It also consumes the exact protocol snapshot from the bundle. The runner hashes the external split, audit, dataset, protocol, code and environment into its task run manifest; only TRAIN pixels are used to fit FCM centers and VALIDATION receives fixed-center inference. TEST DICOM pixels remain unopened by this runner, even after protocol freeze; any sealed-test release is a separate governed operation.

The registered orchestrator checks the active Registry run, exact bundle receipt, frozen split/audit, parameter object, random seeds, source manifest, protocol, runtime, clean Git commit/tree and local output-root boundaries before invoking the cohort trainer. Its output is written under a task-specific subdirectory of the active run root. The existing Training Result Adapter then checks the run manifest, frozen endpoint bindings, runtime/seeds/configuration and every artifact hash; only the existing `ExperimentRegistry.record_verified_results()` / `verify_result_evidence()` lifecycle may append result evidence and mark completion. The nested task-manifest resolver uses full relative artifact paths to keep same-named B0/B1 maps distinct.

A local disk-budget check runs before and after a Registry-backed cohort execution. It can evict only eligible unleased raw-image cache objects, sharing the bounded cache location with the streamed worker. The dataset originals, task outputs, checkpoints, Experiment Registry and autonomous queue are never disk-cleanup targets.

**Source-storage limitation:** the current FCM cohort loader takes an already-local DICOM `source_path` and makes a bounded cache copy; it does not replace or delete the source tree. The D1-D4 CNN's `_resolve_images()` scans and hashes the entire local `data_root/dicom` tree, including sealed-test file bytes, before training. Neither path demonstrates dataset-size-independent source retrieval. Mammo-MX is therefore classified AUDIT_ONLY for campaign dispatch until selective ZIP-member retrieval, bounded-cache leases, late sealed-test resolution and durable artifact/result registration are connected and tested.

**Frozen-bundle requirements:** a cohort experiment must already have an accepted AIME dataset record, source-matched intake, frozen protocol and bundle, patient split/audit, active verified Registry run and an executable configuration containing `parameters.bcqe_fcm` plus a complete `training_result_adapter`. Its endpoint IDs, statements, reference-standard ID, metrics and sample-size paths must be defined in that bundle before execution. The orchestrator deliberately does not invent or backfill endpoints after observing a run.

**Scientific boundary:** this is the existing unsupervised exploratory Mammo-MX B0/B1 FCM cohort pathway. It does not assign tissue-class truth, does not train a supervised density classifier, and is not clinical validation. VinDr patient-level training remains blocked until a longitudinal patient identity/grouping method is independently verified. The single-image streaming worker remains a separate exploratory processing route, not cohort training.

**Historical validation boundary:** the cache-backed cohort mini-batch loader, frozen-split checks and patient-balanced sample-count assertions passed on commit `ad4f75b69613b7995393c01458a78824115307f2`: **868 passed, 9 skipped, 0 failed**. Ruff, MyPy, Bandit, compileall, MVP-0A matrix, package build, clean wheel/CLI smoke, dependency audit and PR traceability also passed on that historical commit. Later commits on this feature branch added code, tests and source-readiness blocks; the historical result is not evidence for those later changes. Use the exact current PR head and its live workflow checks for current validation. All automated data fixtures remain synthetic. No real Mammo-MX/VinDr image has been retrieved or run by CI, no real cohort run has been performed, and no local Windows worker session is claimed.


## E0.32 — Dataset-size-independent storage policy (2026-12-15)

**Decision:** ADR-0039, `docs/decisions/ADR-0039-dataset-size-independent-storage-and-artifact-rehydration.md`.

The architectural objective is to size local raw-image storage by a configured working cache rather than by the full byte size of all registered datasets. The source provider/institution remains authoritative for raw DICOM; OncoPrecision retains stable references, release identity, hashes, governed metadata and provenance, then retrieves authorized assets on demand.

**Already present on the PR #21/#22 feature chain (not merged to main):** persistent asset pointer catalog without PixelData, selective one-image retrieval through the PhysioNet/VinDr provider, SHA-256 content-addressed cache, configurable hard ceiling, LRU eviction, active processing leases, crash reconciliation, safe re-fetch, durable per-image result callback and worker disk guardian. The provider/asset registry is VinDr-specific; there is no equivalent Zenodo ZIP-member range provider for Mammo-MX. Automated validation uses synthetic fixtures only. No real Mammo-MX/VinDr download, real-data processing or measured storage-saving trial is claimed.

**Clarification:** the cache ceiling applies only to temporary raw-image copies. Total local storage also includes metadata/annotations, regenerable feature caches, durable run artifacts, metrics/reports, checkpoints, selected model weights, software and logs. A hypothetical 50.7 GB raw dataset served through a 2 GB cache would mean approximately 96.1% less local raw-image storage than a full raw-image mirror; this is an illustrative calculation, not a measured total-platform saving.

**Not yet implemented as a complete lifecycle:** Mammo-MX Zenodo ZIP-member range retrieval and source-path-independent D1-D4/FCM loaders; independent accounting/quotas for every storage class; cross-pathway feature-cache versioning/retention; automatic post-task eviction of the exact raw-cache working set only after durable artifact and Experiment Registry result verification; automated checkpoint promotion into the local artifact archive and restore/rehydration; complete checkpoint/weight retention policy; measured multi-epoch cache-efficiency benchmarks; and a real authorized-dataset storage-savings pilot. The current cohort FCM cache defaults to RETAIN_UNTIL_PRESSURE; it can be configured to EVICT_AFTER_USE at the loader API, but the orchestrated task does not yet perform a verified end-of-run raw-cache purge after result registration. Durable Experiment Registry artifact references are reused, but do not by themselves provide a generalized archive/restore service.

**Acceptance gate:** demonstrate, on an authorized pilot whose raw dataset exceeds the cache budget, bounded raw-image cache use, exact hash-verified re-fetch, no deletion of active/registered artifacts or selected checkpoints, measured cache hit/miss and transfer/epoch metrics, and a storage report broken down by category. Full objective remains PARTIAL until these criteria pass.


## E0.33 — Cross-platform cleanup of incomplete immutable input snapshots (2026-12-15)

**Integration finding:** the first combined Linux CI run reached the full suite and reported 895 passed, 9 skipped, and one failure in `test_snapshot_cleanup_removes_read_only_files_and_directories`. The failing case left a partial snapshot directory because POSIX unlink/rmdir requires write/execute permission on the parent directory; changing only the read-only child file is insufficient.

**Correction on `integration/merged-platform-runtime-20261215`:** `_remove_snapshot_tree()` now makes both the failed target and its parent writable before retrying the exact failed filesystem operation. Symlink targets are not chmod-followed. The regression test explicitly makes the nested blob directory, workspace directories, root and content files read-only.

**Validation:** source and regression test were updated. Exact-head Linux/Windows CI must pass before this integration checkpoint is considered accepted. This change does not alter snapshot contents, hashes, capture policy or active-run immutability; it only improves deletion of incomplete/failed snapshots during cleanup.


## E0.34 — Foundation interoperability contracts v1 (2026-12-15)

**Source preserved:** PR #15, `docs/foundation-contracts-v1-final`. The following assets are now present on `integration/contracts-v1-20261215` without copying over the newer E0.31 runtime files:
- Normative Dataset, Image, Task, Experiment and Result contracts under `docs/contracts/`.
- Draft 2020-12 schemas under `schemas/contracts/v1/` and packaged byte-identical schema resources under `src/oncoprecision/contract_schemas/v1/`.
- Offline validator `src/oncoprecision/contract_validation.py` and regression suite `tests/test_contract_validation.py`.
- CLI command `oncoprecision validate-contract --input <file.json> [--contract-type DATASET|IMAGE|TASK|EXPERIMENT|RESULT]`.
- Runtime dependency `jsonschema>=4.23,<5`, with packaged schema resources included in the wheel.

The common contracts describe versioned handoffs. They complement rather than replace the existing DatasetRecord/AIME admission, DataCatalog task compatibility, patient-level split, frozen Experiment Bundle, canonical Experiment Registry, execution attestation and task-specific result adapter. Structural contract PASS does not authorize data use, verify patient identity, admit annotations, train a model or establish scientific/clinical validity.

**Integration boundary:** the optional `intake --emit-contracts` Dataset→Image→Task bridge from PR #15 has not yet been ported into the current E0.31 CLI/pipeline. It is a subsequent adapter increment; do not use the existence of the contracts or validator as evidence that this runtime handoff is already connected.

**Validation:** the PR #15 source history and files are preserved as a second parent of the contract integration commit. Exact-head package, validator, CLI and full-suite CI are pending for this integration branch.


## E0.35 — Optional AIME Dataset → Image → Task contract bundle (2026-12-15)

**Implementation branch:** `integration/aime-contract-bridge-20261215`. **Status:** software implementation; exact-head CI pending.

AIME intake now has an opt-in `--emit-contracts` path that reuses the canonical DatasetRecord, completed AIME `DatasetResearchOutput`, canonical DataCatalog and Foundation Contract v1 validator. It emits:
- `contracts/dataset.json`
- one `contracts/images/image-*.json` per image actually admitted and processed by AIME
- `contracts/tasks/task-*.json` for the canonical task catalog, with source/task eligibility and blockers
- `contracts/validation_report.json` and `contracts/bundle_manifest.json`

The Dataset/Image/Task documents and bundle manifest are SHA-256 bound. Their paths are added to the existing `intake_report.json` artifact inventory before the run-integrity sidecar is generated, so the existing independent `intake verify-run` operation also verifies these files. `research_output.json` and the final intake report expose a compact contract-bundle receipt.

**CLI:** add `--emit-contracts` to the existing `oncoprecision intake` command. Optional `--identity-key-version` records only a non-secret version label; optional `--contract-evidence-json` accepts audited literal-boolean gates and non-identifying SHA-256 evidence references. The evidence file, keys and source data remain outside Git.

**Fail-closed semantics:** contract emission does not bypass AIME admission or source/task eligibility. Only images that AIME actually processed are emitted as IMAGE contracts. Dataset/task contracts can correctly report UNDER_REVIEW, BLOCKED or POTENTIAL_AFTER_AUDIT; a structural `bundle_status=PASS` means only that the documents are internally schema/relationship consistent, not that a dataset is legally admitted or train-ready. If the bridge fails, the intake records a failed contract receipt and the CLI returns exit code 2.

**Validation scope:** synthetic DICOM and synthetic rights/evidence fixtures only. This increment does not retrieve real Mammo-MX/VinDr images or train models. It does not mark additional E0.27 edges as runtime-conformance-verified: Dataset/Image/Task documents are emitted artifacts from AIME, not yet a full adapter handoff through every platform module.


**E0.35 compatibility correction:** the bridge now calls the existing DataCatalog using its authoritative `dataset_record_path` interface. The CLI passes the exact DatasetRecord file used by AIME. The bridge reopens that file and compares its parsed record against the in-memory AIME record before evaluating task eligibility; a mismatch fails closed. This avoids introducing a second admission API and prevents the contract layer from evaluating a different DatasetRecord than the one that governed DICOM decoding. Regression tests cover the canonical path and record drift rejection.



## E0.36 — Canonical integration chain through AIME contract bridge (2026-12-15)

**Canonical continuation:** `integration/dataset-size-independent-storage-20261215` (PR #29, Draft), with PR #30's Mammo-MX version correction and PR #31's unified Windows entrypoint layered in separate branches. The preservation sequence is PR #24 (E0.20 + E0.31) → #25 (Foundation Contracts) → #26 (AIME bridge) → #27 (TC04) → #28 (runtime adapters) → #29 (cache/archive) → #30 (acquisition version normalization) → #31 (local Windows operations). PR #23 remains closed unmerged and superseded by PR #24.

**Repository inventory:** 36 branches and 26 PRs at this checkpoint: the original 32 branches/22 PRs plus four `integration/*` branches and PRs #23–#26. No source branch was deleted.

**E0.20 preservation verified in PR #26 tree:** CBIS-DDSM/INbreast audits, original dataset modules/scripts/tests, source-adapter implementations/tests, ADR-0038 reader agreement, and Experiment Registry pathway integration document are all present. The dual module generations still require one canonical API ownership/migration decision with regression coverage; do not remove either implementation prematurely.

**PR #24 validation:** Linux/Python 3.12 896 passed, 9 skipped; Windows/Python 3.14 895 passed, 10 skipped; recorded core static/type/security/build/audit/traceability and CPU model smoke passed.

**PR #25 validation:** recorded core static/tests, Windows, dependency audit, traceability and CPU synthetic smoke passed.

**PR #26 exact-head validation:** HEAD `69745cbda59192764615b17c2e5b7a3c7296dfb6`; continuous code assurance run `49712348214` and CPU synthetic smoke run `49712348228` passed. Its DatasetRecord mismatch fixture uses dataclasses.replace and preserves the frozen record contract.

The active platform registry contains 18 modules and 33 typed edges: 30 non-malignancy edges are RUNTIME_CONFORMANCE_VERIFIED through producer/consumer adapters; three edges touching Malignancy remain BLOCKED_BY_POLICY. The AIME contract bridge remains a governed data-contract increment, not an additional verified runtime edge. 

### Deployment boundary

OncoPrecision is a local-first Python research platform. Hosted Worker deployment, cloud build triggers and provider-specific runtime services are outside the active architecture and are not required for local data intake, cache reuse, model training, artifact retention or validation.

## E0.37 — TC04 NVCE/MLLE added to canonical integration queue (2026-12-15)

**PR:** [#27](https://github.com/angelitous/Oncoprecision/pull/27), Draft. **Branch:** `integration/tc04-pathway-engines-20261215`. **Base:** `integration/aime-contract-bridge-20261215` / PR #26.

The repository now has 37 branches and 27 PRs. PR #27 preserves the original TC04 implementation through a two-parent merge and adds a focused 15-path feature delta to the current PR #26 integration line: versioned NVCE feature catalogue/extraction/perturbation stability, 2D MLLE measurement/geometry, TC04 contracts/handoff docs and targeted tests.

**Preserved source history:** source merge commit `6666d909f3b4c979308fe8f238a8dfacb0c5daa2` has parents `4fa31221b71b32219792292594e2e66fa2ab14db` and original TC04 head `4c625c1c6693a41ae39e3e0532cf951125b504ce`. Synchronization merge commit `fbd9c2b5320a1100ca342bbcd74715f1c1557763` first synchronized the old TC04 head. A second merge commit `93818a8fd4e0a9c040d29cf5ab9e53bc1e0f7973` now uses finalized PR #26 head `89935336a9579df8496aa359d7c294feb2e9338a` as first parent and prior TC04 sync head `fbd9c2b5320a1100ca342bbcd74715f1c1557763` as second parent.

**Integration synchronization:** TC04 is synchronized to finalized PR #26 head `89935336a9579df8496aa359d7c294feb2e9338a` by latest merge commit `93818a8fd4e0a9c040d29cf5ab9e53bc1e0f7973`; its first parent is the AIME bridge and second parent is prior TC04 sync head `fbd9c2b5320a1100ca342bbcd74715f1c1557763`. A direct compare reports zero commits behind and exactly 15 TC04-specific paths. GitHub's 320-commit count reflects ancestry, not 320 unique feature changes.

**Scientific limits:** NVCE features are descriptors, not tissue/pathology truth or calibrated uncertainty. MLLE measurements are 2D; millimetres require validated PixelSpacing/geometry; no 3D tumour volume is inferred.

**Validation:** PR #27 current head `4f761f7dac52b3de8c1417dfb8459adc3874ec22` is synchronized to PR #26 HEAD `69745cbda59192764615b17c2e5b7a3c7296dfb6`; exact commit CPU synthetic smoke `49713249987` and continuous assurance `49713249996` passed.


## E0.38 — Full non-malignancy runtime wiring and research-space specification (2026-12-15)

PR #28 adds explicit producer/consumer adapters on the canonical IntegrationRuntime without replacing AIME, DataCatalog or Experiment Registry owners. The 17 existing software modules are retained and a separate research_space_infrastructure specification-only module is added, for 18 registry modules and the same 33 dataflow edges.

Connection conformance: 30 edges are verified through both producer and consumer adapters; three Malignancy edges are blocked by policy. Data Intelligence produces annotation_set and patient_split from the canonical SPATIAL_MANIFEST after AIME record/version binding, rights/admission gates, signed asset review and patient-grouped split validation. Malignancy remains BLOCKED, has no runtime adapter, and is excluded from active Evaluation inputs.

Runtime path: AIME admission → DICOM representation → scanner metadata characterization / technical QC → ROI candidate and BCQE → NVCE / MLLE → full-field Detection gate → uncertainty / QC → Evaluation gate → Experiment Registry receipt boundary → research dossier. Detection and Evaluation correctly return NOT_AVAILABLE without a frozen model and adjudicated reference. No real patient cohort or clinical result is claimed.

The physical workspace is specified as a separate cross-cutting facility layer: secure compute, restricted data/artifact storage, review/reporting, utility/network/backup prerequisites and a separately licensed phantom/physics QA environment. Site survey, actual electrical/HVAC capacity, room dimensions, shielding, purchase and commissioning are not yet established.


## E0.39 — Storage reuse, accounting and artifact rehydration (2026-12-15)

**Implementation branch:** `integration/dataset-size-independent-storage-20261215`, stacked on PR #28.  
**PR:** #29, Draft; not merged into `main`.

The raw DICOM working set is now governed by a configurable hard cache ceiling rather than full dataset size. The worker defaults to `RETAIN_UNTIL_PRESSURE`, retaining verified images for reuse while the working set fits; `EVICT_AFTER_USE` is available explicitly. Persistent counters record cache hits/misses, provider bytes downloaded, bytes evicted and eviction count.

A local content-addressed archive holds `REUSABLE_FEATURE`, `DURABLE` and `SELECTED_CHECKPOINT` artifacts outside Git. Selected checkpoints carry explicit selection metadata and restore only after object-hash and experiment/run checks. `storage-report` separates the configured catalog, governance files, optional local source-original root, raw cache, cache index, queue, Experiment Registry, run artifacts, and optional feature/log/backup/archive roots; it reports only configured locations, not all system storage. The Mammo-MX cohort loader reads source DICOMs from an admitted local data_root; the cache is an additional working copy and does not remove those originals.

**Example arithmetic only:** a hypothetical 50.7 GB raw-image mirror compared with a 2 GB raw-image cache is approximately 96.1% less local raw-image storage. This is not measured platform consumption. Features, annotations, metrics, durable run outputs, checkpoints, software and logs require separate capacity/retention decisions.

**Exact-head validation (PR #29 code head `d34916952bdb5c082b613e4d0361244b646317bb`, parent `d73122ed8b44416861faeab4bbb552eecb9f3f6f`):** GitHub Actions push run `49615723366` and pull-request run `49615736825` completed successfully. Linux Python 3.12: 962 passed / 9 skipped (971 collected); Windows Python 3.14: 961 passed / 10 skipped (971 collected). Ruff passed; MyPy passed; Bandit completed without blocking findings (one existing B324 `nosec` warning); compileall, source/wheel build, clean wheel installation and CLI smoke passed; production dependency audit passed; TorchVision CPU synthetic smoke passed; PR traceability inspected all 29 changed paths and passed. The pull-request run validated merge ref `6403ed5` with PR head `d349169`. PR #29 remains Draft and unmerged; PR #28 remains Draft as its parent integration PR. No real dataset was downloaded, no real cache-capacity or throughput benchmark was performed, no selected checkpoint was archived from a real model, and no remote archive/PACS connector was enabled. The physical research space remains SPECIFIED_ONLY.


**Cohort loader reuse:** PR #29 also wires RETAIN_UNTIL_PRESSURE / EVICT_AFTER_USE into the Mammo-MX patient-balanced feature loader. The training-feature pass and subsequent train/validation image-summary pass now share verified cached image copies by default; cache hits/misses/evictions are checked in a synthetic integration fixture. Mammo-MX source images still originate from an already local governed volume. This does not establish VinDr patient-level streaming training; that remains blocked pending verified longitudinal grouping.


**Storage hardening follow-up:** PR #29 adds mandatory source/transform/configuration provenance to reusable feature writes and mandatory validation-selection evidence to all selected-checkpoint writes, including direct byte writes. The storage report includes optional source-data, feature-cache, software/log and backup roots without creating an uninitialized artifact archive. The code is included in the exact-head CI result recorded above.


**Post-review storage hardening commit:** `d73122ed8b44416861faeab4bbb552eecb9f3f6f` moves retention-provenance checks before object-store writes for both byte and file APIs and tests that rejected feature/checkpoint writes leave no orphaned objects. It is the parent of exact branch head `d349169`; both the pre-write checks and rejection/no-orphan tests are covered by the passing exact-head suite recorded above.


## E0.40 — Canonical Mammo-MX Zenodo acquisition manifest version (2026-12-15)

**Implementation:** PR #30, branch `fix/mammo-mx-canonical-version-20261215`, head `5bb1d6dc4c3507a1daef08a01b21dd97fb14a4bc`; stacked on PR #29 / `integration/dataset-size-independent-storage-20261215`.

The Mammo-MX acquisition adapter now canonicalizes the Zenodo metadata version by trimming surrounding whitespace and removing only an optional leading `v`/`V` prefix (including whitespace immediately after the prefix) before comparing it with `EXPECTED_VERSION`. The canonical value is returned in the record and persisted in the acquisition manifest. Unexpected versions remain blocked; no archive/version identity or checksum gate is relaxed.

Regression coverage includes accepted/rejected version forms and a mocked Zenodo metadata response verifying that the written manifest contains the canonical version. The integration-style test uses a temporary output directory. No real Zenodo payload was downloaded, no dataset/DICOM was accessed, and no training workflow was run by this change.

**Exact-head CI observation before the documentation-contract correction:** Windows Python 3.14 full tests, static analysis/package smoke, production dependency audit, and CPU synthetic detector/U-Net smoke completed successfully. The PR traceability job failed because this source change had not yet updated this state document, the master pipeline document, and the master validation matrix in the same PR. The documentation-contract correction is now included in this PR; fresh exact-head PR checks must complete before this increment is promoted. No merge to `main` is implied.


## E0.41 — Unified Windows local runtime entrypoint (2026-12-15)

**Implementation branch:** `feat/local-deployment-entrypoint-20261215`, stacked on the Mammo-MX acquisition correction PR #30 and the PR #29 local-first storage integration.

Added `scripts/windows/Start-OncoPrecision.ps1` as one operational entrypoint over existing runtime owners. It reuses the repository `.venv`, the existing Python package and training adapter catalog, `src/oncoprecision/datasets/streaming_cli.py`, `scripts/training_orchestrator.py`, and the existing Task Scheduler installer. It does not introduce a second queue, cache, Experiment Registry, storage service, training engine or scheduled-task implementation.

Actions provided:
- `Setup`: install the editable package with development dependencies in the existing `.venv`; optional remote-data, training and detection extras require explicit switches. The existing environment is not deleted or replaced.
- `Check` / `Catalog`: validate core imports/package consistency and list the existing training adapters.
- `QueueStatus` / `StorageReport`: delegate to the existing streaming CLI using a private worker config outside the repository.
- `WorkerOnce` / `WorkerForeground` / `InstallWorkerTask` / `StopWorkerTask`: delegate to the existing per-image streaming worker and existing Windows task installer.
- `RunMammoMX`: dispatch only the existing `bcqe-unsupervised-composition` adapter against canonical dataset ID `mammo-mx-17740027`, requiring the admitted local data/manifest/record, evidence file, active Experiment Registry ID, exact frozen bundle, run root and the already-provisioned `ONCOPRECISION_IDENTITY_KEY` environment variable.

The remote per-image streaming worker and the local Mammo-MX cohort trainer remain separate execution paths. The worker is not represented as cohort training. The Mammo-MX action does not create or regenerate a split, protocol, experiment or registry; the existing orchestrator validates those inputs.

The example `examples/mammo-mx-cohort-run.config.example.json` contains placeholders only. It is not a local data admission, accepted DatasetRecord, active experiment or runnable study configuration. Private configs and governance evidence stay outside Git. Setup does not download datasets or start training.

**Validation boundary:** the prior PR #31 exact head passed continuous code assurance and CPU synthetic smoke (runs `49712560300` and `49712560198`). The synchronized head still needs fresh exact-head CI. No local Windows install, Task Scheduler start, authenticated provider workflow, real DICOM processing or real cohort training is claimed. Hybrid institutional deployment and clinical use remain unapproved.


## E0.42 — Mammo-MX metadata-only source verification (2026-12-15)

**Implementation:** `scripts/acquire_mammo_mx.py --metadata-only`, exposed through `scripts/windows/Start-OncoPrecision.ps1 -Action AcquireMetadata`.

The existing Mammo-MX downloader now supports a metadata-only mode. It selects only Zenodo `Metadata.csv`, verifies the pinned record ID, DOI, canonical version, CC BY 4.0 license and publisher MD5, downloads only that 1.2 MB source metadata file, validates the CSV schema/non-empty unique ImageID values and records local SHA-256 provenance in `mammo_mx_acquisition_manifest.json`. The output explicitly records `acquisition_mode=METADATA_ONLY`, `selected_cohorts=[]` and `dicom_payload_acquired=false`.

The implementation reuses the existing downloader, source pinning, resume, digest and manifest code. It does not add another acquisition service. It neither requests cohort ZIPs, extracts archives, reads DICOM pixels, performs AIME intake, creates a DatasetRecord, creates a patient split, nor starts training. Metadata and manifests remain outside Git.

The unified Windows launcher exposes `AcquireMetadata` and defaults to `%LOCALAPPDATA%\OncoPrecision\datasets\mammo_mx\17740027`; an explicit `-DataRoot` can select another external path.

**Validation added:** mocked Zenodo record selection asserts that metadata-only mode selects only `Metadata.csv`; an acquisition test asserts that no ZIP or DICOM directory is produced and that the manifest is explicitly metadata-only; invalid empty-cohort and extraction combinations fail closed; Windows entrypoint contract test covers the new action.

**Initial local preflight (before acquisition):** no Mammo-MX source files, acquisition manifest, DatasetRecord, task manifest, cohort audit report or DICOM directory were present; the AIME identity key was not available in the process environment. The BCQE FCM protocol remained `DRAFT`, and task/dataset eligibility returned `NEEDS_EVIDENCE` with six unsatisfied governance gates. **Operator-confirmed live metadata-only acquisition (2026-12-15):** `MAMMO_MX_METADATA_ONLY=PASS` for Zenodo record 17740027 / DOI 10.5281/zenodo.17740027 / version 1.0.0 / CC BY 4.0; the pinned Metadata.csv was acquired and passed publisher checksum/local integrity verification; the script reported 13,659 metadata rows and 13,659 unique ImageID values. The acquisition manifest was written locally outside Git. No cohort ZIP or DICOM payload was downloaded and no training was started. The local SHA-256 and exact manifest digest have not yet been copied into a privacy-safe external receipt, so no digest value is published here.

**Outstanding gates:** source-file/DICOM integrity, rights review, local authorization, privacy/de-identification review, patient HMAC linkage, patient-grouped partition verification, complete B0–B6 archive coverage, frozen FCM protocol, active Experiment Registry run and exact evidence-bound bundle. The Zenodo CC BY 4.0 record is source-license evidence only; it does not establish institutional authorization or local privacy approval.

No real Mammo-MX DICOM has been downloaded or processed, no cohort training has run, and no scientific/clinical performance result is claimed.


## E0.43 — Local Mammo-MX AIME admission-draft preparation (2026-12-15)

**Implementation:** `scripts/prepare_mammo_mx_admission.py`, exposed as `Start-OncoPrecision.ps1 -Action PrepareAdmission`.

This revalidates the metadata-only acquisition manifest and actual local `Metadata.csv`: exact Zenodo record/DOI/version/license, only `Metadata.csv` in scope, no selected cohort archives, no DICOM payload, exact byte size, publisher MD5 and manifest-linked SHA-256. It requires non-empty unique ImageID counts and rejects a metadata-only receipt that claims DICOM acquisition or training. It writes a local DatasetRecord draft and a privacy-minimized source receipt containing metadata/manifest hashes and aggregate row counts, never CSV rows or ImageIDs. Both files are outside Git and existing governance files are never overwritten.

The resulting DatasetRecord intentionally retains `validation_status=PENDING`, academic/commercial permissions UNKNOWN, rights holder and permitted-use terms UNKNOWN, consent/ethics UNKNOWN and de-identification UNKNOWN. Its derived admission status must be `REQUIRES_REVIEW`; the action fails if it computes any other state. The action does not perform AIME DICOM intake, approve source rights or local authorization, verify pixel privacy, create patient HMAC linkage/splits, set evidence gates or permit training.

**Tests added:** synthetic metadata-only fixture validates local MD5/SHA-256 checks, the REQUIRES_REVIEW state, non-overwrite behavior, row/unique-ID consistency and rejection of a non-metadata-only manifest. Windows launcher delegation test covers the new action.

**Local execution status:** not yet run by the operator; only the preceding live metadata-only acquisition is confirmed. No DICOM payload or training is claimed.


## E0.51 — GitHub-first solutions ledger and full MVP hospital-prototype delivery (2026-12-16)

**Owner clarification:** the product scope was already defined in MVP 0.1. This record does not create a new MVP, remove phases or reduce the intended product to a synthetic-only vertical slice. The target remains the complete integrated MVP 0.1, governed by docs/product/MVP_0_1_BUILD_SPEC.md, P0–P15 phase instructions, docs/architecture/MASTER_PIPELINE_AND_PHASES.md, docs/integration/MASTER_CONSOLIDATION_PLAN.md, docs/validation/MASTER_VALIDATION_MATRIX.md and docs/product/MVP_EXECUTION_BACKLOG.md.

**Delivery direction:** deliver the most functional integrated OncoPrecision research prototype possible for hospital technical/research evaluation. Owner-selected implementation route: API-first local/hybrid interface, integrated scope, speed as execution priority. API-first is the integration/access method; it does not supersede or narrow P0–P15, MVP-0A–MVP-0E, or the separate patient-image and equipment/phantom pathways.

**Integration policy:** continue the canonical PR/branch consolidation sequence and preserve existing implementations. Reuse current DatasetRecord/governance, AIME, DataCatalog, IntegrationRuntime, Experiment Registry, storage/cache, training adapters, scanner/physics, ROI/BCQE/NVCE/MLLE, detection, uncertainty/QC and evaluation owners. Do not create a competing registry, DICOM reader, trainer, cache or parallel pipeline. A source module is integrated only after its producer/consumer handoff, result-artifact receipt, tests and exact-head CI are verified. Keep unavailable modules explicitly BLOCKED/NOT_AVAILABLE rather than inventing outputs.

**Hospital demonstration boundary:** produce a runnable local package with the MVP research dossier/viewer/API, reproducible case workflow, module-level evidence, deployment/runbook, security/privacy controls and a transparent validation matrix. It is for retrospective technical/research evaluation and collaboration discussions only; it is not a medical device and not for clinical decision-making. Clinical deployment requires separate institutional, regulatory, quality-system and clinical-validation pathways.

**GitHub delivery rule:** GitHub is the durable source of truth for all project code and publishable generated results. Canonical code remains in src/, scripts/, tests/, schemas and workflows. solutions/ indexes each MVP workstream, integration, experiment, benchmark, validation and hospital-demo deliverable with source commit/PR, commands/configuration, environment, dataset/version/license, protocol/split, hashes, tests/CI, results/denominators, artifacts, limitations and next gate. No task is delivered until publishable files are pushed and the remote SHA is checked.

**Artifact publication:** upload public/redistributable data, reports, metrics, results and binaries where their exact license/attribution and GitHub storage constraints permit. Use GitHub Release/LFS or a documented reproducible source/checksum for large assets. The security exclusions are authentication tokens, passwords, private signing keys and HMAC/identity secrets; uncertain redistribution terms must be resolved before re-hosting. Any artifact not uploaded must have an explicit location/reason/checksum in its solution record.

**Immediate execution authority:** use the existing integration roadmap Gates 0–8 and MVP phase gates. The first hospital package must include all modules that are genuinely implemented and integrated, all available research/physics tools in their correct separate pathway, and explicit status for unfinished/blocked stages. Synthetic runs are necessary software-conformance evidence but do not replace eligible public/authorized real-data evaluation required by the MVP.

**Acceptance authority:** the existing MVP specification and phase instructions remain authoritative. This record governs GitHub evidence delivery and the owner-confirmed API-first integration route only.


## E0.56 — current integration stack and local runtime delivery evidence (2026-12-16)

**PR #27:** current head 4f761f7dac52b3de8c1417dfb8459adc3874ec22; exact commit assurance and CPU synthetic smoke passed (49713249996 / 49713249987).

**PR #28:** current head 62c0d54317a1d93baddfa29230952bfcc192de2b; exact-head PR assurance/smoke and push assurance/smoke passed (49713532106, 49713532015, 49713523266, 49713523251). The 30/33 runtime graph and three Malignancy policy blocks are unchanged.

**PR #29:** current head a2b0ee2e0aed53fd7e987ca2eba5727427ce6b03; assurance and CPU smoke were still running at latest poll (49713860960 / 49713860992). The prior head's passing CI does not certify this sync commit.

**PR #30:** current head a81089d2e18bbbb372534daad72595d700733587, synchronized to PR #29. The prior head 78563ff201117a5048e3fab3c5b33231f980bd2d passed assurance/smoke (49641184175 / 49641184167); current head needs fresh checks.

**PR #31:** the prior head 0ad5f6c624d4ab6b19752984dd3a01227d21388f passed assurance/smoke (49712560300 / 49712560198). This branch is now synchronized onto PR #30 current head a81089d2e18bbbb372534daad72595d700733587; the new head requires fresh validation.

The local metadata-only acquisition was operator-confirmed on 2026-12-15: 13,659 Metadata.csv rows and 13,659 unique ImageID values were verified, with no cohort ZIP or DICOM download. The generated metadata receipt and private DatasetRecord draft remain local; the DatasetRecord is intentionally PENDING / REQUIRES_REVIEW. Rights, privacy, ethics, consent, de-identification, patient linkage, partition and experiment gates remain unresolved. No DICOM image processing, training, clinical performance or hospital deployment is inferred.

## E0.57 — Mammo-MX B0 privacy forensics, secure derivation and pixel-review evidence (2026-12-16)

**Scope:** 20-image B0 pilot only. The work is a source-governed research derivative and privacy-screening workflow; it does not admit the complete Mammo-MX dataset or clear the derivative for external release/training.

**Header-only privacy audit v2:** 20/20 DICOM headers parsed. The audit counted 80 private-creator reservation elements, 772 private data-element instances across 39 distinct private-tag kinds, zero files with unmapped private blocks, and two invalid optional `InstanceCreatorUID (0008,0014)` values in two files. It separates root attributes from nested sequence items and exports aggregate classifications/counts, not raw identity values, raw UIDs, private-creator strings or private-element values. In this header audit, `PixelData` was not read or decoded and source files were not modified. A header `BurnedInAnnotation=NO` remains a source declaration, not proof of visually clean pixels.

**Secure B0 derivative:** 20 source instances were matched to 20 B0 metadata IDs and 20 derived copies were created. The report records 88 UID mappings, removal of 772 private elements, 320 identified elements and 160 Type 2 attribute emptyings; original source-file hashes were verified unchanged. Pixel payload bytes were read for integrity comparison and were byte-identical in all 20 derivatives; pixel decoding was not performed by the derivation and no pixel payload was modified. The derivative retains `PatientIdentityRemoved=NO`; patient linkage remains unresolved, patient-level splits are blocked, training is false, clinical use is false, and DICOM IOD/PS3.15 conformance is explicitly not claimed.

**Local pixel-review submission:** the offline gallery decoded only the 20 derived copies, with GDCM; no preview, DICOM, reviewer identity, per-image ID or free-text note was published. The aggregate submission reports 20 pseudonymous images and four structured privacy decisions marked `NO` for every image. It records that the free-text word “yes” was entered by mistake and that the reviewer clarified the structured decisions were all `NO`; this clarification does not change those decisions. However, reviewer authorization is self-attested only, independent authorization is not verified, and the exact derived-manifest match is `NOT_VERIFIED_IN_THIS_SESSION`. The aggregate decision therefore remains `VISUAL_SCREEN_SELF_REPORTED_CLEAR_PENDING_MANIFEST_MATCH_AND_GOVERNANCE`; training and clinical use remain false. This is not institutional clearance or a Clean Pixel Data/PS3.15 conformance finding.

**Current validation:** the prior PR #32 head `da049f5058adcb4440a2c9d84c9a0a31a011be88` passed continuous assurance (`49710572455`) and CPU synthetic smoke (`49710572436`). Those checks predate the synchronization with the current PR #31 head `61a983b52732833d3606fc4b6d6729cef504278a`; the new two-parent head requires fresh exact-head CI before promotion. The local B0 audit/derivation reports are aggregate research evidence only. No B1–B6 acquisition, full-dataset admission, patient-level linkage, training, equipment acceptance or clinical use is claimed.


## E0.58 — Sequential dataset/task campaign orchestration (2026-12-16)

**Implementation branch:** `feat/automated-dataset-training-campaign-20261216`, based on PR #32 checkpoint head `4e20fcb6e0219dd3ba9b01901d0e2430c4faf79a`.

Added `src/oncoprecision/training/campaign.py` and `scripts/dataset_campaign.py` to orchestrate the existing canonical Data Catalog, task/dataset compatibility registry, training-adapter registry, AIME DatasetRecord gate and task-specific `scripts/training_orchestrator.py`. The controller enumerates all six registered dataset profiles and all 18 registered dataset/task bindings in catalog order, evaluates each independently and dispatches eligible/configured jobs one process at a time. It does not create a second training orchestrator, source registry, dataset downloader or Experiment Registry.

The campaign has a read-only `plan` mode and an explicit `run` mode. Dataset and task evidence must be JSON literal booleans; every record/evidence/source/output path is supplied through a private configuration outside Git. Each job uses its own source manifest, patient-grouped split, frozen protocol, output directory, model family and task-specific parameters. Existing adapters remain authoritative. A task that is incompatible, audit-only, partially implemented, missing evidence or missing local inputs is reported as BLOCKED/PENDING/NOT_CONFIGURED and is not dispatched. A prior task failure can be configured to continue to the next task.

**Current task-specific routing:**
- Mammo-MX: the D1-D4 reader-density CNN is a scientifically compatible auxiliary task, and B0/B1 FCM remains exploratory, but both campaign pairs are blocked by IMPLEMENTED_AUDIT_ONLY. Existing cohort trainers still require a complete local DICOM tree; no Zenodo ZIP-member range provider or source-independent cohort DataLoader exists. Exploratory opt-in does not bypass this source block. It does not route density labels to tissue masks, anatomy or lesion detection.
- VinDr-Mammo: source/reader-box audit only; detector training remains blocked while source-specific patient identity and train-ready spatial adapter are unresolved.
- CBIS-DDSM and INbreast: independent source/rights/coordinate/participant audits remain required; source adapters remain audit-only, so candidate detection/lesion tasks do not dispatch.
- Local expert-mask cohort: separate U-Net tasks can dispatch only after local cohort admission, dual-reader target-specific masks, adjudication, patient linkage and frozen protocol exist. Whole-breast, pectoral, tissue-component and lesion masks are separate runs.
- Phantom/repeat blocks: remain on the separate physical metrology workflow; they are not ML training inputs.

**Not yet complete:** Mammo-MX's DatasetRecord remains `PENDING / REQUIRES_REVIEW` and its source profile is `IMPLEMENTED_AUDIT_ONLY` for cohort execution. No real dataset campaign or model training was started by this change. BCQE FCM has an existing Experiment Registry result binding; density, detector and U-Net task-result registration is not yet uniformly integrated. No source-image download, DICOM processing, clinical validation or permission change is claimed.


## E0.59 — Selective Mammo-MX ZIP-member retrieval over HTTP Range (2026-12-16)

**Implementation:** Draft PR #36, stacked on E0.58 / PR #35. The focused delta adds `src/oncoprecision/datasets/zenodo_zip_ranges.py` and `tests/datasets/test_zenodo_zip_ranges.py`.

The provider resolves the pinned Zenodo record 17740027 metadata, checks record DOI/version/license and the published MD5 for the selected cohort archive, then opens the archive as a seekable HTTP Range-backed file. Each request must return HTTP 206 with an exact `Content-Range` and total archive size. The in-memory range-block LRU is bounded; HTTPS Zenodo origins and redirect destinations are allowlisted. Python `zipfile` handles ZIP/ZIP64 central-directory and member streaming without downloading/extracting the full archive.

A caller requests one exact member path. The provider rejects traversal/absolute paths, duplicate names, directories, symlinks, encrypted entries and unsupported compression. It streams only that member to a temporary staging file, verifies DICOM-identifying preamble/extension, exact uncompressed size, ZIP CRC and SHA-256, then admits the object into the existing `BoundedAssetCache` with a pinned lease. The caller must release that lease only after durable result and Experiment Registry verification; temporary staging bytes are removed on success or failure.

**Validation boundary:** tests use synthetic ZIP bytes and mocked HTTP Range responses. They cover strict range behavior, bounded block caching, path handling, archive identity, duplicate members, cache capacity/lease behavior and CRC rejection. Real Zenodo HTTP Range behavior, exact archive member naming and a controlled source-member retrieval have not yet been executed. No full archive download, cohort extraction, DICOM cohort audit, model training or clinical validation was performed.

**Still blocked / next work:** the provider is not yet integrated into `audit_mammo_mx`, the patient-HMAC locator index, the D1-D4 or FCM DataLoaders, sealed-test late resolution, durable run/Experiment Registry handoff or automatic raw-cache purge. Mammo-MX remains `IMPLEMENTED_AUDIT_ONLY`; its DatasetRecord remains `PENDING / REQUIRES_REVIEW`. PR #36 is Draft and must pass exact-head CI before any integration/promotion.


## E0.60 — Mammo-MX remote lifecycle integration increment (2026-12-16)

Draft PR #36 now extends the range provider into a private source lifecycle while reusing the existing AIME patient HMAC, `BoundedAssetCache`, `MammoMXCohortFeatureDataLoader`, and Experiment Registry:

- `MammoMXRemoteLocatorCatalog` persists HMAC asset/patient identifiers, cohort labels, dimensions, archive checksums/CRC/size and AES-256-GCM encrypted ZIP member paths + raw source patient tokens. It never stores DICOM pixel bytes or plaintext member paths/tokens. The remote manifest contains HMAC IDs and aggregate metadata only.
- `build_mammo_mx_remote_locator_index()` resolves the pinned Zenodo archive catalogue and reconciles every metadata ImageID to one archive member using central-directory byte ranges. It rejects duplicates, missing/unmapped DICOM entries, cohort/archive disagreement, unsupported compression and invalid lengths. This stage reads ZIP directory metadata, not member pixels; it does not claim member CRC verification until a selected member is streamed.
- FCM's patient pseudonym function now delegates to AIME's canonical `patient_pseudonym_from_source_token()`, preventing independently derived patient IDs and group leakage across AIME/FCM.
- FCM cohort loading accepts a remote source context and uses the existing bounded cache under a lease for TRAIN and VALIDATION. The local-tree loader remains available. Remote TEST is never requested by FCM.
- The D1-D4 density trainer supports the same remote source and cache leases. The local source resolver now resolves only TRAIN+VALIDATION before training; TEST files are not hashed, resolved or loaded until after the best validation checkpoint and sealed-test receipt have been written. Remote TEST retrieval is blocked until the one-time receipt binds the frozen split, best model and configuration.
- Both remote pathways emit a source task receipt containing per-asset source/pixel SHA-256, ZIP size/CRC and task/protocol/configuration bindings. The task source only evicts assets it successfully decoded and verified.
- The canonical orchestrator accepts a private remote locator DB and environment-supplied HMAC/AES keys. FCM result registration remains on the current Experiment Registry path. Density now emits the protocol/runtime/seed/configuration/metrics/sample-size/artifact contract required by the generic Training Result Adapter; its orchestrator path archives the selected validation checkpoint in the existing LocalArtifactArchive before Registry registration. Raw-cache purge is gated on `REGISTERED_AND_VERIFIED` plus `result_evidence.status=PASS`.

**Verification boundaries:** these are code paths and synthetic tests, not a real cohort run. No full ZIP download, DICOM cohort retrieval, image training, patient linkage adjudication, privacy authorization or clinical validation has been performed. DatasetRecord remains PENDING / REQUIRES_REVIEW and source profile remains IMPLEMENTED_AUDIT_ONLY. The source remains non-dispatchable until institutional rights/privacy and data admission gates are independently satisfied. PR #36 is Draft; the integration must pass exact-head Linux/Windows/security/traceability/CPU smoke checks before promotion.


**Failure and retry hardening:** a DICOM member whose decode/feature processing raises is no longer retained warm in the raw cache. The source context releases its lease first, then evicts that asset. A later retry must rehydrate via the same AES-GCM locator and pass the same ZIP CRC/size/SHA checks. This is a cache-lifecycle behavior covered with synthetic tests, not a real network retry benchmark.


**Sealed TEST final hardening:** the one-time receipt now binds the split-manifest digest, validation-selected checkpoint, exact model configuration, frozen protocol digest and code commit/tree. The source records a transactional one-time claim for each TEST asset before either a cache hit or a remote range request; a repeated open is rejected. This is a software access control, not an independent external WORM or institutional authorization control.


## E0.61 — Metadata-only project memory and bounded context recovery (2026-12-16)

**Purpose:** preserve a compact, current understanding of the engineering/research state without loading the entire repository history or duplicating existing registries. GitHub remains the durable source of truth. The project-memory layer is a navigation/retrieval index only.

**Implementation branch:** `feat/mammo-mx-zenodo-range-provider-20261216`, stacked within Draft PR #36. The project-memory increment adds:

- `src/oncoprecision/project_memory.py`: metadata-only catalog generation, source-hash verification, bounded search/excerpts, explicit record retrieval, bounded active-context response, and append-only session checkpoints linked by SHA-256.
- `docs/memory/ACTIVE_CONTEXT.json`: compact workstream capsule with current state, what is implemented, durable decisions, blockers, next actions, and canonical source pointers.
- `docs/memory/README.md`: retrieval rules, command reference, checkpoint contract, and session-resume procedure.
- `tests/test_project_memory.py`: regression coverage for catalog scope, source adapter discoverability, exclusion of raw payloads/weights, token-bounded search/context, checkpoint integrity and stale-source detection.

**Non-duplication:** the layer points to existing DatasetRecord/governance, DataCatalog, Research OS evidence/source registries, pathway/protocols, ADRs, master validation matrix, source code/tests and Experiment Registry. It does not create another owner for datasets, evidence, experiments or results.

**Context policy:** the first context read bootstraps a missing metadata catalog; default active context is capped at approximately 1,200 tokens, including the resumable active research analysis; targeted retrieval defaults to 2,400 tokens and has an 8,000-token hard limit. Full source documents are not copied into the catalog. Each index entry holds a stable path ID, kind, title, short summary, headings, compact body-derived keywords, tags, byte/line counts and SHA-256. A stale source blocks search/show evidence retrieval and requires index regeneration.

**Data boundary:** DICOM/image payloads, patient-level exports, model weights/checkpoints, run directories, caches, signing/identity keys, passwords and tokens are not indexed. Documentation, registries, code/tests, contracts, examples and integration solutions are indexable; the `reports/` tree remains excluded because privacy/audit reports may carry UIDs or sensitive derived metadata. Source adapters under `src/oncoprecision/datasets/` remain discoverable.

**Checkpoint contract:** the initial project-memory checkpoint is committed in `docs/memory/CHECKPOINTS.jsonl`; each session checkpoint records concise completed work, decisions, blockers, next actions, source refs, Git branch/commit, a timestamp, and the prior record hash. The checkpoint log is append-only and hash-chain verified. The active capsule is excluded from its own metadata index so checkpoint updates do not make the index self-stale.

**Validation boundary:** implementation and regression tests are committed; exact-head CI for the final branch head remains to be verified. This project-memory mechanism does not itself validate science, data rights, patient linkage, privacy, clinical performance or deployment readiness. It must not convert a planned or synthetic action into a VERIFIED real-world result.
