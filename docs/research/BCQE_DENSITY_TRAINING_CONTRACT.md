# BCQE reader-density agreement adapter contract (E0.20 subtask)

**Pathway:** `bcqe-composition`  
**Platform role:** one task adapter inside the multi-dataset/multi-pathway E0.20 architecture; not the full MVP training platform. See `docs/research/MULTI_DATASET_MULTI_PATHWAY_TRAINING_ARCHITECTURE.md` and ADR-0032.  
**Task:** four-class ordinal breast-density classification from one 2D mammogram image.  
**Use:** retrospective research only. **Not a medical device and not for clinical use.**

## Endpoint and estimand

The target is the source reader label `Breast Density`: D1/D2/D3/D4, mapped to BI-RADS density categories A/B/C/D. BIRADS B0–B6 is an independent assessment field and is not the target.

The model emits four probabilities per input image. The primary ordinal performance endpoint is quadratic weighted kappa (QWK); secondary endpoints are macro-F1, balanced accuracy, per-class sensitivity/specificity/F1, accuracy, multiclass Brier score and 15-bin expected calibration error. The test report also includes a 95% patient-cluster bootstrap interval (1,000 draws by default). The point metrics are image-level; uncertainty resamples patients so multiple images from one patient are not treated as independent bootstrap units.

This endpoint is not malignancy, pathology, a pixel-level tissue map, a 2D fibroglandular area estimate or volumetric breast density. BI-RADS categories cannot be used as segmentation masks; Dice is not a valid metric for this classification target.

## Admission contract

Training requires all of the following:

- Complete acquired B0–B6 archive coverage and a version-pinned acquisition manifest.
- Exact integrity checks for all selected ZIPs and `Metadata.csv`.
- Full metadata-to-DICOM reconciliation, exact ImageID/DICOM PatientID linkage and no unresolved exact-content duplicates.
- Every included image decodes under the declared AIME single-frame 2D mammography scope.
- Label syntax, density/assessment consistency, dimensions, laterality and projection view pass.
- Existing dataset governance returns `ACCEPTED`: rights, permitted use, local authorization, ethics/consent and independent privacy review have explicit evidence.
- At least three distinct patient pseudonyms occur in each density category for basic three-way feasibility; the split generator also requires at least 20 patients overall and each category present in every split. This is a computational feasibility floor, not a statistically powered sample-size justification.

Partial/B0-only acquisition is a technical pilot. It cannot enter split generation or training. The source record's license and the original authors' ethics approval do not automatically constitute local research authorization or privacy certification.

## Patient partitions

The deterministic stratified-group algorithm assigns entire HMAC-pseudonymized patients to train/validation/test with nominal proportions 70/15/15. It balances the patient-level presence of each density category, not the raw image count. All images from a patient remain in one split. A split manifest records seed, ratios, patient/image counts, class coverage and the dataset manifest hash. Any patient overlap, missing patient, stale manifest or class-absent split blocks training.

The test split is reserved for one final evaluation after checkpoint selection. The runner creates an exclusive local test-access receipt before reading any test images and refuses another evaluation on the same dataset manifest. This reduces accidental test-set reuse; because the receipt is local, it is not a WORM control and a privileged filesystem user could remove it.

## Baseline model and preprocessing

- Architecture: non-pretrained four-stage CNN (32/64/128/192 channels), global average pooling, dropout and four logits.
- Input: full mammogram field, resized to 512 × 512 with aspect ratio preserved and zero letterboxing. No center crop is used.
- Intensity: per-image 0.5–99.5 percentile clipping/scaling after excluding the DICOM PixelPaddingValue/PixelPaddingRangeLimit interval; MONOCHROME1 is inverted to a common MONOCHROME2 polarity.
- DICOM modality/VOI LUTs are not applied in this first baseline; this is recorded as a limitation and must be studied before a stronger model claim.
- No augmentation is applied in baseline v0.1.
- Optimizer: AdamW; class-weighted cross entropy with 0.03 label smoothing; square-root inverse class frequency weights calculated from train only.
- Patient-balanced weighted sampling reduces the influence of patients with more images.
- Early stopping selects the checkpoint by validation cross-entropy loss, not test metrics. Defaults: 30 epochs maximum, patience 7, learning rate 1e-3, weight decay 1e-4, seed 20261213.

PyTorch is an optional extra. The pipeline never downloads pretrained weights or external model parameters.

## Outputs and provenance

A run stores:
- `best_model.pt` — selected weights.
- `training_history.json` — training and validation losses/metrics per epoch.
- `evaluation.json` — one final test report, confusion matrix, per-class metrics and patient-cluster bootstrap intervals.
- `run_manifest.json` — dataset/split/configuration hashes, code commit/tree, software environment, seeds, checkpoint/evaluation hashes and test-access receipt digest.
- External `analysis-control/sealed-test-access.json` — local one-time test access record.

DICOM data, raw ImageID, PatientID, original DICOM UIDs, absolute paths and patient-level predictions are not copied into the model run. AIME's HMAC pseudonyms are kept only in the local dataset and split manifests outside Git. The source's six-digit patient token from ImageID is used only as an in-memory HMAC input when DICOM PatientID is absent; if a PatientID tag remains, it must match that token exactly. The override is keyed by the DICOM file SHA-256, the HMAC is scoped to the dataset ID, and the pseudonym is consistent whether PatientID is retained or scrubbed.

The run manifest is SHA-256 linked but is not an Ed25519 signature. Institutional executor attestation and a remotely anchored append-only model registry are not integrated into E0.20.

## Stop conditions

Stop without training on: unknown rights/authorization; unreviewed pixel privacy; mismatch between metadata and DICOM; missing patient linkage; exact-content duplicates requiring adjudication; unsupported DICOM or decoder failures; absent labels/classes; incomplete archive coverage; patient overlap; invalid or stale hashes; dirty Git worktree; already-used sealed test; missing PyTorch.

## Validation and interpretation

CI/unit tests must cover the label parser, hash verification, split determinism/leakage, ordinal metric calculations, cluster bootstrap and optional PyTorch preprocessing. A CI pass is software validation only. A local full-cohort audit and one real training run are separate acceptance gates and are not claimed by the branch until they are actually executed.

A baseline metric does not establish generalization outside this dataset, reader agreement, diagnostic sensitivity, patient benefit, clinical safety or regulatory compliance. A future model needs external, institutionally approved data, prespecified subgroup/domain-shift analyses and independent replication before any stronger research claim.
