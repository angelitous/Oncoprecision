# MVP 0.1 — Phase instructions P6–P10

This guide continues the build sequence in \`MVP_PHASE_INSTRUCTIONS_P0_P5.md\`. It defines the composition, feature, measurement, detection and malignancy tasks.

---

## P6 — BCQE: Breast Composition Quantification Engine

### Objective
Characterize adipose-like and fibroglandular-like image regions within a validated breast ROI while retaining uncertainty and avoiding universal raw-intensity thresholds.

### Current state
A classic NumPy/SciPy Fuzzy C-Means implementation exists. It returns centers, memberships, objective history and convergence. It is a mathematical primitive, not a breast-tissue segmentation model.

### Scientific constraints
- FCM is unsupervised clustering; the algorithm does not know what a cluster means anatomically.
- Cluster IDs can permute between runs and datasets.
- Membership values are not calibrated probabilities, histology or a probability of adipose/fibroglandular tissue.
- Pixel intensity depends on acquisition, detector, image representation and processing. No universal cross-vendor raw intensity threshold is accepted.
- BI-RADS density is an expert radiological assessment, not pixel-level histological ground truth.

### Build instructions
1. Add BCQE package under \`src/oncoprecision/anatomy/composition/\` or another package path agreed in an ADR; do not overload ROI code with composition logic.
2. Define a \`CompositionInput\` contract containing source image/representation hash, ROI mask hash, scanner/domain profile, PixelSpacing/scale semantics, processing history and feature configuration.
3. Implement controlled comparisons:
   - **BCQE-B0:** FCM with normalized intensity only.
   - **BCQE-B1:** FCM with intensity plus local mean/variance or texture features.
   - **BCQE-B2:** spatially regularized FCM, only if B1 shows a defensible improvement.
   - **BCQE-B3:** supervised 2D segmentation baseline only if pixel-level tissue reference masks are available.
4. Fit all intensity standardization/feature scaling from training data only, stratified by documented acquisition representation. Store the scaler and profile version.
5. Keep uncertain pixels/soft memberships. Do not force every breast pixel into adipose or glandular labels.
6. Add cluster-to-tissue label alignment using a reference cohort. Implement permutation-invariant matching for evaluating cluster labels across runs.
7. Report:
   - area fraction of each reference-mapped class;
   - uncertain/unassigned fraction;
   - membership maps;
   - cluster centers and objective/convergence diagnostics;
   - image, ROI, scanner and method versions.
8. If there are no valid tissue masks/reference labels, retain the output as \`EXPLORATORY_CLUSTERING\`; do not label it as validated tissue composition.
9. Compare reproducibility across repeated images/views/domains. Report how the chosen representation and ROI affect the output.
10. Keep composition analysis separate from lesion detection. A low-density/low-membership region is never automatically a lesion-negative region.

### Tests
- Membership matrix is finite; each observation's memberships sum to one within tolerance.
- Deterministic seed gives reproducible memberships/centers.
- Cluster permutation does not change the aligned evaluation.
- Invalid/missing ROI or non-finite values abstain.
- Constant image and collapsed cluster are explicit failure states.
- Missing tissue reference produces exploratory status, not a tissue-validity PASS.

### Acceptance
A report compares B0 and at least one justified alternative on the same patient-grouped cohort, includes uncertainty/indeterminate fraction and clearly distinguishes clustering from tissue truth.

### Output
\`CompositionMap\`, \`CompositionSummary\`, method/config hash, ROI/source hashes, QC and reference status.

---

## P7 — NVCE: Feature and Calibration Experiments

### Objective
Establish a versioned feature pipeline and test whether candidate features are reproducible and stable across acquisition domains.

### Current state
Not implemented as an integrated feature/calibration engine. Preserve the historical responsibility and acronym; do not invent a formal expansion not present in the project record.

### Build instructions
1. Add a typed feature registry under \`src/oncoprecision/features/\` with:
   - feature ID/name/version;
   - formula or library/method reference;
   - input representation and image/mask dependency;
   - units and valid range;
   - parameter/configuration hash;
   - missingness behavior;
   - domain/normalization dependency;
   - evidence/reference source.
2. Implement a small prespecified feature panel first:
   - first-order intensity: mean, standard deviation, robust percentiles, skewness/kurtosis only where meaningful;
   - texture: GLCM or a named, versioned alternative at fixed physical/pixel offsets;
   - local heterogeneity: local mean/variance and entropy;
   - morphology: shape features from verified masks;
   - acquisition/domain: scanner profile fields kept separate from image-derived features.
3. Keep pixel-intensity features from For-Processing and For-Presentation images in different feature domains unless an experiment explicitly evaluates interchangeability.
4. Fit normalization, imputation, feature selection and feature reduction inside the training folds. Use nested patient-level CV if feature selection is part of the model.
5. Assess feature stability by repeated acquisition/session, view, manufacturer/software and representation. Use ICC/CV or other methods appropriate to the data design; state assumptions.
6. Keep two meanings of calibration distinct:
   - **feature calibration/stability:** reproducibility and comparability of feature distributions;
   - **probability calibration:** agreement between model scores and observed outcomes.
7. Probability calibration (temperature scaling, isotonic or another prespecified method) is fit on validation data only, then frozen before test evaluation.
8. Add domain-shift summaries for feature distributions. A feature that separates vendors may describe acquisition, not biology.
9. Do not call a feature a biomarker without biological/clinical validation and independent replication.

### Tests
- Identical image/mask/config produces identical feature records.
- Undefined values are null with a reason, not replaced by zero.
- No transform/selection is fit on validation/test.
- Every feature record carries the source and mask hash.
- Feature schema rejects unknown units/config versions.

### Acceptance
A frozen feature panel has repeatability/domain reports and a leakage audit. The panel can be consumed by BCQE, MLLE or a downstream experimental classifier without losing provenance.

### Output
\`FeatureVector\` and \`FeatureStabilityReport\`, plus a separate \`ProbabilityCalibrationArtifact\` for model scores.

---

## P8 — MLLE: 2D Component Measurement

### Objective
Produce reproducible, unit-safe measurements for anatomical regions, composition components and lesion candidates.

### Current state
Not implemented as an integrated measurement engine. Preserve its known responsibility: measurement of 2D components.

### Build instructions
1. Add \`src/oncoprecision/measurements/\` with a measurement registry.
2. Inputs must identify component type, source image, view/laterality, coordinate convention, mask/box hash, segmentation/detection version and QC status.
3. Implement a small baseline set:
   - pixel area;
   - bounding-box width/height and aspect ratio;
   - pixel perimeter;
   - equivalent diameter in pixels;
   - compactness/circularity;
   - eccentricity/major-minor axis;
   - region intensity and texture summaries by linking to NVCE.
4. Provide physical area/length only when the meaning of PixelSpacing/ImagerPixelSpacing and measurement plane is verified for the exact task. Detector-plane spacing is not automatically object-plane lesion size.
5. If object-plane dimensions are claimed, require calibrated magnification/geometry evidence appropriate to the acquisition and record its uncertainty. Otherwise keep the measurement in pixels.
6. Keep 2D projection measurements distinct from 3D anatomy. Do not infer lesion volume.
7. Add measurement uncertainty from mask boundary variation, pixel scale and method where it can be supported.
8. Compare repeat measurements and reader/reference measures using ICC, Bland–Altman or another prespecified agreement method.

### Tests
- Synthetic shapes with known pixel geometry verify area/perimeter/axes.
- Unit conversion rejects missing/invalid spacing and unvalidated magnification.
- Mask/box coordinate conventions survive transformations.
- Repeated identical inputs yield identical values and metadata.

### Acceptance
Every measurement is traceable to exact image/mask/model versions and units. Physical units appear only where scale and geometry are justified.

### Output
\`ComponentMeasurement\` records and repeatability/agreement reports.

---

## P9 — Detection Intelligence

### Objective
Localize suspicious mammographic findings on the full image and provide lesion-level evidence.

### Current state
Box IoU, one-to-one matching and FROC primitives exist. A trained detector, annotation adapter, tile pipeline and patient-independent research result do not yet exist.

### Build instructions

#### P9.1 Dataset and labels
1. Select one dataset after P1 verifies access/license, patient identity grouping, annotation type and negative semantics. VinDr-Mammo is a candidate for spatial finding boxes; Mammo-MX is a candidate for Mexican-domain characterization. They are not interchangeable references.
2. Create canonical \`FindingAnnotation\`:
   \`patient_ref\`, \`exam_ref\`, \`image_ref\`, view, laterality, finding class, box/contour, reader/source, adjudication and certainty.
3. Keep original dataset labels and mapping table. Do not collapse mass, calcification, asymmetry and architectural distortion if the source differentiates them.
4. No annotation is not a negative. Explicit normal/negative labels must come from a dataset protocol or expert adjudication.
5. Freeze train/validation/test by patient before creating crops, patches or tiles. Keep all views, breasts and studies for one patient in one partition.

#### P9.2 Image preparation
1. Use AIME to select the intended representation. Do not mix For-Processing/For-Presentation without a prespecified comparison.
2. Preserve original image resolution. If memory requires tiles, set a pilot tile size and overlap based on the scanner pixel matrix, lesion dimensions and GPU memory.
3. Store tile origin, scale, source hash and exact forward/inverse coordinate transform.
4. Make all box/mask transforms deterministic; include lesions crossing tile boundaries.
5. Avoid arbitrary augmentations that erase or distort small findings. Every augmentation must preserve annotation geometry and have a rationale for mammography.

#### P9.3 Detector baseline
1. Implement one baseline, recommended Faster R-CNN with FPN (torchvision) or a MONAI-compatible detector, selected by a recorded ADR after verifying installed library compatibility.
2. Start with the finding class with sufficient spatial reference count (provisionally mass). Calcification may be a second class if the data support small-object resolution and sufficient adjudicated boxes.
3. Use class-aware NMS/soft-NMS for tile merge and retain original candidate records.
4. Train with the training partition only; select model/threshold using validation only.
5. Save architecture, weights hash, seed, optimizer/schedule, image representation, tile geometry, class map and environment.
6. Do not train on GitHub Actions standard runners; use local/institutional/external GPU selected after memory profiling.

#### P9.4 Evaluation
1. Primary endpoint: lesion-level sensitivity at one prespecified false-positive-per-image operating point. Select the operating point in the protocol before test; 0.5/1/2 FP per image can be secondary FROC points if appropriate.
2. Report FROC, lesion sensitivity, per-patient sensitivity, false positives/image, localization IoU/matching, class/view/vendor subgroups and confidence intervals.
3. Use patient-clustered bootstrap if the unit has multiple views/studies per patient.
4. Preserve unmatched reference lesions and candidate false positives for expert error review.
5. Add ROI discordance: reference lesions outside predicted ROI and detector candidates outside ROI. The detector still sees the full field.

### Tests
- Tile coordinates round-trip to original image.
- Detection boxes clip/merge correctly at image boundaries.
- One reference lesion can match at most one prediction.
- Duplicate patient across partitions fails before patch creation.
- Missing labels do not count as true negatives.
- FROC counts false positives per image using the declared matching policy.
- Candidate outside ROI remains in the evaluation and pipeline.

### Acceptance
A reproducible baseline is evaluated once on a frozen patient-level test cohort with FROC, confidence intervals, class/view counts and error review. No performance value is pre-promised.

### Output
\`DetectionSet\`, model artifact, FROC report, ROI-discordance report and inference provenance.

---

## P10 — Malignancy Intelligence

### Objective
Estimate benign/malignant status only in a cohort with valid lesion/patient-linked histopathology.

### Current state
Binary metric primitives exist, but the cohort is BLOCKED until pathology linkage and data rights pass.

### Build instructions
1. Identify a permitted dataset or Mexican institutional cohort with histopathology results linked to the exact lesion/study/patient. A patient-level diagnosis without lesion correspondence is not automatically a lesion label.
2. Record pathology type/result, date, lesion ID, laterality, image/study linkage, source evidence and linkage status.
3. Define label normalization with a pathology expert. Record in-situ/invasive/benign/high-risk categories as appropriate to the research question; do not collapse them without a prespecified rule.
4. Keep BI-RADS as a separate radiological endpoint. It cannot replace pathology.
5. Build a lesion crop/context input using detector/reference coordinates and exact transform history.
6. Begin with a simple baseline classifier using a pretrained encoder or compact CNN; freeze the representation and training protocol. Add multimodal patient/exam metadata only after a leakage review.
7. Use patient-level grouping and keep pathology-linked cohorts separate from radiologist-only localization cohorts.
8. Evaluate AUROC, AUPRC (for class imbalance), sensitivity/specificity at prespecified operating points, Brier/reliability, calibration and confidence intervals. PPV/NPV must include prevalence context.
9. Keep domain differences visible: digitized film vs FFDM, manufacturer, center and acquisition representation.
10. If cohort eligibility fails, keep the module BLOCKED and emit NOT_AVAILABLE. Never default a case to benign.

### Tests
- No exact pathology linkage → model training/evaluation blocked.
- BI-RADS-only input cannot create histopathology label.
- Multiple lesions with ambiguous pathology mapping are quarantined for adjudication.
- Patient leakage is rejected.
- No probability calibration on test.

### Acceptance
A pathology-linked cohort passes governance/reference review and a separate reproducible classification report exists. If this cannot be achieved in the MVP period, the correct output is a documented BLOCKED module, not a fabricated classifier.

### Output
\`PathologyLinkedLabel\`, lesion-level classifier artifact and calibration/evaluation report.
