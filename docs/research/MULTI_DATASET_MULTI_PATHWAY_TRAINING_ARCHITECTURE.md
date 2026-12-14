# E0.20 — Multi-dataset, multi-pathway training and benchmark architecture

**Scope authority:** `docs/product/MVP_0_1_BUILD_SPEC.md`, `docs/product/MVP_EXECUTION_BACKLOG.md`, P0-P15 phase instructions and the master pipeline.  
**Intended use:** retrospective computational research only.  
**Product:** Detection Intelligence + Validation & Assurance Intelligence.  
**Boundary:** NOT A MEDICAL DEVICE — NOT FOR CLINICAL USE.

## 1. Correct E0.20 definition

E0.20 is the training and evaluation integration layer for the full MVP 0.1, not one classifier and not one dataset. It must coordinate multiple task-specific learning/measurement methods over independently audited datasets, with explicit reference standards and provenance.

The Mammo-MX BCQE density CNN added on this branch is one concrete task adapter: `bcqe-reader-density-agreement`. It does not implement ROI segmentation, pixel-level tissue composition, lesion localization, pathology-linked malignancy, NVCE, MLLE or physics/equipment QA. It must remain a subcomponent of E0.20, not the product definition.

The release tiers remain cumulative:
- **MVP-0A:** data/governance → AIME → scanner profile → image-level technical QC → dossier.
- **MVP-0B:** ROI/anatomy + BCQE + NVCE + MLLE with task-appropriate reference standards.
- **MVP-0C:** independent full-field detection, spatial annotation adapters, FROC and ROI-discordance evidence.
- **MVP-0D:** eligible pathology-linked malignancy (or explicit BLOCKED/NOT_AVAILABLE), uncertainty, QC orchestration, evaluation runner, local viewer and reproducible dossier.
- **MVP-0E:** physical phantom/repeatability acquisitions, uncertainty and qualified physicist review; this is not replaced by software CI.

## 2. Shared platform, isolated task pipelines

Shared infrastructure is reusable, but labels, models, loss functions, metrics and eligibility gates are task-specific:

`Dataset Registry → Source Adapter → Canonical Patient/Exam/Image/Finding/Reference records → AIME representation → patient-level split → Task-specific trainer/analysis → task-specific evaluator → shared provenance/uncertainty/QC → integrated dossier`

The physics/equipment path runs beside the patient-image path and joins by scanner-class/profile and QA-record reference. It does not treat phantom metrics as patient-image performance.

A task may use more than one dataset only after each source has its own adapter, label dictionary, patient linkage, split, source domain, and reference-standard audit. Pooling labels or raw pixels across sources is never the default. Initial multi-dataset work should compare source-specific baselines and external-domain transfer; only then preregister harmonized pooling/domain-adaptation experiments.

## 3. Task-to-method architecture

### 3.1 ROI / anatomical integrity

**Target:** separate valid pixels/background, whole-breast ROI and MLO pectoral muscle. Keep CC and MLO distinct. This is not lesion segmentation.

- **Existing baseline:** Otsu/largest-component structural ROI candidate.
- **Supervised baseline:** U-Net; consider nnU-Net only after expert masks and compute/resolution profile justify it.
- **Inputs:** AIME representation, view/laterality, valid-pixel mask, image QC, pixel geometry and source provenance.
- **Reference:** dual-reader whole-breast and MLO pectoral masks, adjudicated at patient level. Generic lesion boxes or BI-RADS labels are not suitable.
- **Loss/metrics:** Dice + BCE (optional boundary term); Dice/IoU, HD95/boundary distance only with trusted spacing, posterior/peripheral coverage and pectoral-region error.
- **Dataset route:** a locally authorized expert-mask cohort is the primary plan. INbreast/CBIS lesion contours do not become whole-breast masks. VinDr boxes are not anatomical masks.
- **Safety invariant:** ROI provides context but never suppresses full-field detection candidates.

### 3.2 BCQE / tissue composition — multiple methods, separate claims

BCQE contains multiple experiments; these are not interchangeable:
- **BCQE-B0:** intensity-normalized FCM baseline.
- **BCQE-B1:** normalized multi-feature FCM (intensity + local mean/variance or prespecified texture).
- **BCQE-B2:** spatially regularized FCM only if B1 demonstrates defensible improvement.
- **BCQE-B3:** supervised pixel-level tissue segmentation (U-Net/nnU-Net) only when dual-reader adjudicated tissue masks exist.

