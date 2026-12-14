# Canonical adjudicated mask manifest

**Schema:** docs/schemas/canonical-mask-manifest.schema.json  
**Semantic validator:** oncoprecision.datasets.masks.validate_mask_manifest_dict  
**CLI:** scripts/mask_dataset.py  
**Intended use:** retrospective computational research only  
**Current admission state:** contract implemented and synthetic-tested; no real expert-mask cohort is admitted.

## 1. Purpose and task separation

This manifest is the source-independent handoff for adjudicated pixel masks. It does not convert breast-density labels, BI-RADS, reader localization boxes, heuristic ROIs, fuzzy C-means memberships or model predictions into pixel-level truth.

The manifest contains one target_task_id and one target_family. Three task IDs are supported:

| Task ID | Target family | Permitted target |
|---|---|---|
| roi-anatomy-segmentation | ANATOMICAL_MASKS | Separate whole_breast and pectoral_muscle targets. |
| bcqe-supervised-tissue-segmentation | TISSUE_COMPONENTS | One tissue_components target. |
| lesion-segmentation | LESION_CONTOURS | One lesion_contours target. |

The task family is validated against the task ID. Targets from different task families may not be combined or silently relabelled. A source can use separate manifests for separate tasks, each bound to its own protocol and evidence.

## 2. Top-level admission and provenance

The root object has a closed field set; unexpected or missing keys invalidate the manifest. It binds:
- Dataset ID/version and source domain.
- Retrospective research-only intended use.
- AIME admission and source rights, both accepted, with the exact AIME DatasetRecord and rights-evidence SHA-256 digests.
- Verified source integrity and complete cohort-archive coverage.
- Verified patient identity plus a hash of patient-linkage evidence.
- Each target's exact mask protocol ID, FROZEN or APPROVED status and semantic protocol SHA-256; different targets can bind different frozen protocols.
- Reader-adjudication status and hash-linked adjudication evidence.
- Source-pixel-grid coordinate semantics and its evidence hash.
- Source and annotation manifest hashes.
- Target definitions, all source images and the final canonical manifest hash.

All digests use lowercase 64-character SHA-256. A digest-shaped string is only an integrity reference; it does not prove that the referenced document is genuine or institutionally approved. External source, rights, ethics, privacy, patient-linkage and reader-adjudication evidence remain independently reviewable.

Every target protocol must be FROZEN or APPROVED; reader adjudication must be ADJUDICATED. Each target's protocol digest binds the exact task-specific version. This permits one ROI manifest to bind separate whole-breast and pectoral protocols. A DRAFT protocol cannot produce an executable target annotation.

## 3. Target definition

Each targets item declares:
- target_id and its own mask_protocol_id, mask_protocol_status and mask_protocol_sha256.
- A class-name-to-integer class_map.
- applicable_views and not_applicable_views using only CC and MLO.
- minimum_reader_count, which must be at least 2.
- adjudication_required=true.
- mutually_exclusive_classes=true.

Foreground class IDs are contiguous from 1. Pixel value 0 is reserved for explicitly defined background. A multiclass target has mutually exclusive labels; it is not a multilabel stack.

### Target-specific contracts

**ROI anatomy**
- whole_breast: BREAST=1, applicable to CC and MLO.
- pectoral_muscle: PECTORAL=1, applicable to MLO only; CC is explicitly NOT_APPLICABLE.
- These are separate targets and separate protocol-controlled outputs. A pectoral mask must not be inferred from a breast mask or represented by a fabricated zero-mask on CC views.

**BCQE supervised tissue composition**
- Exactly one tissue_components target.
- ADIPOSE=1, FIBROGLANDULAR=2, OTHER=3, UNCERTAIN=4.
- CC and MLO are both applicable.
- UNCERTAIN is a reader-adjudicated class, not a synonym for missing annotation.
- Mammo-MX D1-D4 density labels are not pixel masks. Unsupervised FCM membership maps are exploratory model outputs, not expert references.

**Lesion contours**
- Exactly one lesion_contours target, applicable to CC/MLO.
- The class map must match the frozen lesion-mask protocol and its adjudicated contour taxonomy.
- A reader-localization rectangle is not a contour. VinDr-Mammo reader boxes do not satisfy this mask reference contract by themselves.

## 4. Image records and target annotations

Every source image record contains:
- Stable non-identifying image_uid.
- patient_group_hmac_sha256, a verified patient grouping token. Study/exam identifiers are not accepted as substitutes.
- Safe relative_path, source file SHA-256, decoded-pixel SHA-256 and original width/height.
- View position and laterality.
- Exactly one target_annotations entry for each declared target.

