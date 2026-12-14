# Detection Intelligence — paired benchmark workflow

## Scope

The benchmark compares three randomly initialized full-field box detectors with the same canonical spatial manifest, accepted AIME DatasetRecord, patient split, frozen dataset protocol, image preprocessing and optimizer budget:

1. Faster R-CNN MobileNetV3-Large-FPN
2. Faster R-CNN ResNet50-FPN-V2
3. RetinaNet ResNet50-FPN-V2

Each candidate first freezes its best checkpoint, validation-selected thresholds and validation-only confidence calibration. The coordinator verifies every candidate manifest and checkpoint before creating one shared, one-time test receipt. Only after that receipt does it resolve test DICOM paths and evaluate the candidates.

The candidate selected for use is chosen by validation only. Test comparisons are descriptive and cannot select the winner, change thresholds or trigger retraining.

## Mandatory data gates

Training is blocked unless the canonical spatial manifest, accepted AIME DatasetRecord, source rights/local authorization, source integrity, stable patient identity, coordinate semantics, explicit known-negative policy and hash-linked evidence pass. Only explicit KNOWN_NEGATIVE records with task-specific evidence provide empty targets. UNKNOWN remains excluded.

Public VinDr-Mammo annotation files do not establish a verified longitudinal patient identifier. Study/exam IDs are not accepted as patient IDs. Unannotated BI-RADS 2 images remain UNKNOWN. Mammo-MX density and BI-RADS labels are not lesion boxes.

## 1. Install the environment

From the repository root, run in PowerShell:

~~~powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev,detection]"
~~~

The project optional detection extra currently targets Torch 2.5.x and TorchVision 0.20.x. Training is local and uses random initialization; no external pretrained weights are downloaded.

## 2. Prepare data outside Git

Keep DICOM files, canonical spatial manifest, patient-grouped train/validation/test split, accepted AIME DatasetRecord, rights/DUA evidence, run output and sealed-test control receipt outside the repository.

The spatial manifest must preserve source file/pixel hashes, dimensions, view/laterality, reader spatial labels, coordinate semantics, patient HMAC, explicit annotation state and evidence hashes. Partition patients before tiling, patch extraction or augmentation.

## 3. Freeze the dataset protocol

The dataset-specific protocol at docs/research/pathways/full-field-detection/PROTOCOL.json is intentionally DRAFT in this repository. Do not mark it FROZEN or create a freeze record until the real cohort, rights/DUA, source annotations, patient-linkage policy, negative semantics and statistical plan have been reviewed through the approved Research OS workflow.

Commit the frozen protocol and its hash-linked freeze record first.

## 4. Freeze the three-family benchmark against the exact data release

BENCHMARK.json is a DRAFT template. The freeze command requires the external spatial manifest, patient split and accepted AIME DatasetRecord. It validates these against the frozen protocol and binds their exact SHA-256 hashes into BENCHMARK.json and BENCHMARK_FREEZE.json.

~~~powershell
python scripts/detection_benchmark.py freeze --data-root "D:\OncoPrecisionData\vindr-mammo" --spatial-manifest "D:\OncoPrecisionData\vindr-mammo\spatial-manifest.json" --split-manifest "D:\OncoPrecisionData\vindr-mammo\patient-split.json" --dataset-record "D:\OncoPrecisionData\vindr-mammo\aime-dataset-record.json" --benchmark-manifest docs/research/pathways/full-field-detection/BENCHMARK.json --protocol docs/research/pathways/full-field-detection/PROTOCOL.json --approver-role "RESEARCH PI / AUTHORIZED REVIEWER" --rationale "Approved dataset-specific paired full-field detector comparison."
~~~

The helper writes BENCHMARK.json and BENCHMARK_FREEZE.json. The local approval record is hash-linked but explicitly unsigned; it is not an electronic signature or a substitute for institutional governance. Review and commit both files before preflight/training. The working tree must be clean.

## 5. Run preflight

~~~powershell
python scripts/detection_benchmark.py preflight --data-root "D:\OncoPrecisionData\vindr-mammo" --spatial-manifest "D:\OncoPrecisionData\vindr-mammo\spatial-manifest.json" --split-manifest "D:\OncoPrecisionData\vindr-mammo\patient-split.json" --dataset-record "D:\OncoPrecisionData\vindr-mammo\aime-dataset-record.json" --protocol docs/research/pathways/full-field-detection/PROTOCOL.json --benchmark-manifest docs/research/pathways/full-field-detection/BENCHMARK.json
~~~

Preflight verifies AIME/rights evidence, dataset/protocol/benchmark hashes, patient split, reference image counts, train/validation DICOM paths and optional model dependencies. It does not resolve test DICOM paths or open test pixel data.

Expected outcomes are READY_FOR_TRAINING or READY_AFTER_OPTIONAL_DEPENDENCIES. Governance, identity, coordinate, known-negative or reference failures return BLOCKED.

## 6. Train and evaluate all candidates

~~~powershell
python scripts/detection_benchmark.py train --data-root "D:\OncoPrecisionData\vindr-mammo" --spatial-manifest "D:\OncoPrecisionData\vindr-mammo\spatial-manifest.json" --split-manifest "D:\OncoPrecisionData\vindr-mammo\patient-split.json" --dataset-record "D:\OncoPrecisionData\vindr-mammo\aime-dataset-record.json" --protocol docs/research/pathways/full-field-detection/PROTOCOL.json --benchmark-manifest docs/research/pathways/full-field-detection/BENCHMARK.json --output-dir "D:\OncoPrecisionRuns\detection-three-family-v1" --device cuda
~~~

Omit --device cuda to use CUDA when available, otherwise CPU. The output directory must be outside the repository and data root. It is created automatically.

Outputs include one best_detector.pt checkpoint and candidate_manifest.json per family, validation-selected thresholds and calibration temperatures, one shared sealed-test receipt, and benchmark_run.json with class-specific FROC, lesion/image/patient sensitivity, FP/image, calibration and patient-cluster bootstrap intervals.

## 7. Resume and irreversible test semantics

A candidate can be resumed only when its candidate manifest and checkpoint hashes verify and the recorded code commit/tree, dataset, AIME record, split, protocol and benchmark hashes still match. An incomplete candidate folder without a valid validation-frozen manifest is not overwritten; inspect or archive it manually.

The shared test receipt is created only after all three candidate checkpoints, thresholds and calibration artifacts are verified. It is unique per dataset and is never reset. A failure after the receipt consumes the release. A rerun requires a new approved test release/protocol version and independent control, not deletion of the receipt.

## Evidence boundary

The public VinDr-Mammo schema does not establish stable longitudinal patient identity, so study/exam IDs cannot unlock detector training. No real cohort has passed all admission gates, and no real checkpoint or real-cohort FROC result is claimed by repository CI. Synthetic tests validate software contracts, not clinical performance or clinical-use authorization.
