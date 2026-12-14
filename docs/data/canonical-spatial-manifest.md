# Canonical spatial dataset manifest

**Purpose:** one source-independent handoff contract for lesion/localization detector research.  
**Current status:** implemented and synthetic-tested; no current real dataset has yet passed every gate needed to train.

## What this manifest represents

A manifest is a hash-bound description of a cohort of mammography images and reader-spatial references. It is not a dataset grant, patient-linkage proof by itself, or proof that an annotation is medically correct. The source adapter must verify the source files and evidence before emitting the manifest.

The machine-readable structure is in docs/schemas/canonical-spatial-manifest.schema.json. The authoritative semantic validator is oncoprecision.datasets.spatial.validate_spatial_manifest_dict, which adds checks JSON Schema cannot express easily: unique image content, contiguous class IDs, pixel-coordinate bounds, evidence hashes, and hash consistency.

## Required top-level evidence

Every manifest must bind all of these SHA-256 digests:

| Field | What the digest binds |
|---|---|
| aime_record_sha256 | The exact accepted AIME DatasetRecord used for this cohort. |
| rights_evidence_sha256 | Dataset license, DUA and/or other source-specific rights evidence. |
| source_manifest_sha256 | The pinned source acquisition/file catalogue. |
| annotation_manifest_sha256 | The source annotation file(s) and their audited version. |
| patient_linkage_evidence_sha256 | Evidence that the grouping key represents a stable patient, not merely a study/exam. |
| coordinate_semantics_evidence_sha256 | Source specification and verification of coordinate origin, axis direction and edge convention. |
| negative_policy_evidence_sha256 | The predeclared source-specific rule for assigning known negatives. |

The root also requires aime_admission_status=ACCEPTED, rights_status=ACCEPTED, source_integrity_status=VERIFIED, full source archive coverage, verified patient identity, source-pixel XYXY coordinates, and verified coordinate/negative policies. A SHA-256-shaped string is only an integrity reference; the referenced source evidence must actually exist and be reviewed.

## Image record

Each image record has:
- image_uid: stable, non-identifying unique UID (SHA-256 format).
- patient_group_hmac_sha256: verified patient-group HMAC. Do not substitute StudyInstanceUID, study ID, exam ID or image UID.
- relative_path: safe path relative to the local --data-root, never an absolute path.
- image_sha256 and pixel_sha256: source-file and decoded-pixel integrity.
- Source width and height.
- One annotation state and its corresponding boxes/evidence.

Image paths, source data, manifests, DUA files and run outputs must remain outside the Git checkout. The loader rejects path traversal and symlinks; the trainer rehashes each selected image and checks the DICOM pixel hash.

## Three annotation states — do not collapse them

| State | Boxes | Negative evidence | Model treatment |
|---|---|---|---|
| POSITIVE | One or more validated reader-adjudicated boxes | Must be null | Positive supervised target. |
| KNOWN_NEGATIVE | Empty | Required: evidence type, evidence SHA-256 and policy ID | Empty target only when source protocol explicitly establishes a negative for the endpoint. |
| UNKNOWN | Empty | Must be null | Excluded from supervised loss and reference-based metrics. Never converted to background. |

An unannotated image is not automatically negative. In particular, VinDr-Mammo did not mark BI-RADS 2 findings with boxes; a BI-RADS 2 image without a box must remain UNKNOWN. Its study/exam identifiers also do not establish longitudinal patient identity, so the current VinDr adapter cannot emit a trainable patient-level manifest.

Each box includes a class ID, four source-coordinate values [x_min, y_min, x_max, y_max], annotation type/source and reader count. Coordinates must be finite, positive-area and within the original image dimensions. The source coordinate convention must be independently verified; do not silently reinterpret inclusive/exclusive endpoints.

## Hash procedure

Canonical JSON hashing uses UTF-8 with sorted keys, compact separators, no non-finite numbers and no ASCII escaping. Compute the manifest hash over the entire root payload without the manifest_sha256 field, then add the resulting lowercase 64-character digest:

~~~python
import hashlib
import json

payload = {
    key: value
    for key, value in manifest.items()
    if key != "manifest_sha256"
}
canonical = json.dumps(
    payload,
    sort_keys=True,
    separators=(",", ":"),
    ensure_ascii=False,
    allow_nan=False,
).encode("utf-8")
manifest["manifest_sha256"] = hashlib.sha256(canonical).hexdigest()
~~~

This manifest hash binds the declared evidence references and image/annotation metadata. The external evidence files themselves must be retained in the governed research workspace and independently reviewable.

## Validate and create patient splits

Run from the repository root:

~~~powershell
py -3 scripts/spatial_detection.py validate --manifest "D:/OncoPrecisionData/Spatial/spatial-manifest.json"
~~~

Create deterministic patient-grouped partitions only after the manifest passes:

~~~powershell
py -3 scripts/spatial_detection.py make-splits --manifest "D:/OncoPrecisionData/Spatial/spatial-manifest.json" --output "D:/OncoPrecisionData/Spatial/analysis-control/detection-split.json" --seed 20261214
~~~

Then verify the split against that exact manifest:

~~~powershell
py -3 scripts/spatial_detection.py validate-split --manifest "D:/OncoPrecisionData/Spatial/spatial-manifest.json" --split-manifest "D:/OncoPrecisionData/Spatial/analysis-control/detection-split.json"
~~~

The splitter groups by verified patient HMAC before tiling, crop generation or augmentation. It does not stratify on labels. It requires positive boxes of every declared class and explicit known-negative images in train, validation and test. If a class or negative reference is absent in a partition, it blocks instead of silently dropping examples. UNKNOWN counts remain explicit and are excluded.

## Detector execution gate

The generic Faster R-CNN trainer consumes this canonical manifest, its hash-bound patient split, an ACCEPTED AIME DatasetRecord and a dataset-specific FROZEN Research OS protocol with a canonical freeze receipt. Model selection and score-threshold selection use validation only. Test image paths are not resolved until after the checkpoint is frozen and the one-time sealed-test receipt is atomically claimed.

The current VinDr-Mammo task is still PARTIAL_NOT_EXECUTABLE because the public schema cannot establish patient-level linkage. Do not change the adapter registry to executable or use study IDs as patient IDs to get around this block. A different source may become eligible only after a source-specific adapter proves every evidence and reference gate.


## E0.23 cohort admission

The detection cohort builder consumes the existing AIME intake manifest. Each DICOM is linked by exact source file SHA-256 to a `VALID` mammography entry and its keyed `patient_internal_id`; a separate protected HMAC key derives the research patient group. The canonical spatial manifest binds the exact AIME DatasetRecord, AIME intake manifest, cohort import file, source inventory, annotation file and reviewed rights, patient, de-identification, coverage, coordinate and negative-policy evidence.

The source inventory must cover the complete eligible development partition, with the source test partition excluded. Every DICOM in that inventory must be represented exactly once. A missing annotation row does not create a negative: unreviewed images remain UNKNOWN. Source-curated boxes are accepted without fabricating reader counts.

Prepared files use content-addressed paths such as `images/<sha256>.dcm`, rather than source filenames. The copies preserve source DICOM bytes exactly; this builder does not remove DICOM tags or burned-in content and is not a de-identification utility. Independent source privacy review is mandatory.

Use `docs/research/pathways/full-field-detection/COHORT_ADMISSION_AND_TRAINING_RUNBOOK.md` for the end-to-end commands. Public VinDr-Mammo 1.0.0 remains blocked for patient-grouped training because its public schema does not establish a longitudinal patient identifier. Mammo-MX density/BI-RADS labels do not provide lesion boxes.
