# ADR-0032 — Multi-dataset, multi-pathway training and benchmark architecture

**Status:** Proposed for review  
**Date:** 2026-12-13  
**Supersedes the narrow interpretation of E0.20 as a single BCQE density classifier.**

## Context

The canonical MVP 0.1 specification defines OncoPrecision as an integrated research platform with two connected engines: Detection Intelligence and Validation & Assurance Intelligence. It requires separate but coordinated pathways for ROI/anatomy, BCQE composition, NVCE feature/calibration experiments, MLLE 2D measurements, full-field lesion detection, conditional pathology-linked malignancy, uncertainty/QC and physical/equipment QA.

The product is multi-dataset and multi-task. One dataset may support one target but be invalid for another. Reference standards are not interchangeable: reader BI-RADS density is not a pixel tissue mask; reader localization boxes are not histopathology; lesion ROI masks are not whole-breast masks; phantom measurements are not patient outcomes.

The first E0.20 code slice implemented a Mammo-MX reader-density CNN. That model is a useful BCQE-adjacent auxiliary experiment, but it is not the full MVP training architecture. This ADR corrects the scope.

## Decision

### 1. Build a shared orchestration layer, not a universal model

A shared training platform will own:
- task catalog and task/reference-standard contracts;
- source-specific dataset adapters and canonical patient/exam/image/finding/reference records;
- dataset/task compatibility and eligibility gates;
- patient-/block-level partition manifests created before any crops, tiles or augmentations;
- model/analysis configuration, environment, seed, code and artifact provenance;
- manifest-driven task runners and task-specific evaluators;
- shared uncertainty, QC, abstention and reporting integration.

The shared layer must not force one model, input shape, loader, loss, metric or grouping unit on every pathway.

### 2. Keep the pathways separate

| Task | Method family | Reference standard | Primary evaluation |
|---|---|---|---|
| ROI/anatomy | Otsu baseline; U-Net/nnU-Net with reference masks | Dual-reader whole-breast and MLO pectoral masks | Dice/IoU/HD95 + posterior/peripheral coverage |
| BCQE unsupervised | FCM B0 intensity; B1 multi-feature; B2 spatial if justified | Exploratory without masks; expert tissue masks for validated mapping | Cluster stability, permutation-aligned agreement, uncertain fraction |
| BCQE supervised tissue | U-Net/nnU-Net | Dual-reader tissue component masks | Dice/IoU/per-class sensitivity/boundary error |
| BCQE reader-density auxiliary | Ordinal CNN / CORAL comparison | Source D1-D4 reader label | QWK, macro-F1, balanced accuracy, calibration |
| NVCE | Versioned feature panel and nested patient-grouped analysis | Repeatability/domain evidence and appropriate masks | ICC/CV/stability/domain shift |
| MLLE | Deterministic 2D measurement registry | Known geometry or adjudicated mask/box | Bias, repeatability, agreement and unit validity |
| Detection | Faster R-CNN + FPN or compatible detector after ADR | Reader-adjudicated spatial boxes/contours | FROC, lesion/patient sensitivity, FP/image, CIs |
| Lesion segmentation | U-Net/instance segmentation | Adjudicated lesion contours/masks | Dice/IoU/HD95/boundary error |
| Malignancy | Lesion crop + context classifier | Image-lesion-patient-specimen-pathology linkage | AUROC/AUPRC, sensitivity/specificity, Brier/calibration |
| Physics/equipment QA | Existing physical metrology pipeline, not generic ML | Traceable phantom/acquisition blocks and physicist review | Measurement bias, repeatability, uncertainty, independent comparison |
| Uncertainty/OOD | Validation-only calibration, ensembles where justified, OOD | Held-out outcomes and external domains | Brier/ECE, reliability, risk-coverage, OOD and abstention |

### 3. Preserve source-specific dataset roles

The machine-readable authority is `docs/research/registry/task_dataset_compatibility.json`.