Unsupervised FCM produces fuzzy membership and ambiguity, not anatomical truth or calibrated probabilities. Cluster labels may permute, so evaluation requires permutation-invariant mapping to an independently labeled reference. Without tissue masks, output status remains `EXPLORATORY_CLUSTERING`, not validated tissue composition.

**Separate auxiliary task — reader density agreement:** Mammo-MX D1-D4 supports an ordinal image/per-breast reader-density task after data audit. Its BI-RADS density label is not a pixel mask, pathology or volumetric density. This auxiliary classifier cannot replace BCQE tissue segmentation.

### 3.3 NVCE / feature and calibration experiments

Not every pathway needs a neural network. Use a versioned feature registry for first-order intensity, named texture, local heterogeneity, verified-mask morphology and scanner/acquisition descriptors. Keep image-derived biology-like features separate from acquisition/domain descriptors.

Fit normalization, imputation, selection and dimensionality reduction inside train folds only; use nested patient-grouped CV where feature selection is evaluated. Report stability by view, representation, vendor/software and repeated acquisition using suitable ICC/CV/agreement methods. Fit probability calibration on validation only. Correlation or scanner discrimination is not a biomarker claim.

### 3.4 MLLE / 2D component measurement

This is a deterministic measurement engine, not another classifier. Consume verified ROI/tissue masks and lesion candidates. Produce pixel area, box width/height, perimeter, equivalent diameter, shape/texture summaries. Physical length/area requires correct PixelSpacing/ImagerPixelSpacing and a validated measurement plane; magnification correction is a separate evidence gate. Never infer 3D volume from 2D mammograms.

### 3.5 Detection Intelligence / full-field localization

**Target:** spatially localize a class set frozen after source audit (initial candidate: mass; add calcification, asymmetry or architectural distortion only where reference counts, image resolution and adjudication support them).

- **Primary dataset candidate:** VinDr-Mammo under credentialed PhysioNet DUA, with reader double-read/arbitrated boxes. It is a localization reference, not pathology.
- **Secondary candidate:** CBIS-DDSM and INbreast after independent case/label/coordinate/license audits. CBIS is digitized film and remains a separate domain.
- **Mammo-MX:** use for Mexican-domain density/acquisition characterization unless a verified spatial annotation source is established; do not invent lesion boxes.
- **Model baseline:** Faster R-CNN + FPN (or compatible MONAI detector chosen by ADR after dependency/shape profiling). Full native field where possible; otherwise high-resolution overlapping tiles with invertible transforms and edge-lesion tests.
- **Labels:** canonical finding annotation keeps source class, reader, adjudication, box/contour, image/exam/patient mapping, laterality and view. Missing annotation is UNKNOWN, never an automatic negative.
- **Split:** patient partition before tiling, crop generation or augmentation. Threshold selection uses validation only.
- **Loss/metrics:** detector classification + box regression; FROC, lesion sensitivity at prespecified FP/image, per-patient sensitivity, AP where suitable, localization matching and patient-cluster CIs. Review false positives/negatives and candidates outside ROI.

### 3.6 Malignancy Intelligence / pathology-linked lesion classification

This is a separate lesion-level classifier, not an output of BI-RADS classification or detection alone.

- **Eligible data:** only cases with audited image → lesion → patient → specimen → pathology correspondence. CBIS-DDSM may be a candidate subset after case-level review; a local cohort is another route. Mammo-MX biopsy cases are eligible only if exact lesion/specimen mapping is independently proven.
- **Not eligible:** VinDr-Mammo reader consensus alone; unbiopsied cases as benign controls; patient-level diagnosis without lesion correspondence; BI-RADS as histopathology.
- **Model:** lesion crop + full-image/context baseline after coordinate provenance; compact/pretrained encoder may be considered after data/domain audit.
- **Evaluation:** AUROC/AUPRC, sensitivity/specificity at prespecified operating points, Brier/calibration, prevalence-aware PPV/NPV and patient-cluster intervals.
- **No cohort/linkage:** remain `BLOCKED` and emit `NOT_AVAILABLE`; do not train a fabricated binary classifier.

