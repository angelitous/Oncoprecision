# ADR-0032 — First patient-grouped BCQE density training pipeline

**Status:** Proposed for review  
**Date:** 2026-12-13

## Context

The repository contains DICOM intake, source-file hashing, HMAC-based patient pseudonyms, explicit dataset-governance admission and an experimental BCQE pathway. The initial acquisition connector downloaded only `B0.zip` and `Metadata.csv`. That is a pilot subset, not a complete A-D density cohort. A model-training path must therefore solve the complete source inventory and local admission contract before touching pixel data.

The BCQE pathway must also preserve the measurement distinction between the source `Breast Density` label, BI-RADS assessment B0-B6, 2D tissue masks and volumetric breast density.

## Decision

1. Extend the existing Mammo-MX downloader to select B0-B6 archives, while keeping B0 as the default low-volume pilot. Pin the Zenodo record, version, license, file inventory and MD5 values; calculate SHA-256 locally; CRC-check and safely extract each archive.
2. Reuse `DatasetRecord`, the existing governance admission states and AIME HMAC patient pseudonyms. Do not implement a second patient-identity or governance subsystem.
3. Add a dataset audit that reconciles Metadata.csv rows with DICOM filename tokens, verifies any retained PatientID in memory, and HMACs the documented six-digit ImageID patient token when PatientID was scrubbed. The token is keyed by source file SHA-256, HMACed within the dataset-id namespace and never persisted. The audit checks supported 2D DICOM structure and pixel decoding, then emits a path-minimized manifest with source/pixel hashes and pseudonymized patient references.
4. Keep all pixel decoding behind `DatasetAdmissionStatus.ACCEPTED`. A public license, the source paper's ethics status or a successful download does not replace local institutional, privacy and consent/ethics evidence.
5. Require complete B0-B6 archive coverage for a four-class research split. Partial and B0-only acquisitions may be used for technical software tests, not for the A-D model claim.
6. Create deterministic train/validation/test partitions at the patient level using a stratified-group assignment that balances patient-level density-class presence. Store the seed, source manifest hash, ratios and class counts. Reject patient overlap or any patient not assigned exactly once.
7. Implement a first non-pretrained CNN baseline with full-field aspect-preserving letterboxing, percentile intensity scaling, MONOCHROME1 inversion, patient-balanced sampling and class-weighted cross entropy. Keep source reader density as the only target; keep BIRADS B0-B6 separate.
8. Select checkpoints using validation cross-entropy only. Evaluate the sealed test partition once after checkpoint freeze. A local exclusive receipt prevents accidental repeat test access for the same dataset manifest.
9. Report QWK, macro-F1, balanced accuracy, per-class sensitivity/specificity/F1, Brier score, ECE, confusion matrix and patient-cluster bootstrap intervals. The point metrics are image-level; the bootstrap sampling unit is patient.
10. Save model weights, training history, evaluation and a SHA-256 run manifest linked to dataset/split/config/code/environment/seeds. Data and patient identifiers remain outside Git.

## Rationale

- Patient-level grouping prevents bilateral breasts, multiple projections or multiple examinations from the same patient crossing partitions.
- Image-level prediction is the narrowest directly supported task by the currently visible source labels; patient-level aggregation would require an explicit exam/breast linkage and aggregation protocol.
- QWK acknowledges that adjacent ordinal errors are less severe than distant class errors. Macro-F1/balanced accuracy expose class-specific imbalance. Calibration metrics show whether predicted probabilities are reliable; they do not establish clinical risk calibration.
- Patient-cluster bootstrap preserves within-patient dependence rather than treating each image as an independent sample.
- The model is a non-pretrained baseline to validate the data and experiment lifecycle before adding larger architectures or data augmentation.
- The test receipt is a conservative local workflow control; it is not WORM, a remote transparency log, a signature or protection against a privileged operator.

## Alternatives rejected

- **Train on B0 only:** invalid for the A-D density target and class-coverage requirement.
- **Random image split:** leaks patients across partitions through bilateral images or CC/MLO views.
- **Treat BI-RADS assessment as density:** conflates two distinct annotations.
- **Use density labels as segmentation masks:** invalid; no pixel-level reference masks are supplied by the source description.
- **Train malignancy model from BIRADS:** invalid; BI-RADS is not pathology and this task has no pathology-linked target.
- **Pretrained model immediately:** rejected until decoder, normalization, class distribution, split integrity and a transparent first baseline are audited.
- **Repeated test runs for model selection:** rejected; model selection must be limited to train/validation, with one final test access.

## Consequences and limits

- Full acquisition requires downloading approximately 74.6 GB of compressed archive files as indexed by Zenodo, plus storage for extracted DICOM.
- The current dataset-record template remains `REQUIRES_REVIEW`; local governance evidence must be completed independently.
- ImageID-to-PatientID format matching is source-schema-specific and fails closed when it does not match.
- The model uses decoded stored pixel values, excludes declared PixelPaddingValue/PixelPaddingRangeLimit values during per-image percentile scaling, and does not apply DICOM Modality LUT or VOI LUT in v0.1. This preprocessing choice requires future reference benchmarking.
- Patient-balanced sampling reduces domination by patients with more images, but does not convert correlated images into independent observations.
- Patient-cluster bootstrap does not remove source-cohort selection bias or domain shift.
- The local run manifest is hash-linked but not Ed25519 signed or remotely anchored; E0.17/E0.18/E0.19 campaign integration remains future work.
- The branch adds test code but must not claim a CI pass until workflows actually allocate runners and execute. It must not claim that a real Mammo-MX audit or training run occurred until the data is acquired and the local gates pass.
- No diagnosis, cancer detection, malignancy classification, clinical use, patient-care recommendation or regulatory conformity is claimed.

