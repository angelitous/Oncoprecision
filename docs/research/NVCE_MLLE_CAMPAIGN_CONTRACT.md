# NVCE and MLLE campaign contracts

This document describes the first executable integration of two analysis pathways into the local campaign supervisor. They are not neural-network trainers.

- **NVCE** extracts a frozen, versioned image-feature panel and performs controlled perturbation sensitivity on hash-bound 2D AIME modality arrays, using a supplied mask or an explicitly reviewable ROI candidate.
- **MLLE** computes deterministic 2D measurements from a binary mask or explicit bounding box. Pixel units are always available; millimetres require a separately approved geometry evidence digest.

Both runners consume an immutable input manifest, a patient-grouped TRAIN/VALIDATION/TEST split and a FROZEN task-specific protocol. They iterate over TRAIN and VALIDATION only. TEST records are counted for traceability but their array paths are not opened.

## Input manifest

Schema: `docs/schemas/research-analytics-input-manifest.v1.schema.json`

The manifest has exactly these top-level fields:

```json
{
  "schema_version": "1.0",
  "manifest_id": "mammo-mx-nvce-features-v1",
  "dataset_id": "mammo-mx-17740027",
  "dataset_version": "1.0.0",
  "admission_status": "ACCEPTED",
  "analysis_kind": "NVCE_FEATURE_EXTRACTION",
  "source_manifest_sha256": "<64 lowercase hex characters>",
  "split_manifest_sha256": "<SHA-256 of the frozen split file bytes>",
  "entries": [],
  "manifest_sha256": "<canonical manifest digest>"
}
```


For NVCE, each entry must contain:

```json
{
  "asset_id": "<64 lowercase hex characters>",
  "patient_internal_id": "p_<32 lowercase hex characters>",
  "source_split": "TRAIN",
  "signal_path": "pixel_representations/<content-addressed-modality-array>.npy",
  "signal_sha256": "<SHA-256 of the NPY file bytes>",
  "photometric_interpretation": "MONOCHROME2",
  "roi_mask_path": "derived_roi/<asset-key>.npy",
  "roi_mask_sha256": "<SHA-256 of the binary mask NPY file bytes>",
  "roi_mask_review_status": "UNREVIEWED",
  "cluster_map_path": "derived_fcm/<asset-key>.npy",
  "cluster_map_sha256": "<SHA-256 of the integer cluster-map NPY file bytes>"
}
```

The ROI mask fields are optional, but both must be present together. A supplied hash-bound mask defaults to UNREVIEWED and remains flagged for review; its hash proves byte integrity, not anatomical correctness. It may be marked ADJUDICATED only when the same entry also carries roi_mask_adjudication_evidence_sha256 and a non-empty roi_mask_review_reference. The manifest schema rejects an adjudicated mask without both evidence fields. When the mask is omitted, NVCE normalizes the modality-domain array using the robust 0.5/99.5 percentile range, applies MONOCHROME1 inversion when declared, excludes declared pixel-padding values, and generates an Otsu/largest-component ROI candidate using the configured foreground polarity. Such a candidate is always marked for review and is not an adjudicated anatomical mask. The frozen protocol and supervisor task parameters must state the polarity. The operator evidence gate confirms that this exploratory ROI policy is acceptable; it does not certify anatomical correctness.

The cluster-map fields are optional, but both must be present together. The runner rejects a campaign that mixes images with and without cluster maps or has inconsistent cluster cardinality. Without a cluster map, the feature catalog omits FCM occupancy variables.

For MLLE, each entry must contain exactly one geometry source:
- `mask_path` plus `mask_sha256` for a binary 2D mask; or
- `box_xyxy` (half-open pixel coordinates) and optionally `image_shape`.

`pixel_spacing_mm` alone does not authorize physical units. To emit mm/mm², the operator evidence file must have `pixel_spacing_geometry_validated: true` and `pixel_spacing_geometry_evidence_sha256`; every affected manifest entry must also have `pixel_spacing_validated: true`, `geometry_ref` and the exact same `geometry_evidence_sha256`. Any mismatch blocks physical conversion. Otherwise results remain in pixels.

## Hash rules

- `source_manifest_sha256` binds the source dataset manifest.
- `split_manifest_sha256` is the raw SHA-256 of the exact frozen patient split file.
- Each array declares its hash mode. FILE_BYTES_SHA256 hashes exact NPY file bytes. AIME's content-addressed modality representation uses NUMPY_ARRAY_CONTENT_SHA256, matching AIME's dtype.str + shape tuple + contiguous array bytes digest; the runner verifies that digest after decoding with allow_pickle=False.
- `manifest_sha256` is SHA-256 over the complete manifest object after removing the `manifest_sha256` member, serialized as UTF-8 JSON with sorted keys, separators `(",", ":")`, `ensure_ascii=False`, and `allow_nan=False`.

