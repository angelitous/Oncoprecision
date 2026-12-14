# Task Contract — OncoPrecision

**ID:** ONCOPRECISION-TASK · **Version:** 1.0 · **Owners:** Blocks 03–04; governed by Block 05  
**Schema:** `schemas/contracts/v1/task.schema.json` · **Status:** reference specification

## Purpose

Define one falsifiable computational or measurement task: operational target, analysis unit, inputs, label semantics, reference standard, dataset eligibility, split policy, endpoints and claim boundary. A task is not just a model name. Different targets or reference standards require distinct task IDs even when they share images or a model backbone.

Do not collapse image-level density, pixel tissue segmentation, full-field lesion detection, lesion malignancy and equipment QA into one task.

## Reference standard

Every task identifies how its reference was produced, unit, source/reader, adjudication, known-negative process and limitations. Types may include source-reader density, dual-reader anatomical masks, expert tissue masks, reader-adjudicated boxes/contours, audited image–lesion–patient–specimen–histopathology linkage, known-geometry phantom, repeat acquisition or explicitly no external reference for exploratory clustering.

No reference means exploratory output only; do not calculate supervised accuracy against a proxy label.

Pathology-linked malignancy is separate and blocked unless image-to-lesion, patient-to-specimen and specimen-to-histopathology correspondences are audited, including sampling/time relationship. An unbiopsied case is not benign.

## Label semantics

Spatial classes use:
- `POSITIVE`: qualifying reference finding present and spatially annotated;
- `KNOWN_NEGATIVE`: source protocol confirms review for this class under a defined negative process;
- `UNKNOWN`: reliable positive or negative reference absent.

Missing annotation/row/box, incomplete reader coverage or absent finding is UNKNOWN, not negative.

Non-substitution rules:
- BI-RADS D1–D4 is an ordinal reader-density label, not pixel tissue mask, lesion label or pathology.
- FCM membership is fuzzy membership/ambiguity, not anatomical truth or calibrated probability.
- Lesion box/contour is not whole-breast mask.
- Phantom measurements/scanner descriptors are not patient-disease labels.

## Dataset compatibility

The current exact task/dataset eligibility source is `docs/research/registry/task_dataset_compatibility.json`. Task records may document required evidence but must not fork or duplicate the registry. Each binding identifies dataset ID/version, decision, registry version, annotation set/reference standard, evidence and blockers.

Only `ELIGIBLE` can proceed, with rights/privacy authorization as separate gates. `POTENTIAL_AFTER_AUDIT`, `NOT_ASSESSED` and `BLOCKED` are non-executable.

Task families include ROI anatomy; BCQE exploratory composition; supervised tissue segmentation; reader-density agreement; NVCE feature stability/calibration; MLLE 2D measurement; full-field detection; lesion segmentation; pathology-linked malignancy; uncertainty/OOD; physical/equipment QA.

## Split and leakage

Use verified patient groups for patient-image studies; independent acquisition blocks for phantom/repeatability; test-case IDs for synthetic software tests (no clinical holdout). For supervised research, all images, views, breasts, lesions, crops, tiles and augmentations from one patient remain in one partition. Split before sample expansion.

Unverified patient linkage blocks patient-independent claims. Any different split unit requires a frozen protocol and narrower claim.

## Method and endpoints

Freeze baseline/method, primary and secondary endpoints, metric definitions, operating point/matching rules, analysis unit, missingness/abstention, uncertainty/CI, calibration/OOD, external-domain and subgroup plans, and explicit limitations.

Task-compatible examples:
- Detection: FROC, lesion sensitivity at prespecified FP/image; evaluate in source coordinates after inverse tile transforms.
- Segmentation: Dice/IoU/boundary metrics against appropriate adjudicated pixel reference.
- Reader density: QWK/macro-F1/calibration, not tissue composition.
- Feature stability: ICC/CV/agreement and domain stability; fit feature selection inside training folds.
- MLLE: bias/repeatability/agreement; physical units require validated scale.
- Physics/QA: traceable metrology, repeatability and uncertainty budget.
- FCM: cluster stability and ambiguity; permutation-aligned reference agreement only if reference exists.

ROI may supply context but must not silently suppress full-field detection. Candidates outside ROI remain and may emit ROI-discordance QC.

## Example

~~~json
{
  "schema_version": "1.0", "contract_type": "TASK",
  "task_id": "detection-lesion-localization", "task_version": "1.0.0", "pathway_id": "full-field-detection", "task_family": "OBJECT_DETECTION",
  "target": {"name": "reader-adjudicated mass localization", "description": "Locate mass findings in conventional 2D FFDM.", "analysis_unit": "FINDING", "claim_boundary": "retrospective localization research only"},
  "inputs": {"required_contracts": ["DATASET", "IMAGE"], "accepted_representation_roles": ["NATIVE_FOR_PROCESSING", "DERIVED_ANALYSIS"], "requires_full_field": true, "requires_coordinate_provenance": true},
  "labels": {"ontology_id": "source-audited-mass-v1", "annotation_types": ["BOUNDING_BOX"], "missing_annotation_semantics": "UNKNOWN_NOT_NEGATIVE", "negative_states": ["POSITIVE", "KNOWN_NEGATIVE", "UNKNOWN"]},
  "reference_standard": {"reference_standard_id": "reader-adjudicated-spatial-v1", "type": "READER_ADJUDICATED_SPATIAL_ANNOTATION", "adjudication_status": "REQUIRES_REVIEW", "minimum_evidence": ["source annotation audit", "coordinate audit", "patient linkage audit"]},
  "dataset_eligibility": [],
  "split_policy": {"split_unit": "PATIENT", "required_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST", "patient_linkage_required": true},
  "endpoints": [{"endpoint_id": "mass-froc", "role": "PRIMARY", "metric": "FROC", "reference_standard_id": "reader-adjudicated-spatial-v1"}],
  "status": "SPECIFIED", "created_at": "2026-12-14T00:00:00Z"
}
~~~

Empty eligibility intentionally blocks execution until registry and evidence gates pass.

## Acceptance tests

Reject missing target/unit/reference/claim boundary; incompatible label use; missing labels coerced negative; malignancy without exact pathology linkage; patient-independent claims with image/study-only split; spatial output without coordinate provenance; supervised segmentation without adjudicated masks; physical QA routed to patient trainer; FCM membership presented as probability. Compatibility does not prove an adapter exists or can execute.