### 3.7 Physics / equipment QA

This is primarily a physical measurement and metrology pipeline, not an ML training dataset. Preserve existing MTF/NPS/DQE/uniformity/response-noise and GUM/JCGM tools. Use independent acquisition blocks as the replication unit, traceable dosimetry/geometry, phantom protocol, calibration, uncertainty and qualified physicist review. Do not mix phantom outputs into patient model training labels.

### 3.8 Uncertainty / integrity

Keep uncertainty kinds separate: FCM ambiguity, segmentation boundary uncertainty, detector epistemic uncertainty, score calibration, reader/reference ambiguity, OOD/domain shift and metrological uncertainty. Use validation-only calibration/OOD thresholds, optional independent-seed ensembles where compute permits, and risk-coverage/abstention analysis. Missing uncertainty is NOT_AVAILABLE, never zero.

## 4. Dataset compatibility matrix

The authoritative machine-readable matrix is `docs/research/registry/task_dataset_compatibility.json`. Its current source/task roles are:

| Dataset | Primary role | Not a valid substitute for |
|---|---|---|
| Mammo-MX | D1-D4 reader-density agreement; Mexican-domain characterization | Pixel tissue masks, whole-breast masks, unlinked pathology negatives |
| VinDr-Mammo | Full-field reader finding boxes/localization under credentialed DUA | Histopathology or pixel tissue segmentation |
| CBIS-DDSM | Candidate lesion detection/ROI/pathology-linked subset after audit | Native FFDM domain without stratification; unlinked lesion/pathology labels |
| INbreast | Candidate spatial localization/lesion contours after source audit | Histopathology or assumed whole-breast/tissue masks |
| Local expert mask cohort | Whole-breast/pectoral and tissue-component supervised segmentation | Malignancy without specimen linkage |
| Phantom/repeat blocks | Physical QA/metrology and acquisition repeatability | Patient lesion labels or diagnostic classifier training |

The matrix is conservative by design. `POTENTIAL_AFTER_AUDIT` is not admission or permission. Each row lists gates for rights, local authorization, privacy, patient linkage, annotations/reference standard, negative-label semantics and patient partition. A task adapter must reject the dataset until every relevant gate has explicit evidence.

## 5. Training and validation isolation

A shared orchestrator may coordinate jobs; it must not force one generic data loader or loss function onto every task.

1. Dataset source adapters normalize identity/provenance while preserving each source's original annotations, image representation and domain.
2. A task binding selects one target field and one compatible reference-standard type. A dataset may support one task and be explicitly incompatible with another.
3. Patient-level grouping is established before any image-derived tiles, crops, patches or augmentations. Phantom studies use independent acquisition blocks.
4. Each task has its own preprocessing profile, model family, loss, class map, checkpoint selection metric, test protocol and report schema.
5. All hyperparameter/threshold/model selection uses train/validation only. Test is frozen and evaluated according to the task protocol.
6. A dataset-trained model stores the source-dataset identity; cross-dataset evaluation is reported as external/domain validation and not pooled into a single headline metric.
7. Multi-source training requires a new preregistered study, harmonization map, per-source sampling policy and held-out source/domain analysis.
8. No single metric is reused across tasks: segmentation, detection, ordinal classification, pathology classification, feature stability, 2D measurement and physical QA each retain their own endpoints.

## 6. Compute policy

- CPU/standard CI: schema checks, deterministic synthetic fixtures, metrics, coordinate transforms, manifest validation and small smoke tests.
- Local GPU: BCQE pilot and compact segmentation/detection smoke runs on non-sensitive approved samples.
- Institutional/external GPU: long full-resolution detector/segmentation training with restricted patient data, subject to data residency and access controls.
- Never put raw images, patient tables, HMAC keys, restricted weights or full training data in GitHub Actions artifacts. CI must not download multi-GB datasets or run a long model campaign.
- GPU/architecture selection follows representative image-matrix, batch-size, optimizer-state and activation-memory profiling, not speculative hardware choice.

## 7. Implementation status on this branch

