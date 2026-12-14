# ADR-0036 — Detection model families and confidence assurance

**Status:** Accepted engineering decision  
**Date:** 2026-12-14  
**Scope:** E0.21 / Detection Intelligence  
**Intended use:** retrospective computational research only

## Context

The canonical spatial manifest and E0.20 trainer provide a reproducible full-field Faster R-CNN baseline. A single architecture is insufficient to characterize the trade-off between two-stage proposal-based detection and one-stage dense detection. Detection confidence also needs a validation-only reliability assessment, and localization metrics should be accompanied by image- and patient-level sensitivity.

This decision does not assert that a model family is superior for mammography. Cohort size, object-size distribution, annotation density, class imbalance, scanner domain and patient-level split determine whether a family is computationally feasible and scientifically appropriate.

## Decision

### 1. Supported architecture families

The frozen per-run protocol may select one of:

- **Faster R-CNN MobileNetV3-Large-FPN:** lower-compute two-stage baseline.
- **Faster R-CNN ResNet50-FPN-V2:** higher-capacity two-stage comparison.
- **RetinaNet ResNet50-FPN-V2:** one-stage dense detector, included to test an alternative to proposal-based inference.

All use random initialization with both model and backbone weights set to null. The TorchVision 0.20 API documents the Faster R-CNN ResNet50-FPN-V2 and RetinaNet ResNet50-FPN-V2 builders. See the [Faster R-CNN API](https://docs.pytorch.org/vision/0.20/models/generated/torchvision.models.detection.fasterrcnn_resnet50_fpn_v2.html) and [RetinaNet API](https://docs.pytorch.org/vision/0.20/models/generated/torchvision.models.detection.retinanet_resnet50_fpn_v2.html).

RetinaNet uses zero-based foreground labels internally. The adapter shifts canonical one-based category IDs when constructing targets and restores canonical IDs at inference, so all evaluation functions consume one unchanged annotation taxonomy.

### 2. Fair-comparison requirements

A valid multi-family comparison must predeclare the candidate set, input representation, source cohort, patient-level train/validation/test split, optimization budget, stopping rule, FROC operating points and primary IoU before test access. All model runs must use the same train/validation patients and image/annotation eligibility rules.

The sealed-test policy permits one test release per dataset. E0.22/E0.23 implement paired candidate training on train/validation only, followed by retraining only the validation-selected architecture. The selected run must reproduce the exact checkpoint SHA-256 before the one-time sealed-test receipt can be claimed. The test set is not used to compare candidate families.

### 3. Endpoints

At each prespecified operating point, report lesion-level sensitivity and false positives per image; positive-image sensitivity (fraction of positive images with at least one matched detection); patient-level sensitivity (fraction of patients with at least one reference lesion who have at least one matched detection); class-specific FROC at each prespecified IoU; and patient-cluster bootstrap confidence intervals that resample patients rather than images.

These endpoints measure localization against source reader references, not pathology-confirmed disease sensitivity.

### 4. Detection-confidence calibration

For each class, sort emitted detections by score and greedily match each prediction to at most one unmatched reader box at the prespecified IoU. Matched detections are calibration positives; unmatched detections, including duplicate boxes, are calibration negatives.

A scalar temperature is fit to validation-only detection scores when validation supplies at least 20 detections, five matched detections and five unmatched detections. Otherwise the identity transformation is retained and the result is marked insufficient. The validation temperature is then applied unchanged to sealed-test scores. Report Brier score, expected calibration error and reliability bins before/after scaling.

This is calibration of model confidence that an emitted box agrees with a reader localization. It is not a probability of malignancy, cancer, biopsy positivity or patient-level risk. It does not alter the raw score thresholds selected on validation or feed back into checkpoint selection.

### 5. Scientific boundaries and remaining work

- External-domain evaluation is not implemented by a within-cohort calibration report. It requires a second independently admitted cohort with harmonized taxonomy, pixel representation, patient linkage, coordinate semantics and negative-reference coverage.
- Paired multi-architecture test comparison requires the shared one-time release orchestrator described above.
- Lesion characterization remains a distinct task. BI-RADS and reader consensus are not histopathology.
- Malignancy training remains blocked until image, lesion, patient, specimen and histopathology identifiers have auditable correspondence.
- Synthetic detector tests verify software behavior and metric arithmetic only. They do not establish real-cohort learning, FROC performance, clinical validity or domain generalization.

## Consequences

The repository can instantiate three predeclared detector families independently, retain one checkpoint and run manifest per experiment, report image/patient sensitivity alongside lesion sensitivity, and quantify localization-confidence calibration without contaminating test selection. A real multi-architecture benchmark, external validation and pathology-linked characterization remain separate gates.


## Validation record — 2026-12-14

- CI run `49244433639` evaluated feature commit `314972655d25a8f06cf0c08daa99a1d43bf0cf29`: Ruff, incremental typing, Python security scan, source/test compilation, PR traceability and production dependency audit passed. The full suite reported **705 passed, 30 failed, 7 skipped**; packaging and wheel smoke were skipped after the test failure.
- The detector-specific threshold-summary assertion and the legacy orchestrator registry contract were corrected in follow-up commit `bf28204a2023fa3c9ad1756713306487c18c512d`. The detailed image- and patient-level metrics are asserted against the emitted operating-point report, not the threshold-selection summary.
- The independent base-branch CI run `49244915507` on `52ab3d33f7e38d07502b4ea0e31125f986eacd6e` reported **711 passed, 22 failed, 7 skipped**. Its failures were in the mask dataset, segmentation, research-catalog and pre-existing adapter-orchestrator contracts. This is separate from real-data detector acceptance.
- A fresh full-suite result for the follow-up feature commit is not yet available. No real mammography cohort has passed the detector's admission gates; there is no real trained checkpoint or FROC result to report.


## E0.23 implementation note

Cohort admission binds the AIME intake manifest, cohort import manifest, source inventory, rights, patient linkage, DICOM privacy review, complete development coverage, coordinate convention and negative policy. The prepared-data mirror uses content-addressed filenames but preserves source DICOM bytes unchanged. This importer is not a DICOM anonymizer. No real source is admitted until its independent evidence files are reviewed and the full local source inventory is reconciled.
