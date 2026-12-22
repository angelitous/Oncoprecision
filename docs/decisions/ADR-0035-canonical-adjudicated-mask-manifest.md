# ADR-0035 — Canonical adjudicated mask manifest

**Status:** Proposed for review  
**Date:** 2026-12-14  
**Scope:** E0.20 / ROI anatomy, supervised BCQE tissue composition and lesion segmentation  
**Intended use:** retrospective computational research only

## Context

The MVP has three distinct segmentation targets: whole-breast/pectoral anatomy, tissue composition, and lesion contours. Their labels, view applicability, evidence requirements and scientific endpoints differ. A generic binary-mask convention would allow incorrect substitutions: density grades or FCM memberships could be passed as tissue truth, reader boxes could be passed as lesion contours, or a pectoral CC view could be silently converted into an empty/background mask.

A source-independent mask contract is needed without merging these task families or weakening their reference standards.

## Decision

### 1. One manifest is bound to one task family and protocol

The canonical contract is implemented in:
- src/oncoprecision/datasets/masks.py
- scripts/mask_dataset.py
- docs/schemas/canonical-mask-manifest.schema.json
- docs/data/canonical-adjudicated-mask-manifest.md
- tests/test_mask_dataset.py

The root fields bind task ID/family, AIME record, source rights, source integrity, full-cohort coverage, verified patient linkage, adjudication evidence, source-grid coordinate semantics and source/annotation manifests. Each target independently binds its mask protocol ID, status and semantic digest. This is required because ROI has separate whole-breast and pectoral protocols. The closed schema rejects unknown fields.

### 2. Anatomical, tissue and lesion masks remain distinct

- ROI anatomy contains separate targets: whole_breast (BREAST=1, CC/MLO) and pectoral_muscle (PECTORAL=1, MLO only; CC is NOT_APPLICABLE).
- Supervised BCQE composition contains one tissue_components target with ADIPOSE=1, FIBROGLANDULAR=2, OTHER=3, UNCERTAIN=4, applicable to CC/MLO.
- Lesion segmentation contains one lesion_contours target with a class map defined by its frozen lesion-contour protocol. Reader boxes are not contours.

A manifest may not relabel one task's output as another task's reference.

### 3. Adjudication and artifact rules

Each target declares applicable/not-applicable views, a contiguous class map, at least two required readers, adjudication required and mutually exclusive classes.

Each annotated mask is a single uint8 2D .npy class-index array on the exact original DICOM pixel grid. Value 0 is background; foreground IDs come from the target class map. The artifact binds byte hash, present classes, positive class-pixel counts, at least two independently hashed reader masks with distinct pseudonymous identities, and a structured adjudication record. The adjudication record binds adjudicator HMAC, method, outcome and the same evidence digest as the artifact. The loader disables pickle, verifies path confinement and symlinks, exact byte hashes for both adjudicated and reader-input arrays, shape, dtype and allowed class IDs. Pairwise reader Dice/IoU and pixel agreement are available as descriptive QA; any acceptance threshold must be preregistered in the task protocol.

### 4. Four states are mandatory

- ANNOTATED: one validated mask artifact, no negative evidence.
- KNOWN_NEGATIVE: no mask artifact, but explicit source-specific negative evidence and a policy ID. Whole-breast anatomy and tissue_components reject this state because they require pixel-level references; KNOWN_NEGATIVE is reserved for targets where absence is a valid protocol-defined endpoint.
- UNKNOWN: neither artifact nor negative evidence; excluded from loss and reference metrics.
- NOT_APPLICABLE: neither artifact nor negative evidence, allowed only on a view declared not applicable for that target.

Unknown and not-applicable pixels are never synthesized as background. Missing annotation is not negative evidence.

### 5. Split unit and pre-patch partitioning

The split contract groups by verified patient HMAC and is generated before tiling, patch sampling or augmentation. It binds the exact mask-manifest digest, deterministic seed, disjoint patient assignments, image counts, per-target annotation states and class-pixel denominators. It is label-blind. Every target must have annotated reference images and positive support for every declared class in each partition; otherwise the splitter fails closed.

### 6. Model/training boundary

The generic task-specific trainer is implemented in src/oncoprecision/training/segmentation.py and scripts/mask_train.py. Its execution protocol is ADR-0036. It provides a non-pretrained U-Net, patient splitting before tiles, ignore-index handling, cross-entropy plus soft-Dice loss, validation-only equal-patient foreground Dice selection, per-class Dice/IoU/sensitivity, patient-cluster bootstrap and one-time sealed-test access. One run consumes exactly one target/protocol pair.

The current mask protocols are DRAFT. Local expert masks are not yet admitted; VinDr boxes do not satisfy lesion-mask reference requirements; Mammo-MX density grades do not satisfy tissue-mask requirements. The runner is implemented and synthetic-tested as software, but no real segmentation training or performance result exists.

## Consequences

- Each segmentation task has an explicit and independently auditable reference standard.
- Pixel masks cannot be confused with breast density, reader boxes or unsupervised memberships.
- Patient leakage is prevented at the patient-group level before any derived tile or patch exists.
- The mask manifest and split can be validated without opening protected image/mask arrays.
- The contract supports future multiple source adapters, while a manifest remains specific to one task/protocol.
- Software validation does not establish data rights, reader expertise, reference truth, external generalization or clinical utility.

## Acceptance tests

1. Manifest admission fails without accepted AIME/rights, source integrity, patient identity, protocol, reader-adjudication or coordinate evidence.
2. Task ID/family, target IDs, classes and view applicability match the task-specific contract.
3. The ROI breast and pectoral targets remain separate; pectoral CC is explicitly NOT_APPLICABLE.
4. Tissue component labels cannot be replaced by D1-D4 or FCM memberships.
5. Lesion boxes cannot be treated as lesion contours.
6. ANNOTATED, KNOWN_NEGATIVE, UNKNOWN and NOT_APPLICABLE states obey mutually exclusive artifact/evidence rules.
7. Mask files are single uint8 .npy arrays with exact DICOM-grid shape, digest, allowed class IDs and matching class counts.
8. Unsafe paths, symlinks, patient leakage, duplicate image content and split/hash mismatches fail closed.
9. Deterministic patient splits occur before any tile extraction and preserve target/class denominators.
10. No clinical or external-validity claim is derived from synthetic software tests.
