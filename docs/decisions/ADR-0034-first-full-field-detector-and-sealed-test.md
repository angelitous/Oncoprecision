# ADR-0034 — First full-field detector baseline and sealed-test procedure

**Status:** Proposed for review  
**Date:** 2026-12-14  
**Scope:** E0.20 / Detection Intelligence  
**Intended use:** retrospective computational research only

## Context

E0.20 now has a canonical spatial annotation contract, but not every source can yet satisfy patient-level identity or known-negative semantics. VinDr-Mammo's public annotation files provide reader-localization boxes and study/exam identifiers, not verified stable longitudinal patient identity. The VinDr adapter therefore remains PARTIAL_NOT_EXECUTABLE. A detector model must not be used to bypass that data-source limitation.

A reusable model trainer is still needed for future spatial datasets whose source adapters can produce a complete canonical spatial manifest and a patient-disjoint split.

## Decision

### 1. Select a small, non-pretrained baseline

The first detector adapter is TorchVision Faster R-CNN with MobileNetV3-Large-FPN, initialized without external pretrained weights. It is a research baseline, not a final architecture selection. The default input representation maps a normalized mammography image to three identical channels; the model's internal resize preserves image aspect ratio and returns source-image coordinate boxes.

The optional dependency extra is:

~~~powershell
py -3 -m pip install -e ".[detection]"
~~~

Torch and TorchVision are pinned to a mutually compatible release range in the optional extra. The core package and GitHub CI do not download either dependency.

### 2. Input contract

The trainer accepts only:
- a canonical spatial manifest whose AIME, rights, source, annotation, patient-linkage, coordinate-semantics and negative-policy evidence is hash-bound;
- patient_identity_status=VERIFIED;
- a patient-level split manifest bound to the exact spatial-manifest hash;
- POSITIVE images with validated source-coordinate XYXY boxes;
- KNOWN_NEGATIVE images with explicit source/policy evidence;
- UNKNOWN images excluded from supervised loss and reference-based metrics;
- an ACCEPTED AIME DatasetRecord whose bytes match the manifest's record hash; and
- a dataset-specific FROZEN protocol with a hash-linked freeze record.

The split must contain each declared finding class and explicit known-negative examples in train, validation and test. Insufficient patient or reference coverage blocks training rather than silently dropping the class.

### 3. Validation-only model selection

Train using only the train patient set. At each epoch, run full-field inference on validation images. Select the checkpoint by macro mean sensitivity across prespecified FP/image operating points at the protocol's primary IoU threshold. Select each class/operating-point score threshold on validation only.

The source test partition is never path-resolved or opened during training or validation. Once the best checkpoint and validation thresholds are frozen, the runner atomically creates one O_EXCL sealed-test receipt. Only after that claim can it resolve, hash and decode test DICOM files. The receipt is not automatically reset after a partial or failed test run.

Protocol freezing uses the Research OS canonical receipt. The semantic protocol digest excludes its own digest field and the linked freeze-receipt digest to avoid a circular hash; the receipt then binds that semantic digest and is itself protected by its canonical record hash. The frozen protocol stores the receipt hash, while the run manifest separately records the raw protocol-file SHA-256. The trainer revalidates both the receipt and protocol file at the end of execution.

### 4. Test reporting

After the one-time release, report:
- class-specific FROC curves at the prespecified IoU thresholds;
- lesion sensitivity, false positives and FP/image at validation-selected thresholds;
- patient-cluster bootstrap confidence intervals for sensitivity and FP/image;
- patient/image/reference denominators and test-access receipt hash;
- protocol, dataset, split, checkpoint, code commit/tree and artifact hashes.

Reader-localization references remain reader localization. No pathology, cancer diagnosis or clinical performance claim is inferred.

### 5. No tiling/ROI suppression in this baseline

The input representation is frozen as: decode stored DICOM pixels; apply the DICOM Modality LUT/Rescale representation; exclude PixelPaddingValue/RangeLimit from intensity estimation; normalize each image using its valid-pixel 0.5th and 99.5th percentiles; invert valid MONOCHROME1 values; replicate the normalized grayscale plane to three input channels. VOI LUT/window display transforms are not applied. Source boxes remain in original pixel coordinates and are not rewritten by intensity preprocessing.

The first baseline trains on the complete DICOM field after the model's documented internal resize. It does not crop to a heuristic ROI or let ROI output suppress candidates. Tiling, source-coordinate inversion, overlapping-tile merge, class-aware NMS changes and large-format memory optimization require their own ADR and equivalence tests before use.

## Consequences and limitations

- The trainer is model-family-specific but dataset-agnostic after canonical adaptation.
- It cannot make a source eligible. VinDr remains blocked until patient-level linkage and the remaining source/governance gates are independently evidenced.
- A dataset with no explicit negative evidence or unverified coordinate semantics is not trainable.
- The current protocol is DRAFT and cannot be executed. A source-specific protocol and freeze record must be committed before training.
- A one-time test receipt improves auditability but is not an external WORM service; repository/data-store administrators remain within the trust boundary.
- A TorchVision synthetic smoke test is distinct from real cohort execution, FROC performance or external validation.
- Detector performance must not be described as pathology-confirmed sensitivity.

## Acceptance tests

1. DRAFT or hash-mismatched protocol blocks before image access.
2. Missing/changed freeze record blocks before image access.
3. Non-accepted AIME record or hash mismatch blocks before image access.
4. Unknown annotations never enter a training target or reference denominator.
5. Train and validation images are resolved before training; test images are not resolved until the checkpoint is frozen and the one-time receipt is created.
6. Repeated test access is rejected.
7. Checkpoint selection and score threshold selection depend on validation only.
8. Patient-cluster bootstrap resamples patient groups, not individual images.
9. Synthetic DICOM/model smoke testing does not update the real-data evidence or claim source performance.