Patient IDs must match the exact patient pseudonym set in `splits.train`, `splits.validation` and `splits.test`. The manifest `source_split` values must match those assignments. Every source file is checked for path traversal, symlinks, containment under the declared data root and hash mismatch.

## Preparing an NVCE manifest from existing AIME artifacts

The converter is installed as oncoprecision-nvce-prepare. It joins an accepted Mammo-MX source manifest, the frozen patient split, a serialized AIME research output and AIME's pixel-artifact manifest. It verifies source-SHA/patient-pseudonym/representation bindings, writes only a small JSON input manifest and reports that no arrays were copied and TEST pixels were not accessed:

```powershell
oncoprecision-nvce-prepare `
  --dataset-manifest "D:\OncoPrecision\governance\mammo-mx-dataset-manifest.json" `
  --split-manifest "D:\OncoPrecision\governance\mammo-mx-frozen-patient-split.json" `
  --aime-output "D:\OncoPrecision\workspace\aime-output.json" `
  --pixel-artifact-manifest "D:\OncoPrecision\workspace\pixel-artifact-manifest.json" `
  --data-root "D:\OncoPrecision\workspace" `
  --output "D:\OncoPrecision\workspace\nvce-input-manifest.json" `
  --repository-root .
```

The converter does not create those upstream AIME files. They must come from a completed canonical AIME processing run using the same patient_identity_overrides_by_sha256 mapping as the Mammo-MX source audit; otherwise source-patient linkage will fail closed. The AIME output must serialize DatasetResearchOutput.to_dict(pixel_artifact_paths), and the pixel artifact manifest must be the corresponding return value from persist_pixel_representations.

**Storage boundary:** the bulk local analyze_dataset_directory + persist_pixel_representations path materializes derived NPY arrays and is suitable only for a bounded local cohort/workspace. It is not the 74.6 GB remote streaming implementation. The current remote HTTP-Range vertical slice supports remote AIME-to-BCQE feature loading; cohort-wide remote NVCE extraction with one-image cache leases is still a separate integration gap. Do not use the bulk AIME array path as a workaround that permanently mirrors the full dataset.

After the NVCE manifest exists, add the NVCE task fragment to the external supervisor configuration and run its read-only preflight before the campaign. A successful preflight validates the JSON contracts and split without opening image arrays; the campaign itself reads TRAIN/VALIDATION arrays only.
## Preparing MLLE manifests from adjudicated annotations

The installed `oncoprecision-mlle-manifest` command has two intentionally separate modes. It reads annotation manifests and patient splits only; it does not open DICOM or mask NPY files and does not access TEST geometry.

For reader-adjudicated binary lesion contours from the canonical mask dataset:

```powershell
oncoprecision-mlle-manifest `
  --source-kind lesion-mask `
  --source-manifest "D:\OncoPrecision\annotations\lesion-mask-manifest.json" `
  --source-split "D:\OncoPrecision\governance\reader-mask-patient-split.json" `
  --output-manifest "D:\OncoPrecision\workspace\mlle\mlle-mask-input.json" `
  --output-split "D:\OncoPrecision\workspace\mlle\mlle-mask-split.json" `
  --repository-root .
```

This mode requires the source manifest target task to be `lesion-segmentation`, a single `lesion_contours` target, a frozen/approved mask protocol and a binary 0/1 class map. It does not accept density masks or multiclass tissue masks as lesion contours.

For adjudicated lesion bounding boxes from the canonical spatial annotation manifest:

```powershell
oncoprecision-mlle-manifest `
  --source-kind spatial-box `
  --source-manifest "D:\OncoPrecision\annotations\lesion-spatial-manifest.json" `
  --source-split "D:\OncoPrecision\governance\spatial-patient-split.json" `
  --output-manifest "D:\OncoPrecision\workspace\mlle\mlle-box-input.json" `
  --output-split "D:\OncoPrecision\workspace\mlle\mlle-box-split.json" `
  --repository-root .
