# ADR-0036 — Task-specific adjudicated-mask U-Net training and sealed test

**Status:** Proposed for review  
**Date:** 2026-12-14  
**Scope:** E0.20 / ROI anatomy, BCQE supervised tissue composition and lesion segmentation  
**Intended use:** retrospective computational research only

## Context

ADR-0035 defines a canonical adjudicated-mask manifest with task-specific targets, patient linkage, source-grid mask artifacts and explicit annotation states. A reusable path from an admitted manifest to a checkpoint and a one-time test evaluation is now required. It must preserve the separation between breast anatomy, tissue components and lesion contours, and must never turn missing annotations or DICOM padding into background.

## Decision

### 1. One run equals one target and one frozen protocol

The runner is `oncoprecision.training.segmentation.train_mask_unet`, exposed through `scripts/mask_train.py` and the shared training dispatcher.

A manifest may contain several targets, but every run selects exactly one target and verifies that target's protocol ID, FROZEN status and semantic SHA-256. The Research OS freeze receipt is independently hash-verified. Whole-breast and pectoral masks therefore execute as separate runs, even when present in the same ROI manifest.

### 2. Fail-closed preflight comes before Torch and pixel access

The runner verifies external data/manifest paths, canonical mask semantics and hash, target-specific protocol and Research OS linkage, canonical freeze receipt, accepted AIME DatasetRecord and byte hash, patient-grouped split/hash, clean Git commit/tree, and non-empty train/validation/test reference partitions. Only after these gates does it import PyTorch or resolve selected data files.

The presence of the trainer does not admit a source. Task/dataset compatibility, rights, ethics/privacy, local authorization, patient identity and reader adjudication remain independent admission gates.

### 3. Input, annotation and tiling policy

Only supported 2D FFDM DICOM is accepted. The loader verifies source-file SHA-256, decoded-pixel SHA-256 and original dimensions. It applies the DICOM Modality LUT/Rescale representation, excludes PixelPaddingValue/RangeLimit, normalizes valid pixels with per-image 0.5th/99.5th percentiles, inverts MONOCHROME1 and does not apply display VOI/window transforms.

Patient partitions are created before source-grid non-overlapping tiles. Invalid DICOM pixels and tile padding receive ignore index 255. UNKNOWN and NOT_APPLICABLE are excluded. A KNOWN_NEGATIVE yields an in-memory background mask only when explicit target-specific negative-policy evidence is present.

### 4. Model and optimization

Use a 2D U-Net with random initialization and no pretrained weights. Input is one normalized grayscale channel. The loss is cross-entropy plus soft Dice. A batch containing only ignore-index pixels contributes differentiable zero and is skipped by the optimizer; weight decay must not update the model on an all-ignore batch.

### 5. Validation-only checkpoint selection and sealed test

Train only on train patients. After each epoch, aggregate validation tile confusion matrices by patient. Select the checkpoint using macro mean Dice over foreground classes with equal weight per patient; background is excluded from the selection estimand. The selection summary must not serialize patient HMAC keys.

After the checkpoint and validation result are fixed, atomically claim one O_EXCL test-access receipt scoped to dataset and target. Only then may test DICOM and mask bytes be resolved or decoded. A partial or failed test access does not automatically reset the receipt.

### 6. Reporting and provenance

Report aggregate class Dice/IoU/sensitivity, equal-patient foreground metrics and patient-cluster bootstrap intervals. Patients—not pixels, images or tiles—are the resampling unit. Bind target, protocol semantic and file digests, freeze receipt, mask manifest, split, AIME record, Git commit/tree, checkpoint and test receipt into the run manifest. Patient HMAC keys remain internal and are not serialized.

### 7. Runtime and current evidence boundary

PyTorch is optional and is imported only after preflight. Pure NumPy tests cover source-grid tiling, ignore-index padding, DICOM modality normalization, patient estimands and receipt logic. Optional Torch model-forward/loss tests execute only when the training extra is installed; standard CI does not download Torch.

All current mask protocols remain DRAFT, and no local expert-mask cohort is admitted. No real U-Net run, external benchmark or clinical performance is claimed.

## Consequences

- One reusable engine supports several segmentation tasks without conflating target taxonomies or protocols.
- Patient leakage is prevented before tile creation.
- Padding, UNKNOWN and NOT_APPLICABLE cannot silently become background.
- Model selection is separated from test evaluation.
- Equal-patient estimands prevent large image/pixel regions from dominating validation selection.
- Software tests do not establish data rights, reader expertise, reference truth, external generalization or clinical utility.

## Acceptance tests

1. DRAFT, wrong-target, mismatched-hash or unlinked protocols block before Torch import.
2. Research OS, AIME, rights, patient identity, adjudication and split gates pass before pixel access.
3. Source-file and pixel hashes, dimensions and modality normalization are verified.
4. Padding, UNKNOWN and NOT_APPLICABLE receive ignore index; only explicit KNOWN_NEGATIVE evidence authorizes background.
5. All-ignore batches contribute zero gradients and do not trigger optimizer updates.
6. Checkpoint selection uses validation-only equal-patient foreground Dice.
7. Test receipt is atomically claimed before test image/mask access.
8. Bootstrap resamples patients and never serializes HMAC identifiers.
9. Run manifest binds source, protocol, code, checkpoint and test-receipt hashes.
10. No real-data or performance claim is made before a governed expert-mask cohort passes admission.