**Implemented executable adapters:**
- bcqe-reader-density-agreement: Mammo-MX source audit, patient-grouped split generation, non-pretrained four-class CNN, validation checkpoint selection, one-time sealed-test receipt, ordinal metrics and patient-cluster bootstrap.
- bcqe-unsupervised-composition: B0 intensity FCM and B1 normalized intensity/local-mean/local-standard-deviation FCM under the separately validated DRAFT protocol bcqe-fcm-exploratory-protocol-v1. Centers are fitted on training patients only; validation receives fixed-center inference. Test patients are partitioned but their DICOM files are not hashed, decoded or visualized while the pathway protocol remains DRAFT. The resolver uses the same AIME patient HMAC key to locate only train/validation files. The pipeline deliberately ignores D1-D4 and BI-RADS targets, emits fuzzy membership ambiguity and seed-stability evidence, and saves only bounded downsampled map previews. A 20-patient synthetic DICOM integration test runs the full B0/B1 pipeline, checks artifact persistence, and verifies the test split is neither hashed nor decoded.
- A task-adapter registry and fail-closed orchestration layer enumerate all 11 MVP task families. scripts/training_orchestrator.py catalog exposes implementation state; plan combines source/task compatibility, adapter availability and AIME governance; run dispatches eligible BCQE density and exploratory FCM adapters, and contains a fail-closed detector route that requires a FROZEN protocol and an adapter state upgraded only after source/patient-linkage evidence passes.

**Candidate/partial code, not full task trainers:**
- ROI: Otsu/largest-component anatomical candidate with QC; no expert-mask supervised segmentation.
- Detection: VinDr-Mammo source-reader box/annotation audit, a canonical hash-bound spatial manifest (documented JSON Schema and data contract), patient-grouped split contract/CLI, and a non-pretrained Faster R-CNN MobileNetV3-Large-FPN trainer with validation-only FROC selection, one-time sealed-test receipt and patient-cluster bootstrap (ADR-0033/0034). The trainer is code-complete for canonical inputs, but no real source is currently executable: the public VinDr schema lacks verified longitudinal patient identity, and no other spatial dataset has completed admission.
- Malignancy: binary metric utilities only; no pathology-linked trainer.
- Uncertainty: Brier/ECE and patient-cluster bootstrap utilities; no integrated temperature-scaling/OOD/risk-coverage runner.
- Physics/equipment QA: existing MTF/NPS/DQE and GUM/JCGM tools remain a separate physical-measurement workflow, not ML training.

**Implemented as a reusable research baseline, still data-gated:** a task-specific non-pretrained 2D U-Net trainer for whole-breast, pectoral, tissue-component and lesion-contour masks. It uses one target per frozen protocol, patient-level splits before tiling, ignore-index padding/unknown handling, validation-only equal-patient Dice selection and a one-time sealed-test receipt (ADR-0037). ADR-0038 adds reader-to-reader and reader-to-consensus agreement summaries, separate from model metrics and weighted equally by image. No local expert-mask cohort is admitted; the mask protocols remain DRAFT and no real U-Net experiment or performance result exists.

**Not implemented:** NVCE feature stability, MLLE measurement registry, pathology-linked malignancy training, shared multi-source experiment execution, local viewer and integrated cross-stage dossier.

**Still externally gated:** local research authorization/privacy review and complete admitted Mammo-MX cohort for real execution; VinDr credentialed access/DUA; CBIS-DDSM and INbreast source/label/coordinate audits; dual-reader anatomy/tissue masks; image-lesion-specimen-pathology correspondence; phantom acquisitions/calibration/qualified physicist review. Software CI and synthetic tests are not substitutes for these references. Do not claim a real training result until the local workflow has run and its artifacts have been independently reviewed.

## 8. Acceptance for E0.20

E0.20 is not complete when one model trains. It is complete as a training-platform milestone when:
- the task catalog and dataset compatibility matrix are schema-validated;
- a task-specific eligibility decision fails closed on missing/incorrect reference standards;
- at least one working model/analysis adapter exists for each task that is genuinely supported by available data;
- blocked tasks yield explicit NOT_AVAILABLE/BLOCKED status rather than a fake model;
- patient-level split and source-domain isolation are enforced for every eligible task;
- each run binds task/dataset/split/config/model/code/environment/seed/reference metrics;
- synthetic tests cover positive and negative task-dataset compatibility and leakage/unknown-label behavior;
- the next release increments follow MVP-0B/0C/0D/0E gates rather than treating BCQE as the whole platform.
