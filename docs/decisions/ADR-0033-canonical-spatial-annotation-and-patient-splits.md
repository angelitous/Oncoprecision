# ADR-0033 — Canonical spatial annotation and patient-split contract

**Status:** Proposed for review  
**Date:** 2026-12-14  
**Scope:** E0.20 / Detection Intelligence  
**Intended use:** retrospective computational research only

## Context

Detection Intelligence consumes spatial reader references, not breast-level classes. Source datasets differ in image layout, patient/exam identifiers, finding taxonomies, coordinate conventions, negative-label coverage, licensing and test-release policies. A missing box is not proof of no lesion. A study/exam identifier is not necessarily a longitudinal patient identifier. A source annotation may be a reader-localization reference without pathology confirmation.

VinDr-Mammo provides per-image reader boxes but its public annotation schema does not establish a stable longitudinal patient identifier. Its BI-RADS 2 findings were not marked. This prevents the current VinDr adapter from certifying patient-level isolation or converting unannotated BI-RADS 2 images into known negatives. An adapter must not bypass these constraints by using study IDs as if they were patient IDs.

## Decision

### 1. Source adapters emit a canonical spatial manifest

The canonical contract is implemented in:

- src/oncoprecision/datasets/spatial.py
- scripts/spatial_detection.py
- tests/test_spatial_dataset.py

Each image record contains:
- a stable non-identifying image UID and SHA-256 for the source file and decoded pixel array;
- a verified patient-group HMAC, not a raw patient identifier and not merely a study/exam key;
- a relative source path constrained to the supplied data root;
- source image dimensions and annotation state;
- source-coordinate XYXY finding boxes with class ID, annotation source/type and reader count; or
- explicit negative-evidence metadata, or the state UNKNOWN.

The top-level manifest binds the AIME DatasetRecord, rights evidence, source manifest, annotation manifest, patient linkage, coordinate-semantics evidence and negative-policy evidence using SHA-256. Manifest hashes use canonical JSON serialization.

### 2. Three annotation states are mandatory

- POSITIVE: one or more validated reader-adjudicated boxes; a positive image cannot also declare negative evidence.
- KNOWN_NEGATIVE: zero boxes plus a source-specific evidence record and predeclared negative-policy ID.
- UNKNOWN: zero boxes and no negative evidence. UNKNOWN images are excluded from supervised loss and reference-based metrics; they are never mapped to background.

A source may call an image negative only when its own protocol proves that the relevant annotation scope was covered. A breast-level class alone is not automatically a lesion-negative reference unless the source-specific protocol explicitly establishes that interpretation and its limits.

### 3. Patient-level splits precede crops and tiles

The canonical split contract groups all images by verified patient HMAC before tiling, patch generation or augmentation. It creates disjoint train, validation and test patient sets with an immutable dataset-manifest hash, fixed seed and explicit denominators.

The current splitter requires positive and known-negative reference images in each partition. It fails closed when the patient count or per-partition reference coverage is insufficient. It does not accept study/exam grouping as a substitute for patient grouping.

### 4. No image data are opened by manifest and split validation

The spatial manifest loader, validator and split generator only inspect canonical JSON metadata. Source-specific training adapters are responsible for resolving/hash-verifying selected train/validation files. Test pixels must remain inaccessible until the pathway protocol is frozen and a separate release procedure authorizes test evaluation.

### 5. A canonical manifest is not a detector trainer

This ADR does not select Faster R-CNN, RetinaNet, YOLO, MONAI or another detector. The architecture, tiling strategy, multi-class loss, coordinate inversion, candidate merging/NMS, FROC operating points and clustered confidence intervals require a separate detector-trainer ADR and synthetic integration tests.

The current adapter registry remains PARTIAL for detection. It lists the VinDr source audit and canonical spatial contract, but it does not claim detector training.

## Consequences

- Source-specific annotation adapters can be evaluated independently and feed a common training contract.
- Data with unknown annotation coverage cannot silently become negative examples.
- Unverified patient linkage blocks patient-level splitting and training.
- Coordinate provenance and known-negative semantics become explicit preconditions.
- A future detector model can be validated against synthetic canonical manifests before any real image cohort is admitted.
- No FROC value, detector accuracy, pathology performance or clinical utility is claimed by this ADR.

## Acceptance tests

1. Manifest admission fails without accepted AIME/rights evidence or verified patient linkage.
2. Manifest admission fails when coordinate semantics or negative policy lacks a hash-linked evidence record.
3. Positive, known-negative and unknown states remain disjoint and semantically valid.
4. Invalid boxes (non-finite, zero-area, out-of-bounds, wrong class) are rejected.
5. Unsafe paths, symlinks, mismatched file hashes and duplicate image content are rejected when selected files are resolved.
6. Splits are deterministic, patient-disjoint, bound to the exact spatial-manifest hash and have positive/known-negative references in each partition.
7. UNKNOWN images are never counted as negatives or used in supervised loss/reference metrics.
8. VinDr-Mammo remains PARTIAL_NOT_EXECUTABLE until a verified patient identity source and patient-level split become available.


## E0.23 — VinDr-Mammo source-cohort conversion

The E0.23 adapter converts only the audited source training split into the canonical spatial manifest, after: (1) accepted AIME DatasetRecord and credentialed DUA evidence; (2) each source training study is assigned a stable opaque, non-reversible patient-group token generated by the source data custodian; (3) coordinate origin/edge convention is verified by original-resolution overlay review and bound to the reviewed CSV digest; and (4) the BI-RADS 1/no-box negative policy is explicitly approved. BI-RADS 2, 3, 4 or 5 without a finding box remains UNKNOWN.

Source DICOMs are materialized under content-addressed local paths. The canonical manifest never stores raw study IDs or patient-group tokens. The original source test annotation rows are not parsed and its DICOM pixels are never opened. VinDr's source schema does not include a per-box reader count in the audited annotation rows, so canonical reader_count is nullable; it is not imputed. Real cohort execution remains blocked until the source custodian and independent reviewers supply the required evidence. A synthetically tested builder is not a real-data admission.