Paths are relative to the external data root. Absolute paths, drive-prefixed paths, traversal segments, backslashes, symlink paths and paths that resolve outside the root are rejected. Source images, mask arrays, manifests, AIME records and outputs remain outside the Git checkout.

Each target annotation has one of four states:

| State | Mask artifact | Negative evidence | Meaning and training treatment |
|---|---|---|---|
| ANNOTATED | Required | Must be null | A validated adjudicated pixel mask. Only this state supplies supervised pixels. |
| KNOWN_NEGATIVE | Must be null | Required | Target absence under a source-specific, predeclared negative policy. It is not a fabricated empty mask file. |
| UNKNOWN | Must be null | Must be null | Coverage or target status is unresolved. Excluded from loss and reference metrics; never converted to background. |
| NOT_APPLICABLE | Must be null | Must be null | Target does not apply to this view, as declared by the target specification. |

Whole-breast anatomy and tissue_components require pixel-level annotated masks for every in-scope image and do not accept KNOWN_NEGATIVE. KNOWN_NEGATIVE is reserved for targets where absence is a meaningful endpoint under the frozen protocol, such as lesion contours or an explicitly absent pectoral target, and still requires source-backed negative-policy evidence.

For example, the pectoral target on a CC view must be NOT_APPLICABLE. An in-scope MLO image with no adjudicated pectoral mask is not automatically negative; it remains UNKNOWN unless explicit source evidence establishes a known-negative annotation.

## 5. Mask artifact format and validation

The canonical encoding is NPY_UINT8_CLASS_INDEX: one 2D NumPy array, dtype uint8, with the exact original DICOM pixel-grid shape. Object arrays and pickle loading are prohibited.

Each mask_artifact records:
- Safe relative path and exact file SHA-256.
- Encoding NPY_UINT8_CLASS_INDEX.
- Sorted unique foreground class values actually present.
- Positive pixel counts per present class.
- Reader count meeting the target minimum, plus one distinct pseudonymous reader HMAC per independent input.
- A safe relative path, NPY encoding and SHA-256 for every original reader mask. The loader opens each independent reader mask, verifies exact bytes, dtype, shape and class ontology; a self-asserted reader_count alone is rejected.
- adjudicated=true plus a structured adjudication record: pseudonymous adjudicator, method, outcome and an evidence SHA-256 that must match the artifact's adjudication evidence hash.
- Pairwise reader-mask Dice, IoU and exact pixel agreement, plus each reader's agreement with the final adjudicated mask, can be generated with the `audit-readers` command. The command verifies and opens the consensus array and every source-reader array; it does not open source DICOM images. These are descriptive QA outputs; acceptance thresholds must be frozen in the task protocol before examining the cohort.

For an annotated mask, value 0 is background and every nonzero value must exist in that target's class map. The validator recomputes class values and per-class pixel counts from the .npy bytes and compares them with the manifest. It also verifies source dimensions, mask dimensions, byte hash and path confinement. A shape mismatch, unknown class value, missing class count, altered byte or non-adjudicated artifact blocks the record.

Background is only the background region inside a fully adjudicated annotation. It must not be inferred from an unknown region, missing file or unannotated part of an image. If the adjudication protocol includes ignored/uncertain areas, they must be represented by a declared target class or another explicitly versioned task policy; they must not be silently painted as background.

## 6. Canonical hash

The manifest digest is calculated over canonical JSON excluding only the root manifest_sha256 field. Serialization uses UTF-8, sorted keys, compact separators, no ASCII escaping and rejects NaN/Infinity.

    payload = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    manifest["manifest_sha256"] = hashlib.sha256(canonical).hexdigest()

The manifest hash binds declarations and evidence references. It does not embed or authenticate external evidence files; retain those files in the governed research workspace and independently adjudicate them.

## 7. Validate artifacts and create patient splits

First validate manifest metadata without opening images or mask arrays:

    py -3 scripts/mask_dataset.py validate --manifest "D:/OncoPrecisionData/Masks/mask-manifest.json"

Create deterministic patient-level train/validation/test splits before extracting tiles, patches or augmented samples:

    py -3 scripts/mask_dataset.py audit-readers --manifest "D:/OncoPrecisionData/Masks/mask-manifest.json" --data-root "D:/OncoPrecisionData/Masks" --output "D:/OncoPrecisionData/Masks/analysis-control/reader-agreement.json"

    py -3 scripts/mask_dataset.py make-splits --manifest "D:/OncoPrecisionData/Masks/mask-manifest.json" --output "D:/OncoPrecisionData/Masks/analysis-control/mask-split.json" --seed 20261214

