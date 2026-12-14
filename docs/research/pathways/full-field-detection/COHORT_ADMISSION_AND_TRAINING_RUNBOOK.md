# E0.23 — Detection cohort admission and training runbook

## Scope and hard stop

This workflow admits a retrospective research cohort only when source rights, de-identification review, longitudinal patient linkage, source partition coverage, coordinate semantics, image integrity and task-specific annotations are hash-bound. It creates a path-minimized copy of the development DICOM images and a canonical spatial manifest.

It does **not** anonymize DICOM tags or burned-in pixels. The prepared DICOM files retain the original DICOM byte content. Use only a source cohort that has already passed the separate de-identification review represented by the required evidence file. Do not put identifiable data in Git, the plan JSON, source references or logs.

The public VinDr-Mammo 1.0.0 schema is explicitly blocked by the builder because its public annotation tables do not provide a verified longitudinal patient identifier. An exam-level \`study_id\` is not a patient ID. Do not re-identify participants or create a synthetic crosswalk. Mammo-MX density/BI-RADS records do not provide lesion boxes and cannot satisfy this detection task. Other datasets remain candidates until their rights, patient linkage, annotation and coordinate semantics are independently verified.

## 1. Environment and external storage

Run from the repository root. Keep source data, AIME runs, keys, cohort import JSON, evidence JSON, manifests, split JSON, plans, checkpoints and reports outside the repository.

Example PowerShell variables (replace the paths and identifiers):

\`\`\`powershell
Set-Location C:\Users\angel\Oncoprecision

$DatasetId = "approved-dataset-id"
$DatasetVersion = "1.0"
$SourceRoot = "D:\OncoPrecisionPrivate\$DatasetId\development"
$ImageRoot = Join-Path $SourceRoot "images"
$PrivateRoot = "D:\OncoPrecisionPrivate\runs\$DatasetId"
$AimeRun = Join-Path $PrivateRoot "aime-intake"
$RecordJson = Join-Path $PrivateRoot "dataset-record.json"
$RegistryJson = Join-Path $PrivateRoot "dataset-registry.json"
$InventoryJson = Join-Path $PrivateRoot "source-inventory.json"
$ImportJson = Join-Path $PrivateRoot "cohort-import.json"
$KeyFile = Join-Path $PrivateRoot "detection-identity-hmac.key"
$PreparedRoot = Join-Path $PrivateRoot "prepared-data"
$SpatialManifest = Join-Path $PrivateRoot "spatial-manifest.json"
$SplitManifest = Join-Path $PrivateRoot "patient-split.json"

New-Item -ItemType Directory -Force $PrivateRoot | Out-Null
python -m pip install -e ".[detection]"
\`\`\`

Set \`ONCOPRECISION_IDENTITY_KEY\` from the organization's secret manager before AIME intake. Keep that key stable for all exams belonging to the same source patient. The detection HMAC key generated in the next step is a second, independent key; keep it stable for this dataset release and never commit either key.

## 2. Run the existing AIME intake

The DICOM-only directory must contain the eligible development images, not the source's sealed test partition. Keep annotation files outside \`$ImageRoot\` (they may live in \`$SourceRoot\`).

\`\`\`powershell
python -m oncoprecision intake --input-dir $ImageRoot --dataset-record $RecordJson --registry $RegistryJson --output-dir $AimeRun --identity-key-env ONCOPRECISION_IDENTITY_KEY
\`\`\`

Do not proceed unless the resulting DatasetRecord is ACCEPTED, the academic research-use gate is PASS, and every intended DICOM has a VALID 2D mammography intake entry. The builder consumes \`$AimeRun\dataset_manifest.json\` and links each source file by SHA-256 to AIME's keyed \`patient_internal_id\`. It does not accept a manually typed patient token.

## 3. Create the identity key and source inventory

\`\`\`powershell
python scripts/detection_cohort.py --create-key $KeyFile
python scripts/detection_cohort.py --create-inventory --data-root $SourceRoot --dataset-id $DatasetId --dataset-version $DatasetVersion --output $InventoryJson
\`\`\`

The generated inventory is DRAFT. Reconcile it against the source release manifest and confirm that the working data root contains every image in the complete eligible development partition and **no source test images**. Confirm every DICOM file is present once and that there are no unlisted files, symlinks or unexpected duplicates.

Only after that review, set \`status = "VERIFIED"\`, \`full_cohort_archive_coverage = true\` and \`development_partition_complete = true\` in the inventory, then recalculate \`inventory_sha256\` over the object with that hash field removed:

\`\`\`powershell
@'
import json
from pathlib import Path
from oncoprecision.datasets.spatial import canonical_sha256

path = Path(r"D:\OncoPrecisionPrivate\runs\approved-dataset-id\source-inventory.json")
value = json.loads(path.read_text(encoding="utf-8"))
value["status"] = "VERIFIED"
value["full_cohort_archive_coverage"] = True
value["development_partition_complete"] = True
value["inventory_sha256"] = canonical_sha256({
    key: item for key, item in value.items() if key != "inventory_sha256"
})
path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n", encoding="utf-8")
'@ | python
\`\`\`

The independent source-coverage evidence in the next step must reference this exact inventory hash and declare that the sealed source test partition was excluded.

## 4. Create and complete the import template

\`\`\`powershell
python scripts/detection_cohort.py --create-import-template --dataset-id $DatasetId --dataset-version $DatasetVersion --output $ImportJson
\`\`\`

Edit the generated JSON. Set absolute paths for the inventory, AIME \`dataset_manifest.json\`, annotation file, and all evidence JSON files. The import manifest is an external control file; re-hash it after editing:
After independently reconciling the complete development inventory and excluding the source test partition, set `source_integrity_status` to `VERIFIED`, `full_cohort_archive_coverage` to `true`, and `development_partition_complete` to `true`. Do not copy those values from the template without completing the review. The patient-linkage evidence must hash the exact AIME `dataset_manifest.json`; privacy evidence must hash the exact source inventory; coordinate and negative-policy evidence must hash the exact annotation file.


\`\`\`powershell
@'
import json
from pathlib import Path
from oncoprecision.datasets.spatial import canonical_sha256

path = Path(r"D:\OncoPrecisionPrivate\runs\approved-dataset-id\cohort-import.json")
value = json.loads(path.read_text(encoding="utf-8"))
value["import_manifest_sha256"] = canonical_sha256({
    key: item for key, item in value.items() if key != "import_manifest_sha256"
})
path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n", encoding="utf-8")
'@ | python
\`\`\`

### Required reviewed evidence

Each evidence JSON must include \`schema_version: "1.0"\`, \`dataset_id\`, \`dataset_version\`, \`evidence_reference\`, \`reviewed_by_role\` and \`reviewed_on\`. The references must point to actual source/DUA/IRB/ethics/annotation documentation held in the private research record.

**Rights evidence** (\`rights_evidence_path\`): \`status: "APPROVED"\`, \`permitted_use: "RETROSPECTIVE_RESEARCH_ONLY"\`. The DatasetRecord alone is not proof of local authorization.

**Patient-linkage evidence** (\`patient_linkage_evidence_path\`): \`status: "VERIFIED"\`, \`token_kind: "AIME_HMAC_PATIENT_PSEUDONYM"\`, \`linkage_method: "AIME_KEYED_PATIENT_HMAC"\`, \`longitudinal_scope: "ALL_EXAMS_FOR_PATIENT"\`, \`reidentification_performed: false\`. Include `aime_intake_manifest_sha256` equal to the exact AIME `dataset_manifest.json` file hash. This attests a stable source PatientID or an already-authorized source crosswalk; it does not authorize re-identification.

**DICOM de-identification evidence** (\`deidentification_evidence_path\`): \`status: "VERIFIED"\`, \`method: "SOURCE_DEIDENTIFICATION_VALIDATED"\` or \`"AUTHORIZED_DICOM_DEIDENTIFICATION_PIPELINE"\`, \`direct_identifier_review: "PASS"\`, \`private_tag_review: "COMPLETED"\`, \`burned_in_annotation_review: "COMPLETED"\`, and \`pixel_level_review: "PASS"\` or \`"DOCUMENTED_LIMITATIONS_ACCEPTED"\`. Also include `source_inventory_sha256` equal to the final inventory hash and `image_count` equal to the inventory DICOM count. Do not set these values based solely on the AIME report: its current governance report intentionally says pixel-level de-identification is not independently verified.

**Source-coverage evidence** (\`source_coverage_evidence_path\`): \`status: "VERIFIED"\`, \`scope: "COMPLETE_DEVELOPMENT_PARTITION"\`, \`source_test_partition_excluded: true\`, \`all_development_images_enumerated: true\`, \`inventory_sha256\` equal to the verified source inventory hash, and \`image_count\` equal to the number of DICOMs in that inventory.

**Coordinate evidence** (\`coordinate_semantics_evidence_path\`): \`status: "VERIFIED"\`, \`coordinate_system: "SOURCE_PIXEL_XYXY"\`, \`pixel_grid: "ORIGINAL_STORED_PIXEL_GRID"\`, zero-based origin, minimum coordinates INCLUSIVE and maximum coordinates EXCLUSIVE. Convert the source annotation convention before admission if it differs; retain the transformation in the evidence reference. Include `annotation_manifest_sha256` equal to the exact source annotation file hash. Coordinates must be in the original stored DICOM pixel grid, not a resized or tiled image.

**Negative-policy evidence** (\`negative_policy_evidence_path\`): \`status: "APPROVED"\`, a stable \`policy_id\`, a task-specific \`known_negative_definition\`, and \`unknown_policy: "NO_BOX_OR_NO_LABEL_IS_UNKNOWN"\`. A known negative requires explicit source-backed evidence for that exact image. Include `annotation_manifest_sha256` equal to the exact source annotation file hash. No box, no annotation row, BI-RADS 2 without boxes, or an unreviewed image is UNKNOWN.

### Image and box records

The \`images\` list must enumerate every DICOM file in the verified development source inventory exactly once. Every entry must use \`source_partition: "DEVELOPMENT"\`.

- \`POSITIVE\`: at least one source-supported box.
- \`KNOWN_NEGATIVE\`: no boxes and non-empty \`negative_evidence\` containing \`evidence_type\` and a source \`source_reference\`.
- \`UNKNOWN\`: no boxes and \`negative_evidence: null\`; excluded from supervised loss and reference metrics.

Boxes use \`category\`, \`bbox_xyxy: [x_min, y_min, x_max, y_max]\`, \`annotation_type\`, \`annotation_source\` and \`reader_count\`. Use \`READER_ADJUDICATED_BOX\` only when the reader count is actually supported; use \`SOURCE_CURATED_BOX\` with \`reader_count: null\` for a source-curated box. Do not fabricate reader counts. The maximum x/y coordinate is exclusive and the box must be inside the source image dimensions.

## 5. Build the canonical spatial cohort

\`\`\`powershell
python scripts/detection_cohort.py --data-root $SourceRoot --dataset-record $RecordJson --cohort-import $ImportJson --identity-key-file $KeyFile --prepared-data-root $PreparedRoot --output $SpatialManifest
\`\`\`

The builder fails closed on missing evidence, mismatched hashes, DICOM decoding/integrity failures, source test entries, missing image rows, duplicate content, unsupported modalities, invalid coordinates, unverified patient linkage, or missing explicit negatives.

It writes a canonical manifest and an admission receipt. The manifest stores content-addressed relative names (\`images/<sha256>.dcm\`) rather than original source filenames, and it HMACs source image and patient tokens. The prepared DICOM copy retains the original DICOM bytes and is not a de-identification step. Keep it in the access-controlled private data area.

## 6. Freeze the patient-grouped split

\`\`\`powershell
python scripts/detection_split.py --spatial-manifest $SpatialManifest --output $SplitManifest --seed 20261214 --train-fraction 0.70 --validation-fraction 0.15 --test-fraction 0.15 --minimum-patients 20
\`\`\`

The split is performed by verified patient HMAC, before crops/tiles/augmentation. All classes and both positive and explicit-negative images must be represented in train, validation and test. UNKNOWN images are excluded from supervised loss and reference metrics. The default minimum is 20 patients; a failed split is a real cohort limitation, not a reason to weaken the gates without preregistering a new protocol.

## 7. Freeze one protocol per architecture

Edit the three DRAFTs in \`docs/research/pathways/full-field-detection/protocol-candidates/\`. Set the exact admitted \`dataset_id\`, source population and study assumptions. Keep transforms, optimization budget, epochs, seed, stopping rule and evaluation grid identical. Only \`model.family\` differs.

Commit the reviewed DRAFT protocol changes. Then freeze each one (using the full source commit SHA and an authorized approver role). Example:

\`\`\`powershell
$SourceCommit = git rev-parse HEAD
python -m oncoprecision research freeze-protocol --protocol docs/research/pathways/full-field-detection/protocol-candidates/faster_rcnn_mobilenet_v3_large_fpn.json --repo-root . --source-commit $SourceCommit --rationale "Predeclared family baseline for the admitted cohort; shared split, training budget and evaluation grid." --approver-role "AUTHORIZED_RESEARCH_LEAD"
\`\`\`

Repeat for the other two DRAFTs. The immutable snapshots are created under \`docs/research/protocol-freezes/<protocol-id>/<version>/protocol.json\`. Commit those snapshots before running the trainer; the execution code requires a clean, provenance-verifiable Git tree. The benchmark plan must point to those frozen snapshot paths, not to the DRAFT files.

## 8. Configure and preflight the benchmark

\`\`\`powershell
$Plan = Join-Path $PrivateRoot "benchmark-plan.json"
python scripts/detection_benchmark.py --init-plan $Plan
\`\`\`

Edit the plan. All data, manifest, split, DatasetRecord, candidate output and selection paths must be absolute. Set all three candidates to identical \`trainer_kwargs\` (\`data_root = $PreparedRoot\`, the same spatial manifest, split, DatasetRecord and local repository root). Set each \`protocol_path\` to that family's immutable frozen snapshot. Give each candidate a distinct, empty output directory outside both the repository and data root. Set \`selection_output\` to a new external JSON path.

Then run:

\`\`\`powershell
python scripts/detection_benchmark.py --plan $Plan --preflight-only
\`\`\`

This checks DatasetRecord admission, every protocol freeze receipt, research-catalog traceability, split disjointness, all train/validation DICOM file hashes and decoded pixel hashes. It does not open test images or load a GPU model.

## 9. Train, select on validation, then release test once

\`\`\`powershell
python scripts/detection_benchmark.py --plan $Plan
\`\`\`

Each family produces a validation-only checkpoint and manifest. The selection artifact records the validation score and checkpoint hashes; \`sealed_test_accessed\` remains false.

After reviewing FROC curves and subgroup behavior, finalize only the selected architecture:

\`\`\`powershell
python scripts/detection_finalize.py --plan $Plan --selection (Get-Content -Raw $Plan | ConvertFrom-Json | Select-Object -ExpandProperty selection_output) --output-dir (Join-Path $PrivateRoot "final-selected")
\`\`\`

Finalization revalidates the same dataset, split, protocols and train/validation pixels; checks that the selection and every input hash are unchanged; retrains the winner; and checks the new checkpoint hash against the selected candidate **before** the trainer claims the sealed-test receipt. A mismatch aborts before test access. The sealed test may be released only once for that dataset's final selected detector. Do not delete receipts to repeat test evaluation.

## Current source compatibility

- **VinDr-Mammo 1.0.0:** audit-only for this patient-grouped training pathway. The public schema has exam-level \`study_id\` but does not establish a stable longitudinal patient identity. The builder hard-blocks it.
- **Mammo-MX:** useful for density/BI-RADS-related pathways; it does not supply the lesion boxes required by this detector.
- **CBIS-DDSM / INbreast / another source:** candidate only. Verify source-specific rights, patient linkage, image de-identification, box/ROI semantics and explicit negatives before building the import file. This generic importer does not assert that these sources have passed admission.

## Research-only limits

This pipeline trains full-field bounding-box detectors. It does not implement lesion point-localization or mask segmentation, a separate lesion-characterization model, pathology-linked malignancy, external-domain generalization, or clinical validation. Reader-localized boxes are not histopathology. No clinical use is authorized by a successful software preflight or research baseline.
