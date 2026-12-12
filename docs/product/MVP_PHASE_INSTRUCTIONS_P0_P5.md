# MVP 0.1 — Phase instructions P0–P5

This guide gives implementation tasks for Research OS, Data Intake, AIME, Physics/Scanner/Equipment QA, Image QC and ROI/Anatomy. Follow the shared contracts and release rules in \`MVP_0_1_BUILD_SPEC.md\`.

---

## P0 — Research Operating System

### Objective
Ensure every engineering effort begins with a research question, evidence, a bounded pathway, reference standard, endpoint and acceptance rule.

### Build instructions
1. Create one folder per pathway under \`docs/research/pathways/<id>/\`.
2. Add:
   - \`QUESTION.md\`: problem, population/image domain, intended research use, why existing methods are insufficient.
   - \`EVIDENCE.md\`: primary paper/standard/dataset sources, version/date, exact claim supported, evidence level VERIFIED/SUPPORTED/HYPOTHESIS.
   - \`PATHWAY.md\`: acquisition/biology/physics mechanism → observable data → algorithm → output → downstream consumer.
   - \`DATA_AND_REFERENCES.md\`: dataset, license, patient linkage, annotation, pathology and exclusions.
   - \`PROTOCOL.yaml\`: hypothesis, primary/secondary endpoints, patient split, metrics, statistical plan and stop rules.
   - \`DECISIONS.md\`: alternatives, selected method, cost/compute/privacy risks and revisit trigger.
3. For an algorithm pathway, draw both the data flow and failure flow. Specify what happens if metadata/labels/physical parameters are unavailable.
4. For every claim, record whether it is measured in this repository, supported by an external source, or still a hypothesis.
5. Link each pathway to file paths, module names, test names and validation-matrix IDs.

### Acceptance
- No new model is trained before a dataset/reference and patient-level split are specified.
- No new physical metric is promoted without its measurement equation, units, assumptions, traceability and uncertainty.
- A hypothesis cannot be marked VERIFIED by a design document.
- ADR, protocol, master pipeline and \`docs/STATE.md\` agree after each scope change.

### Output
A pathway specification and preregistered experiment that an engineer can implement without reconstructing intent from chat.

---

## P1 — Data Intake & Governance

### Objective
Know what each dataset contains, what use is permitted and how a patient/exam/image/finding maps across files.

### Preserve existing implementation
Use \`src/oncoprecision/governance/\` and \`src/oncoprecision/intake/\`. Preserve the typed dataset registry, atomic JSON persistence, SHA-256 manifest, duplicate grouping, HMAC pseudonyms, privacy report and fail-closed academic-use gate. Do not create a parallel registry.

### Build instructions
1. Add source adapters under \`src/oncoprecision/intake/adapters/\`:
   - one adapter per source schema;
   - one canonical normalized output model;
   - explicit source/version/license metadata;
   - source-specific annotation and label semantics.
2. Canonical hierarchy:
   \`Dataset → PatientReference → StudyReference → SeriesReference → InstanceReference → ImageReference → FindingAnnotation → ReferenceOutcome\`.
   One patient can have multiple studies, views, breasts and lesions. Do not collapse these into a single row.
3. For each dataset audit:
   - source record/version and license text;
   - permitted academic/commercial/redistribution uses;
   - patient/exam/image identifiers and linkage;
   - view/laterality and manufacturer fields;
   - original/processed representation;
   - finding annotation type (box, contour, point, image-level label);
   - BI-RADS semantics;
   - pathology outcome and exact lesion linkage;
   - missingness and duplicate semantics.
4. Use the HMAC secret from protected local configuration to create pseudonyms. Never place the secret in the repository or CI logs.
5. Add a dataset manifest with aggregate counts and hashes. Never serialize original patient/Study/Series/SOP IDs or direct local paths.
6. Verify both exact-file duplicates and patient/exam overlap. A new DICOM file is not necessarily a new patient.
7. Add a validation report that blocks training if patient linkage or annotation meaning cannot be proven.
8. Keep a dataset permission record separate from a model-weight license record.

### Test cases
- Unknown license, absent evidence, academic permission not ALLOWED, or prohibited use → AIME must not decode pixels.
- Two byte-identical files → same content SHA and duplicate grouping.
- Different files from the same patient → same pseudonymous patient hierarchy.
- Missing patient key → dataset cannot claim patient-independent split.
- No PHI, original UID, absolute path or secret in manifest, stdout or logs.
- An unannotated finding region remains UNKNOWN unless a data protocol explicitly says otherwise.

### Acceptance
A dataset may be enrolled for descriptive intake while still being blocked from model training. Rights, linkage, annotations and clinical reference standards have separate gates.

### Output
A source-specific adapter, validated manifest, governance report and data dictionary.

---

## P2 — AIME: DICOM / Image Acquisition

### Objective
One authoritative, non-destructive DICOM pipeline for supported FFDM images.

### Preserve existing implementation
Use \`src/oncoprecision/dicom/\`, intake provenance and the current \`oncoprecision intake\` path. Preserve strict SOP gates and explicit unsupported-state behavior.

### Build instructions
1. Maintain an explicit support matrix for:
   - Digital Mammography X-Ray Image Storage For Processing;
   - Digital Mammography X-Ray Image Storage For Presentation;
   - native uncompressed transfer syntaxes currently tested;
   - 8/16-bit, single-sample MONOCHROME1/2 baseline;
   - unsupported DBT/multiframe, Breast Projection image-set, presentation states, derived/unknown SOP classes.
2. Extend transfer-syntax/codecs only when a selected dataset/device requires it. For each codec, test availability, exact decoded pixel reference, signedness, dimensions and failure behavior. Do not claim all compressed syntaxes are supported because pydicom can parse the header.
3. Add adversarial fixtures:
   - missing/malformed file meta;
   - Media Storage SOP UID mismatch;
   - missing TransferSyntaxUID;
   - malformed NumberOfFrames (zero, negative, non-integer);
   - inconsistent Rows/Columns/PixelData length;
   - BitsAllocated/BitsStored/HighBit and PixelRepresentation mismatch;
   - missing or malformed PixelSpacing/ImagerPixelSpacing;
   - MONOCHROME1 and MONOCHROME2;
   - supported and unsupported LUT/rescale/VOI cases.
4. Expose named representations:
   - \`stored_pixel_values_decoded\`;
   - \`modality_transformed\` (only if an applicable LUT/rescale exists);
   - \`voi_transformed\` (only when explicitly requested).
5. Preserve source pixels. Every transformation creates a new array, a transform record and hash.
6. Never automatically invert MONOCHROME1 or apply VOI. Record whether the source is For Processing or For Presentation.
7. Extract scanner/acquisition facts with source DICOM tag and unit. Missing tag → null/UNKNOWN, not a default.
8. For non-image objects and unsupported SOP classes, retain a governance/intake record and fail closed before image interpretation.

### Tests and acceptance
- Pixel arrays match known fixtures exactly for all supported cases.
- Unsupported inputs have explicit status/reason; no silent frame selection, decode fallback or normalization.
- Source decoded pixel arrays are read-only/immutable.
- Derived representation hash changes when transform or parameters change.
- No patient direct identifier or original DICOM UID in AIME public output.

### Output
AIME result + representation registry + scanner/acquisition metadata + transform provenance + QC.

---

## P3 — Physics-Aware Imaging, Scanner Characterization & Equipment QA

### Objective
Connect image interpretation to the physical acquisition process without claiming that DICOM alone reveals all instrument physics.

### Preserve existing implementation
- \`src/oncoprecision/scanner/characterization.py\`
- \`src/oncoprecision/qa/equipment.py\`
- \`src/oncoprecision/phantom/uniformity.py\`
- \`src/oncoprecision/phantom/response_noise.py\`
- \`src/oncoprecision/phantom/precision.py\`
- \`src/oncoprecision/phantom/mtf.py\`
- \`src/oncoprecision/phantom/nps.py\`, \`nps_series.py\`
- \`src/oncoprecision/phantom/dqe.py\`, \`iec_dqe.py\`
- \`src/oncoprecision/phantom/iec_empirical_uncertainty.py\`, \`iec_gum_uncertainty.py\`
- pilot-kit, type-B inventory, schemas, CLI and QA documentation.
These are substantial existing modules; integrate and validate them rather than rewriting.

### P3A — Scanner characterization
1. Build the class signature from manufacturer/model/software/detector class and preserve the existing non-unique identity warning.
2. Preserve every DICOM fact with tag/unit/evidence type.
3. Add cohort comparison reports by manufacturer/model/software, view, geometry, compression and image representation.
4. Never label the profile as a unique physical device or a verified calibration state.

### P3B — Physical knowledge registry
1. Define a mammography-specific parameter schema: target/filter, kVp, compression thickness/force, source-detector geometry, detector descriptors, exposure index, incident air kerma/ESAK, STP, MTF, NPS, SNR-in-squared, q0 and K_AD.
2. Mark each parameter by evidence class: DICOM_DECLARED, OPERATOR_RECORDED, INSTRUMENT_MEASURED, PHANTOM_CERTIFICATE or DERIVED.
3. Attach units, source reference, uncertainty and calibration/evidence link.
4. Reject unit mismatch and unsupported inference. Do not derive q0, SNR-in-squared, detector-plane K_AD, spectrum or dose solely from kVp/mAs/vendor metadata.
5. Keep CT-only concepts (HU, CT reconstruction, CT water phantom) outside this mammography module. DBT is a separately scoped future pathway.

### P3C — Phantom/equipment QA integration
1. Group records by facility, scanner profile, detector calibration state, protocol, phantom, operator and acquisition date.
2. Preserve the current methods and their boundaries:
   - IAEA HHS No. 47 §4.2.10 uniformity;
   - §4.2.9 DR/CR response and noise;
   - within-session repeatability and temporal intermediate precision;
   - §4.2.11 directional slanted-edge MTF;
   - NPS/NNPS and seven-level NPS;
   - NNPS-based research DQE;
   - IEC W_in/W_out DQE path and its current 14 1D axial curves;
   - Type A empirical covariance, Type B evidence, GUM/JCGM 101 and repeat-study planning.
3. Keep the two DQE formulations separate in the API, report and registry. Do not call the 14 axial curves a full DQE(u,v) surface.
4. Keep quantitative analysis and acceptance separate. Numeric results become QAMeasurements; criteria are versioned, scoped to model/software and approved by a medical physicist.
5. Equipment ACCEPTED requires evidence hashes, criteria source/version, scope match and reviewer sign-off. An analysis function must not issue acceptance on its own.
6. For repeat-study DQE, use the existing pilot kit, randomized sequence, manifest hashes, measured HVL/K_AD and precision planner. Five blocks are not a universal sample-size recommendation.
7. Physical studies must use real acquisitions and traceable tools; synthetic fixtures prove code arithmetic only.

### P3D — Adaptive image characterization
1. Profile per-image intensity distribution, clipping, noise proxies, contrast, texture and acquisition domain.
2. Select a preprocessing profile only from an approved, versioned policy matched to the input representation/domain.
3. Do not normalize all images to a single universal intensity standard without a validation experiment.
4. Preserve original images and compare downstream results with/without each transform.

### Tests and acceptance
- Existing tests remain green.
- Invalid phantom provenance/geometry/HVL/kerma/STP/MTF/NPS links block calculation.
- DQE outputs retain formula ID, axis, frequency range, exposure level, source hashes and uncertainty provenance.
- Equipment acceptance is impossible without matching approved criteria and physicist sign-off.
- No physical validation claim from synthetic data.

### Output
Scanner profile + optional linked EquipmentQARecord + per-method measurement bundle + uncertainty/evidence state.

---

## P4 — Image-level QC

### Objective
Evaluate the technical quality and interpretability of each input image for each downstream task.

### Build instructions
1. Consolidate current pixel encoding, spacing, constant-image and clipping checks in \`src/oncoprecision/qc/\`.
2. Add checks for: image truncation, border/field coverage, likely blank regions, pixel saturation, invalid geometry, view/laterality mismatch, For-Processing/For-Presentation mismatch, intensity histogram anomalies and domain incompatibility.
3. For each metric record measured value, unit, calculation version, threshold/policy ID, source of threshold and status.
4. Separate deterministic hard stops from exploratory warnings:
   - unsupported/corrupt decode → ABSTAIN;
   - missing physical scale → block physical measurement only;
   - unknown vendor/domain → WARNING or REVIEW_REQUIRED depending on validated scope;
   - suspicious clipping/artifact → REVIEW_REQUIRED.
5. Add a profile for image-level QC and a separate equipment-QA reference. Do not mark one as a substitute for the other.
6. Do not add thresholds until they are sourced or validated against a representative development cohort.

### Tests and acceptance
- Identical input + same policy gives deterministic QC.
- PixelSpacing missing/invalid blocks mm measurements without blocking pixel-space analysis.
- The engine never infers diagnosis or absence of cancer.
- Every result links to rule/policy version.

### Output
Per-image QC report consumed by ROI, BCQE and detection as context, not as an automatic cancer-negative label.

---

## P5 — ROI & Anatomical Intelligence

### Objective
Produce a breast mask that preserves anatomy and makes failure visible.

### Build instructions
1. Define separate masks in \`src/oncoprecision/anatomy/\`:
   - M0 valid pixel/field mask;
   - M1 whole-breast ROI;
   - M1b pectoral mask for MLO where needed;
   - M2 tissue composition;
   - M3 lesion mask/candidate, owned by the lesion route.
2. Keep Otsu/largest-component as a classical baseline only.
3. Create a reader annotation protocol with boundary definition, chest-wall/posterior boundary, nipple/periphery, skin-line handling, pectoral treatment and ambiguity policy.
4. Create a de-identified mask format with exact source-image hash, coordinate convention, view/laterality, annotator role/version and adjudication state.
5. Build an exploratory reference set stratified by view and available acquisition domains. Double-annotate a predeclared subset and resolve disagreements; size the definitive cohort from annotation feasibility and desired confidence, not an arbitrary universal number.
6. Implement one 2D U-Net baseline using MONAI/PyTorch after references are ready. Keep original resolution via tiled/multiscale processing only if coordinate transforms are tested.
7. Benchmark Otsu, supervised U-Net and (if justified) nnU-Net. Do not add multiple architectures before establishing the first comparison.
8. Evaluate Dice, IoU, HD95/boundary error, pixel sensitivity/precision, posterior/peripheral coverage, pectoral handling and lesion-within-ROI.
9. Preserve a full-field lesion route. If an annotated lesion falls outside ROI, emit a lesion-preservation event and keep it available to detection.

### Tests and acceptance
- Image-to-mask coordinates align exactly.
- Every mask carries a reference availability/status.
- Empty/full/wrong-shape masks abstain.
- No mask receives anatomical PASS without reference-based evidence.
- A synthetic/integration regression proves that a candidate outside ROI is not discarded by the detection path.

### Output
Whole-breast/pectoral masks, probability/uncertainty map, reference comparison and ROI-integrity report.