```

Mask and box outputs are distinct geometry types. The resulting manifests contain privacy-preserving patient tokens and preserve TRAIN/VALIDATION/TEST assignments. The campaign processes TRAIN/VALIDATION only. The source annotation manifest and split must originate from the same dataset version and the canonical validators must accept their linkage.

Both modes initially emit pixel-unit geometry only. Physical units remain disabled until the exact per-image spacing and the operator's independent geometry-evidence digest are added and match. The `mlle-2d-measurement` supervisor task must point to the generated manifest and tokenized split paths; the original source split must not be substituted.

**Dataset semantics:** the combined example config is only valid when the NVCE and MLLE manifests refer to the same accepted dataset ID/version and DatasetRecord. If the MLLE masks or boxes come from another source (for example CBIS-DDSM or VinDr-Mammo), create a separate dataset entry with its own accepted DatasetRecord, source manifest, frozen patient split and evidence file. Do not attach lesion contours to Mammo-MX density labels or treat density/BI-RADS as lesion localization or pathology.

## Supervisor task fragments

Add task objects to the existing dataset's `tasks` array in the local supervisor configuration. The paths below are examples of layout only; use actual external, already-created manifests and protocols. Do not point these paths into the Git repository.

### NVCE

```json
{
  "task_id": "nvce-feature-stability",
  "manifest_path": "D:\\OncoPrecision\\workspace\\nvce\\nvce-input-manifest.json",
  "split_manifest_path": "D:\\OncoPrecision\\governance\\mammo-mx-frozen-patient-split.json",
  "protocol_path": "D:\\OncoPrecision\\governance\\nvce-protocol.frozen.json",
  "output_root": "D:\\OncoPrecision\\runs\\campaigns",
  "auto_audit_mammo_mx": false,
  "training_parameters": {
    "grid_rows": 6,
    "grid_columns": 6,
    "histogram_bins": 64,
    "roi_foreground_polarity": "bright",
    "noise_levels": [0.001, 0.003, 0.005],
    "stability_seed": 42
  },
  "compatibility_registry_path": null,
  "adapter_registry_path": null
}
```

### MLLE

```json
{
  "task_id": "mlle-2d-measurement",
  "manifest_path": "D:\\OncoPrecision\\workspace\\mlle\\mlle-input-manifest.json",
  "split_manifest_path": "D:\\OncoPrecision\\governance\\mammo-mx-frozen-patient-split.json",
  "protocol_path": "D:\\OncoPrecision\\governance\\mlle-protocol.frozen.json",
  "output_root": "D:\\OncoPrecision\\runs\\campaigns",
  "auto_audit_mammo_mx": false,
  "training_parameters": {
    "min_area_px": 3
  },
  "compatibility_registry_path": null,
  "adapter_registry_path": null
}
```

The repository includes `examples/local-analytics-governance-evidence.template.json` as a deliberately unapproved starting point. Copy it outside Git and leave every gate `false` until the relevant responsible reviewer has examined the primary evidence. The template is not an approval record and cannot authorize training by itself.

The governance evidence file must contain the exact task gates from `docs/research/registry/task_dataset_compatibility.json`. For NVCE these include rights, authorization, privacy/de-identification, source integrity, patient linkage, ROI mask semantics, frozen feature panel and patient-grouped partition. MLLE additionally requires reviewed measurement-mask source and coordinate grid semantics. These are operator attestations; software does not authenticate external institutional documents.

The same dataset configuration can contain multiple task entries. The supervisor processes each task independently. A blocked or failed task does not fabricate results and does not grant permission to bypass its gates.

## Execution

From the repository root, after installing the package and editing an external JSON configuration:

```powershell
oncoprecision-supervisor preflight --config "D:\\OncoPrecision\\config\\local-training-supervisor.json"
oncoprecision-supervisor run --config "D:\\OncoPrecision\\config\\local-training-supervisor.json" --once
oncoprecision-supervisor status --config "D:\\OncoPrecision\\config\\local-training-supervisor.json"
oncoprecision-supervisor verify-ledger --config "D:\\OncoPrecision\\config\\local-training-supervisor.json"
```

The supervisor creates a fingerprinted campaign attempt, uses its lease/ledger and writes a task report under the external output root. Re-running a completed identical fingerprint does not silently re-train it; changing the frozen input/config/protocol/source changes the fingerprint and creates a distinct campaign attempt.

## Interpretation and boundaries

### NVCE
- Extracted values are image descriptors and optional intensity-ranked FCM occupancy variables.
- Otsu/largest-component ROI masks remain heuristic candidates unless independently adjudicated.
- Single-image perturbation sensitivity is not population repeatability, test-retest ICC, inter-reader agreement or scanner-domain validation.
- The implementation does not assert adipose/fibroglandular identity, pathology, malignancy or clinical utility.

### MLLE
- Mask component measurements and bounding-box measurements are kept distinct.
- Pixel area, lengths and equivalent diameter are 2D projection measurements.
- Physical units require exact geometry evidence binding and do not imply that the scale is physically calibrated unless the source evidence supports it.
- No 3D lesion volume, pathology label or diagnostic conclusion is produced.

These campaigns do not replace reader-adjudicated masks, source-specific spatial annotation adapters, phantom measurement blocks, formal uncertainty budgets or external validation. The malignancy pathway remains blocked until verified image-lesion-specimen-pathology correspondence exists.
