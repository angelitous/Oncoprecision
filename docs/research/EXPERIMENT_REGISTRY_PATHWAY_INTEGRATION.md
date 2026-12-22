# E0.20 — pathway training output to Experiment Registry

**Purpose:** connect every completed trainer to the existing append-only Experiment Registry without creating a second registry and without deriving endpoint definitions from the run after training.

## Core rule

The trainer writes a task-specific run_manifest.json. The Experiment Registry consumes that manifest only through the frozen training_result_adapter config in the verified experiment bundle. That adapter binds the exact protocol, dataset, split, code, runtime, seeds, configuration, endpoint metrics, denominators and artifact inventory.

The trainer does not choose a primary endpoint, endpoint unit, analysis method or endpoint statement. Those are defined in the immutable experiment manifest/config before RUN_STARTED. The record-training-result command does not accept metric values or endpoint IDs as CLI overrides.

## Supported lifecycle

1. Prepare an access-controlled research workspace; retain the source, AIME record, annotations, patient split, protocol and evidence outside Git.
2. Freeze the task-specific Research OS protocol. A DRAFT protocol cannot be used as a verified experiment protocol.
3. Define the experiment manifest, endpoint contract and training_result_adapter in the immutable config. Include exact metric paths and sample-size paths.
4. Validate and register the bundle, then start the verified run:

~~~powershell
oncoprecision experiment validate-bundle --manifest "experiments/detection-v1.manifest.json" --bundle "experiments/detection-v1.bundle.json" --intake-run-dir "D:/OncoPrecisionRuns/intake" --source-dir "D:/OncoPrecisionData/source" --repo-root "."

oncoprecision experiment register-verified --manifest "experiments/detection-v1.manifest.json" --bundle "experiments/detection-v1.bundle.json" --intake-run-dir "D:/OncoPrecisionRuns/intake" --source-dir "D:/OncoPrecisionData/source" --repo-root "." --registry ".oncoprecision/experiments.sqlite3"

oncoprecision experiment start-verified --manifest "experiments/detection-v1.manifest.json" --bundle "experiments/detection-v1.bundle.json" --intake-run-dir "D:/OncoPrecisionRuns/intake" --source-dir "D:/OncoPrecisionData/source" --repo-root "." --run-id "detection-v1-run-001" --runner "local-research-cpu-01" --host-class "CPU"
~~~

5. Execute the pathway trainer through scripts/training_orchestrator.py run with the exact dataset manifest, split manifest, dataset record and frozen protocol referenced by the bundle. The trainer writes its run manifest and artifact files to an external output directory.
6. Register the completed result from that output directory:

~~~powershell
oncoprecision experiment record-training-result --experiment-id "detection-v1" --bundle "experiments/detection-v1.bundle.json" --repo-root "." --run-root "D:/OncoPrecisionRuns/detection-v1-run-001" --run-manifest "run_manifest.json" --result-report "result-report.json" --registry ".oncoprecision/experiments.sqlite3" --output-json "D:/OncoPrecisionRuns/detection-v1-run-001/registration.json"
~~~

7. Independently reverify the result and artifact hashes:

~~~powershell
oncoprecision experiment verify-results --experiment-id "detection-v1" --result-report "D:/OncoPrecisionRuns/detection-v1-run-001/result-report.json" --run-root "D:/OncoPrecisionRuns/detection-v1-run-001" --registry ".oncoprecision/experiments.sqlite3"
~~~

For a signed executor run, supply the current administrator-managed --trust-store to result recording and verification. Do not create a second registry or write results into the source dataset directory.

The training orchestrator does not start a registry execution automatically. This is deliberate: RUN_STARTED must be bound to a registered, independently verified bundle before the model process begins.

## Run-manifest compatibility by pathway

