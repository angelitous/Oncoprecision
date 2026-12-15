# Result Contract — OncoPrecision

**ID:** ONCOPRECISION-RESULT · **Version:** 1.0 · **Owners:** Blocks 02–05  
**Schema:** `schemas/contracts/v1/result.schema.json` · **Status:** reference specification

## Purpose and lineage

Define typed, provenance-bound output for the experiment registry, benchmark aggregation, research viewer and dossier. Bind result ID, experiment/run/task IDs and versions, exact dataset/image/annotation/reference identities, input asset/representation hashes, method/model/config/weight hashes where applicable, code/runtime provenance, timestamp/status and artifact inventory.

Do not duplicate PHI or pixels into results. Masks, arrays, overlays, weights and reports stay as artifacts with opaque IDs, safe relative paths under the controlled run root, media type, byte size and SHA-256. Spatial outputs identify exact representation, coordinate frame and transform chain.

## Output envelope

Each output includes ID, entity type/reference, result kind, status, typed payload, optional reference-standard ID, uncertainty, abstention reason and limitations.

Result kinds: `DETECTION`, `SEGMENTATION`, `CLASSIFICATION`, `MEASUREMENT`, `CLUSTERING`, `FEATURES`, `QC`, `PHYSICS_QA`.

Statuses: `PRODUCED`, `ABSTAINED`, `NOT_AVAILABLE`, `NOT_EVALUATED`, `FAILED`. PRODUCED means structural checks passed; not scientific validation.

## Typed payload semantics

**Detection:** stable finding/class IDs, geometry and score semantics. Boxes are zero-based half-open XYXY and refer to exact representation/frame. Scores are RAW_LOGIT, UNCALIBRATED_SCORE or CALIBRATED_PROBABILITY. Only the last is a calibrated probability and it must link to calibration evidence; ranking scores are not diagnostic probabilities.

**Segmentation:** immutable mask artifact, representation, coordinate frame, ontology/class and encoding. Whole-breast ROI, MLO pectoral, tissue-component masks and lesion contours are different targets.

**Classification:** label space, predicted label or abstention, per-class scores and semantics, calibration identity and reference. Ordinal labels retain ordinal scale. Density categories are not tissue fractions. Malignancy requires the exact audited pathology-linkage gate.

**Measurement:** metric ID, value/unit, method/version, measurement plane and uncertainty or explicit non-estimation. Pixel values and physical units differ. Physical length/area requires valid scale and plane. Never infer 3D volume from a 2D projection.

**Clustering/features:** FCM records algorithm/config, cluster count, membership artifact/mapping and ambiguity. Membership is not probability, diagnosis or validated tissue label. Without adjudicated tissue reference it remains exploratory. Feature artifacts bind the feature registry and training-only fitted transforms.

**QC/physics QA:** QC checks include observed values/units, rule version, status and reason codes. Patient-image QC is separate from equipment QA. Physical QA requires acquisition-block/phantom references, traceable equipment, method, uncertainty budget and qualified review where specified. Software alone cannot claim IEC conformity or equipment acceptance.

## Uncertainty and abstention

Name uncertainty type and method. Distinguish predictive/aleatoric, epistemic, calibration error, reference/annotation ambiguity, fuzzy-membership ambiguity and metrological uncertainty. They are not interchangeable or automatically additive. Avoid generic `confidence` fields without declared semantics.

Abstention includes controlled reason code and triggering gate/limit (unsupported representation, missing reference, unknown patient linkage, OOD input, uncalibrated score request, invalid physical scale, blocked pathology linkage).

## Metrics and artifact integrity

Metrics bind endpoint definition/version, reference-standard ID, analysis unit, matching/tolerance rules, sample size, method, interval/uncertainty and limitations. Examples: FROC, Dice/IoU/HD95, QWK/macro-F1, ICC/CV/Bland–Altman, bias/repeatability/uncertainty budget. Report source-specific results before any preregistered harmonized aggregation; never combine task metrics into one undifferentiated score.

Artifact IDs are unique. Reject absolute paths, traversal, symlinks, missing files, size/hash mismatch and self-reference. Detailed execution contract governs registration/re-verification. Never publish pixels, PHI, local paths, secrets or restricted source data.

## Example

~~~json
{
  "schema_version": "1.0", "contract_type": "RESULT",
  "result_id": "detection-run-0001-result", "experiment_id": "detection-mass-v1",
  "run_id": "detection-mass-run-0001", "task_id": "detection-lesion-localization", "task_version": "1.0.0",
  "result_status": "COMPLETE_WITH_LIMITATIONS",
  "dataset_bindings": [{"dataset_id": "vindr-mammo", "dataset_version": "1.0.0", "dataset_manifest_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}],
  "outputs": [{
    "output_id": "finding-candidate-001", "entity_type": "IMAGE", "entity_ref": "opaque-image-reference",
    "result_kind": "DETECTION", "status": "PRODUCED", "reference_standard_id": "reader-adjudicated-spatial-v1",
    "payload": {"findings": [{"finding_id": "candidate-001", "class_id": "MASS", "geometry": {"shape": "BOX_XYXY", "coordinates": [102, 220, 344, 489], "coordinate_frame_id": "image-frame-001", "representation_id": "image-representation-001"}, "score": {"value": 0.73, "semantics": "UNCALIBRATED_SCORE", "calibration_ref": null}}]},
    "reason_codes": [], "limitations": ["Research candidate only; score is not a calibrated probability."]
  }],
  "metrics": [], "artifacts": [], "limitations": ["Illustrative only; not a detector result."],
  "created_at": "2026-12-14T00:00:00Z"
}
~~~

Illustrative only; not a model result or evidence that this dataset is currently executable.

## Acceptance tests

Reject unlinked result/run/task; untracked inputs/outputs; spatial output without frame/representation/transform provenance; invalid geometry; uncalibrated probability; FCM membership-as-probability; density-as-tissue segmentation; malignancy without pathology linkage; physical units without valid scale/plane; physical QA pass without traceable evidence/review; PHI/secrets/absolute paths; and changed artifact hash/size. Schema pass is structural only.