Verify the split against the exact manifest:

    py -3 scripts/mask_dataset.py validate-split --manifest "D:/OncoPrecisionData/Masks/mask-manifest.json" --split-manifest "D:/OncoPrecisionData/Masks/analysis-control/mask-split.json"

The split uses verified patient HMACs, not image/study IDs, is deterministic and label-blind, and is bound to the manifest hash. It requires each target to have at least one annotated image and every declared foreground class to have positive pixel support in each partition. It records annotation-state and pixel-count denominators. Unknown/not-applicable states are not artificially balanced or relabelled.

Before training, the pathway loader must independently resolve and hash-check the selected image and .npy artifacts. The metadata/split CLI deliberately does not open image pixels or mask arrays.

## 8. Segmentation baseline runner

The task-specific runner is implemented in src/oncoprecision/training/segmentation.py and exposed through scripts/mask_train.py and the shared training dispatcher.

It uses a non-pretrained 2D U-Net with protocol-bound architecture, source-grid non-overlapping tiles, modality-domain DICOM normalization, PixelPadding exclusion, MONOCHROME1 inversion and ignore-index masking for invalid/padded/unknown/not-applicable pixels. The loss is cross-entropy plus soft Dice. A batch with no valid reference pixels contributes differentiable zero and is skipped by the optimizer.

Each run consumes exactly one target and its own immutable FROZEN protocol. A ROI manifest may include whole-breast and pectoral targets, but they execute as separate protocol-bound runs. Patient partitions are created before tile construction. Checkpoint selection uses macro mean foreground Dice with equal patient weight on validation only. After freezing the checkpoint, the runner claims a one-time O_EXCL test receipt before resolving any test DICOM or mask artifact. Test reporting includes aggregate confusion-matrix metrics, equal-patient summaries and patient-cluster bootstrap intervals (ADR-0036).

Example invocation for a future admitted and frozen target:

    py -3 scripts/mask_train.py --data-root "D:/OncoPrecisionData/Masks" --mask-manifest "D:/OncoPrecisionData/Masks/mask-manifest.json" --split-manifest "D:/OncoPrecisionData/Masks/analysis-control/mask-split.json" --dataset-record "D:/OncoPrecisionData/Masks/aime-dataset-record.json" --protocol "C:/OncoPrecision/docs/research/protocol-freezes/roi-whole-breast-unet-v1/1.0.0/protocol.json" --output-dir "D:/OncoPrecisionData/Masks/runs/whole-breast-v1"

The current task protocols are DRAFT and the local expert-mask cohort is not admitted, so this command must not be run against real data yet. Synthetic software tests do not establish reference truth; no real U-Net training or segmentation performance is claimed.

### Reader agreement reporting

The trainer verifies and loads each independent reader mask together with the final adjudicated mask. For every annotated source image it computes two descriptive summaries:

- **Pairwise reader agreement:** exact pixel agreement and per-class Dice/IoU for each distinct reader pair.
- **Reader-to-consensus agreement:** exact pixel agreement and per-class Dice/IoU for each reader compared with the final adjudicated mask.

The run manifest stores only aggregate denominators and averages: annotated image count, reader-pair/comparison count, mean exact pixel agreement and mean class metrics. Pairs/readers are averaged within each image first; image-level summaries then receive equal descriptive weight. It does not persist reader HMACs, image IDs or patient HMACs in the agreement summary. Both calculations use the valid source-pixel mask and exclude DICOM padding.

These statistics describe annotation concordance; they are not model-performance endpoints, an adjudication substitute or proof of reference truth. The final adjudicated mask is the protocol-defined consensus, not an independent gold standard. Any threshold used to accept/reject an annotation cohort must be prespecified in the frozen annotation protocol, never selected after inspecting these results.

## 9. Current dataset boundary

- Local expert-mask cohort: candidate source for whole-breast, pectoral and tissue-component masks. It is not admitted until local authorization, privacy/ethics, AIME, source integrity, verified patient linkage, dual-reader adjudication and protocol freeze are documented.
- VinDr-Mammo: public source annotations provide reader-localization boxes, not this contour reference. The current public schema also does not establish longitudinal patient identity. It cannot unlock lesion-mask training.
- Mammo-MX: D1-D4 reader-density labels are not pixel-level tissue components.
- FCM outputs and Otsu ROI candidates: exploratory unsupervised/proposal outputs, never a substitute for adjudicated references.

A passing synthetic mask-manifest test validates software contracts only. It does not establish lawful data access, expert qualification, adjudication truth or model generalization.