| Pathway | Run-manifest evidence | Registry state |
|---|---|---|
| Full-field detection | protocol_sha256, dataset/split hashes, code commit/tree, runtime, random_seeds, model, training, validation-selected operating points, test_evaluation, test_froc_curves, patient-cluster bootstrap and artifact records | Envelope is compatible. The current VinDr source remains ineligible and detector protocol remains DRAFT; no real cohort result can be registered yet. |
| ROI/tissue/lesion U-Net | protocol_sha256, dataset_manifest_sha256 and mask_manifest_sha256 (same exact manifest digest), split hash, code commit/tree, runtime, seeds, model/training/class map, patient-level metrics, bootstrap, sealed-test receipt and artifact records including test_metrics.json | Envelope is compatible. Protocols remain DRAFT and no admitted expert-mask cohort exists. |
| BCQE FCM B0/B1 | Semantic protocol_sha256, source and dataset audit hashes, dataset/split hashes, configuration, code hashes, environment, seeds, patient/image denominators, artifact list and explicit test_access_status=NOT_ACCESSED | Compatible for preregistered validation-only exploratory endpoints after the protocol is frozen. It must not be reported as sealed-test or diagnostic performance. |
| Legacy D1–D4 reader-density CNN | Completed run status, finish time, package runtime, seeds, dataset/split hashes, test image/patient metrics and a byte-size-bound artifact array | Run manifest structure is normalized, but this model has no separate frozen Research OS protocol yet. It is not registerable as tissue segmentation or malignancy evidence. |

## Endpoint binding guidance

The fields below are candidate locations in the task run manifest, not a declaration of which endpoint is scientifically primary. The frozen protocol and endpoint contract must define the exact endpoint ID, statement, unit, method, sample unit and uncertainty before the bundle is signed.

| Pathway | Candidate metric locations | Candidate denominator locations |
|---|---|---|
| Detection | test_evaluation, class-specific test_froc_curves, patient_cluster_bootstrap | test image/patient counts within test_evaluation or the frozen split summary |
| U-Net | test_patient_level_summary, test_aggregate_metrics, test_patient_cluster_bootstrap | test_patient_level_summary.patient_count; image and valid-pixel counts only when the endpoint specifies that unit |
| BCQE FCM | aggregate_by_method_and_patient_split.B0.validation, aggregate_by_method_and_patient_split.B1.validation, model_stability | validation patient/image counts from patient_counts_by_split and image_counts_by_split |
| Reader-density CNN | test_evaluation.image_level_metrics, test_evaluation.patient_cluster_bootstrap | exact test patient and image counts in the run manifest |

For FCM, the test partition is intentionally unaccessed. Only endpoints declared as training-stability or validation-composition summaries may be considered; test endpoints must remain NOT_EVALUABLE until a separately frozen protocol authorizes a one-time test evaluation.

## Fail-closed requirements

The adapter rejects:
- no active verified RUN_STARTED event or a bundle that differs from the registered bundle receipt;
- protocol, source manifest, split, code, runtime, seed or executed configuration mismatch;
- missing endpoint, changed endpoint statement, non-finite metric, missing denominator or non-positive sample size;
- incomplete artifact inventory, unsafe path, byte-size mismatch or SHA-256 mismatch;
- a training finish time that predates the registry start.

The result adapter's REGISTERED_AND_VERIFIED outcome means schema, hashes, bundle, event chain and preregistered endpoint bindings are consistent. It is not an independent scientific-validity, external-generalization, clinical-utility or regulatory assessment.

## Current gate status

- The generic detection and U-Net run manifests expose the shared provenance and artifact contract.
- The U-Net run manifest aliases the exact mask manifest digest as both dataset_manifest_sha256 and mask_manifest_sha256, and its test_metrics.json is part of the sealed artifact inventory.
- BCQE FCM writes the semantic Research OS protocol digest. Its current protocol is DRAFT and the test partition remains unaccessed.
- The legacy reader-density CNN now emits finished_utc, task status, package runtime and a path/SHA-256/byte-size artifact array, but it still lacks a dedicated frozen Research OS protocol.
- No real-source training run is currently eligible for result registration. The next action for any pathway is to admit its source evidence, freeze its protocol and preregister its exact endpoints—not to fabricate a bundle or infer a primary metric from the output.