- **Mammo-MX:** candidate for reader-density agreement and Mexican-domain characterization. D1-D4 are not tissue masks; unbiopsied cases are not pathology-negative.
- **VinDr-Mammo:** candidate for full-field finding localization under credentialed PhysioNet access/DUA. Reader boxes are not histopathology, and unannotated cases are not automatically negatives.
- **CBIS-DDSM:** candidate for lesion localization/ROI and an audited pathology-linked subset. Digitized-film domain remains distinct from native FFDM; exact image-lesion-specimen correspondence is mandatory.
- **INbreast:** spatial-label candidate after source, license, patient-linkage and annotation-schema audit. Do not assume every annotation is a pixel mask or pathology reference.
- **Institutional expert-mask cohort:** required candidate for whole-breast/pectoral and tissue-component supervised segmentation, subject to local authorization, dual-reader annotation and adjudication.
- **Phantom/repeat-block acquisitions:** physical QA and metrology, not patient classifier training.

Compatibility `POTENTIAL_AFTER_AUDIT` is not admission or training permission. Every required gate must be independently satisfied. A blocked pair must return BLOCKED/NOT_AVAILABLE rather than an empty model result.

### 4. Keep datasets separate unless a new harmonization study is preregistered

Initial work should:
1. audit each dataset independently;
2. preserve native label dictionaries and annotation geometry;
3. train/source-evaluate within each source using patient-grouped partitions;
4. compare external-domain generalization without pooling labels;
5. create a new ADR/protocol before any cross-source training, with explicit label harmonization, representation mapping, class sampling, domain balancing and held-out-source evaluation.

Patient grouping is performed before tile/patch/crop/augmentation generation. Phantom analyses use independent acquisition blocks.

### 5. Promote the Mammo-MX CNN to one task adapter only

The existing `src/oncoprecision/training/density.py` remains the first executable model adapter for `bcqe-reader-density-agreement`. It must not define the platform's global training strategy, and its result must not be described as tissue segmentation, lesion detection or malignancy prediction.

The current BCQE path also retains the classical method sequence from the MVP instructions:
- B0 intensity FCM;
- B1 normalized multi-feature FCM;
- B2 spatial FCM only if justified;
- B3 supervised tissue segmentation only with appropriate pixel references.

### 6. Apply the MVP release tiers

- **MVP-0A:** governance, AIME, scanner profile, technical image QC and dossier.
- **MVP-0B:** ROI/anatomy, BCQE, NVCE and MLLE with appropriate references.
- **MVP-0C:** independent full-field detector, FROC and ROI-discordance.
- **MVP-0D:** eligible pathology-linked malignancy or explicit BLOCKED/NOT_AVAILABLE, uncertainty/QC, evaluation runner, local viewer and reproducible report.
- **MVP-0E:** physical phantom/repeatability acquisition and qualified physicist review.

No tier is inferred complete from a single task model or synthetic CI.

## Consequences

- The shared compatibility registry and validator can prevent unsupported task/dataset pairings before model execution.
- Each task needs its own input/annotation adapter, preprocessing contract, model/loss, metrics and reference standard.
- ROI, supervised tissue segmentation, detection and pathology-linked malignancy still require work beyond the current BCQE subpath.
- Cross-source pooling and domain adaptation are future prespecified experiments, not the initial default.
- Local GPU/institutional execution is reserved for real full-resolution training; GitHub Actions is for tests, schema contracts, small synthetic smoke tests and package assurance.
- The current Actions runner-allocation problem remains separate from this architecture decision.
- No model metric, cohort eligibility, clinical validity, physical conformity or external generalization is claimed by this ADR.

## Acceptance for E0.20

E0.20 must provide:
1. a validated task catalog and dataset-compatibility registry;
2. fail-closed eligibility evaluation with tests for positive and negative task/dataset pairs;
3. reusable run/split/provenance contracts without collapsing task semantics;
4. the existing BCQE density adapter registered as one task only;
5. explicit contracts and implementation backlog for ROI, tissue segmentation, detection, lesion segmentation, pathology classification, NVCE and MLLE;
6. a clear BLOCKED/NOT_AVAILABLE path for absent references;
7. updates to the master pipeline, validation matrix, `docs/STATE.md` and PR scope.

Full MVP 0.1 remains governed by `docs/product/MVP_0_1_BUILD_SPEC.md` and its phase instructions/backlog.
