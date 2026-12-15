# ADR-0037 — paired Detection Intelligence benchmark and training readiness

**Status:** Accepted engineering decision  
**Date:** 2026-12-14  
**Scope:** Detection Intelligence E0.22  
**Intended use:** retrospective computational research only

## Decision

The detection engine supports three randomly initialized detector candidates: Faster R-CNN MobileNetV3-Large-FPN, Faster R-CNN ResNet50-FPN-V2 and RetinaNet ResNet50-FPN-V2.

All candidates use the same canonical spatial dataset, exact patient-grouped split, frozen dataset-specific protocol, preprocessing policy, random seed and optimizer/epoch budget. RetinaNet's zero-based foreground labels are translated at the adapter boundary so all models use one canonical reader category taxonomy.

Candidate training is separated from test evaluation. Each candidate emits a hash-bound validation-frozen manifest with the model family, checkpoint, training/evaluation configuration, dataset/split/AIME/protocol/benchmark hashes, validation-selected thresholds, validation confidence-calibration temperatures, code commit/tree and validation result.

The benchmark coordinator verifies all candidate manifests and checkpoint hashes, verifies identical training budgets and split hashes, then atomically creates one shared test receipt binding every candidate checkpoint and validation threshold. Only after that receipt does the coordinator resolve test DICOM paths and evaluate the three models.

## Selection and endpoints

Checkpoint and candidate selection are validation-only. The validation-selected family is recorded independently. Test metrics are descriptive comparisons; they cannot choose a winner, modify thresholds, retrain or change the preregistered experiment.

Reports include class-specific FROC, lesion sensitivity, positive-image sensitivity, patient-level sensitivity, false positives per image, localization-confidence Brier/ECE/reliability bins and patient-cluster bootstrap intervals.

Detection-confidence calibration measures agreement between emitted boxes and reader boxes. It is not malignancy probability, cancer risk or pathology evidence.

## Data admission

The benchmark freeze record binds the exact canonical spatial-manifest SHA-256, patient-split SHA-256 and accepted AIME DatasetRecord SHA-256, in addition to the frozen dataset protocol, source ID and exact candidate family set.

Training requires accepted source rights/local authorization, source integrity, stable patient identity, coordinate-system evidence and target-specific explicit known-negative evidence. UNKNOWN annotations never become negatives.

VinDr-Mammo's public study/exam keys are not accepted as stable longitudinal patient identifiers. Unannotated BI-RADS 2 images remain UNKNOWN. Mammo-MX BI-RADS/density labels are not lesion boxes.

## Failure semantics

- A candidate can be resumed only from a hash-valid validation manifest and checkpoint with matching code commit/tree and input/protocol hashes.
- An incomplete candidate folder without a validation-frozen manifest requires manual inspection; it is not overwritten.
- The shared sealed-test receipt is unique per dataset and is never reset.
- Any failure after receipt creation consumes the release. A rerun requires a new approved test release and protocol version.
- Test metrics are descriptive only; no post-test candidate selection or threshold adjustment is permitted.

## Remaining work

This benchmark trains bounding-box localization only. Point localization, lesion-mask segmentation and a separate lesion-characterization model remain separate tasks. Epistemic/aleatoric uncertainty, ensemble disagreement, OOD/domain-shift detection and external-domain validation remain unimplemented.

Malignancy remains BLOCKED until auditable correspondence links source image, lesion, patient, specimen and lesion-specific histopathology result. Reader consensus and BI-RADS are not pathology.

## Operational workflow

Use scripts/detection_benchmark.py:

1. Freeze a dataset-specific protocol through the approved Research OS process.
2. Freeze BENCHMARK.json against the exact canonical spatial manifest, patient split and AIME DatasetRecord.
3. Commit the generated benchmark manifest and freeze record; the local approval record is explicitly unsigned.
4. Run preflight to verify governance, hashes, patient partitions and train/validation image files without resolving test DICOM paths.
5. Train all three candidates and evaluate them under one shared test receipt.

PowerShell commands and artifact definitions are documented in docs/research/pathways/full-field-detection/BENCHMARK_WORKFLOW.md.

## Evidence boundary

The code and synthetic tests validate software contracts. No real mammography cohort has passed every admission gate, so no real detector checkpoint, real-cohort FROC, external-domain performance, clinical validation or clinical-use authorization is claimed.
