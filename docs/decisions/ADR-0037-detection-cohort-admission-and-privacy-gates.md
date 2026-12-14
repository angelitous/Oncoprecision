# ADR-0037 — Detection cohort admission, patient linkage and privacy gates

**Status:** Accepted engineering decision  
**Date:** 2026-12-14  
**Scope:** E0.23 / Detection Intelligence  
**Intended use:** retrospective computational research only

## Context

A bounding-box detector cannot be trained reproducibly from a dataset name or annotation CSVs alone. The cohort must establish rights, longitudinal patient grouping, image/annotation correspondence, source coordinate semantics, explicit negatives, complete development-set coverage and privacy review. AIME already produces keyed internal patient pseudonyms and a source-file SHA-256 inventory, but its governance report does not certify pixel-level de-identification.

## Decisions

1. **Patient linkage.** Use AIME `patient_internal_id` only when each DICOM's exact file SHA-256 maps to a `VALID` 2D mammography intake entry. Derive a second research HMAC using a separate protected key. Never substitute study, exam or image IDs for patient identity. Public VinDr-Mammo 1.0.0 is blocked for patient-grouped training because its public schema does not establish a longitudinal patient ID.
2. **Source privacy.** Require reviewed de-identification evidence covering direct identifiers, private tags, burned-in annotation and pixel-level review. The importer does not rewrite or anonymize source DICOM. Its content-addressed copy preserves bytes exactly.
3. **Cohort coverage.** A reviewed source inventory must enumerate the complete eligible development partition and exclude the source test partition. Every DICOM in that inventory must appear exactly once in the import manifest.
4. **Reference states.** POSITIVE requires a valid source box. KNOWN_NEGATIVE requires task-specific source evidence for that image. UNKNOWN has no boxes and no negative evidence and is excluded from supervised loss/reference metrics. Absence of a box is never sufficient to declare a negative.
5. **Coordinates.** Boxes use the original stored DICOM pixel grid with explicit axis/origin and inclusive/exclusive edge semantics. Unsupported coordinate conventions must be converted under a documented, reviewed transform before import.
6. **Traceability.** The canonical spatial manifest hashes the exact DatasetRecord, AIME intake manifest, cohort import file, source inventory, annotation file and independent rights/privacy/coverage/patient/coordinate/negative evidence.
7. **Training/test.** Freeze one protocol per family on the same admitted cohort and patient partition. Screen candidates on validation only. Reproduce the winning checkpoint exactly before the single sealed-test release. No candidate comparison is made on test.
8. **Limits.** This is not a clinical device or privacy anonymization service. Box references do not establish malignancy. Pathology linkage, point localization, lesion masks, external validation and OOD assurance are separate pathways.

## Consequences

Sources without authorized stable longitudinal patient identity, documented coordinate convention, explicit negatives or reviewed privacy/coverage evidence cannot enter this detection training cohort. This is a deliberate data-quality and leakage-prevention boundary.
