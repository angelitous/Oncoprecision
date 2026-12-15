# MVP-0B.3 — Training result adapter

**Purpose:** connect one completed pathway-specific training run to the existing Experiment Registry without creating another registry, changing endpoints after training, or trusting a metric copied into a CLI argument.

**Implementation:** src/oncoprecision/experiments/training_result.py, ExperimentRegistry.get_active_run_context(), and oncoprecision experiment record-training-result. The adapter structure is specified by docs/schemas/training-result-adapter.schema.json.

## 1. Lifecycle

~~~text
Verified intake + frozen protocol + source-matched bundle
                    |
                    v
         Experiment Registry
             BUNDLE_VERIFIED
                    |
                    v
              RUN_STARTED
                    |
                    v
  Task-specific trainer writes run_manifest.json
  checkpoint / metrics / overlays / provenance
                    |
                    v
  record-training-result
    - reopens active verified run context
    - checks config file SHA-256 from immutable manifest
    - reads endpoint bindings from config.parameters
    - verifies endpoint statements against endpoint-contract.json
    - checks code, runtime, seeds, dataset, split and protocol hashes, and enforces that the training run timestamps do not precede the registry RUN_STARTED receipt
    - re-hashes run manifest and every artifact
    - writes result-report.json
                    |
                    v
  record_verified_results()
    - validates exact endpoint inventory and artifacts
    - appends ARTIFACT_RECORDED events
    - appends RESULTS_RECORDED
    - appends RUN_COMPLETED atomically
                    |
                    v
  verify_result_evidence()
    - reopens report and artifacts
    - verifies current trust store for signed runs
~~~

The adapter uses the registry's existing state machine. It cannot insert a terminal event directly. A run must have exactly one verified bundle receipt and one active verified start.

## 2. Pre-registration requirement

Each experiment config keeps the existing three-field structure:

~~~json
{
  "schema_version": "1.0",
  "random_seeds": {
    "python": 7,
    "numpy": 7
  },
  "parameters": {
    "training_result_adapter": {
      "schema_version": "1.0",
      "finished_utc_path": ["finished_utc"],
      "limitations_path": ["limitations"],
      "provenance_bindings": {
        "protocol_sha256": ["protocol_sha256"],
        "dataset_manifest_sha256": ["dataset_manifest_sha256"],
        "split_manifest_sha256": ["split_manifest_sha256"],
        "code_commit_sha": ["code_commit_sha"],
        "code_tree_sha": ["code_tree_sha"]
      },
      "runtime_bindings": {
        "python_version": ["runtime", "python_version"],
        "platform": ["runtime", "platform"],
        "oncoprecision_version": ["runtime", "oncoprecision_version"]
      },
      "random_seed_bindings": {
        "python": ["random_seeds", "python"],
        "numpy": ["random_seeds", "numpy"]
      },
      "configuration_bindings": [
        {
          "config_path": ["parameters", "model"],
          "run_manifest_path": ["model"]
        },
        {
          "config_path": ["parameters", "training"],
          "run_manifest_path": ["training"]
        }
      ],
      "endpoint_bindings": [],
      "artifact_manifest_path": ["artifacts"],
      "artifact_roles": {},
      "auxiliary_artifacts": [],
      "limitations": [
        "Task-specific, preregistered limitations."
      ]
    }
  }
}
~~~

The example intentionally leaves endpoint_bindings empty; it is a schema illustration, not an executable experiment. A valid adapter must bind every endpoint in the immutable experiment manifest exactly once and no additional endpoint.

Each endpoint binding declares:
- exact endpoint_id and exact protocol_statement from the frozen endpoint contract;
- a JSON path into the run manifest for the metric and its sample-size denominator;
- unit and method;
- optional uncertainty method and lower/upper paths, or an explicit NOT_EVALUABLE explanation for a secondary endpoint.

The primary endpoint must be emitted as a finite numeric estimate with a positive sample size. It cannot be marked NOT_EVALUABLE. A missing secondary metric may be reported as NOT_EVALUABLE only with explicit limitations; the result is then COMPLETE_WITH_LIMITATIONS.

The configuration file's raw SHA-256 is already in the immutable experiment manifest and verified bundle. Editing endpoint bindings after registration invalidates the bundle and the active-run context.

## 3. Provenance requirements

The adapter checks the task run manifest against:
- the frozen protocol semantic SHA-256;
- the exact dataset and split manifest SHA-256 values;
- Git commit and tree SHA-256 values;
- Python/platform/package runtime values;
- named random seeds;
- the model/training parameters declared in the frozen experiment config.

A run manifest's self-hash is recomputed if present. A hash-shaped string is not accepted as proof by itself; the referenced files are reopened and hashed.

The adapter adds the run manifest itself, each item in the run manifest's artifact inventory and any explicitly declared auxiliary artifacts to the result report. Artifact roles are selected from the frozen config's artifact_roles map; there is no metric or artifact role supplied as a CLI override after training.

## 4. CLI

After a task trainer has completed and the experiment registry has an active RUN_STARTED event:

~~~powershell
oncoprecision experiment record-training-result --experiment-id study-detection-v1 --bundle experiments/study-detection.bundle.json --repo-root . --run-root D:/OncoPrecisionRuns/detection-run-001 --registry .oncoprecision/experiments.sqlite3 --trust-store D:/OncoPrecisionAdmin/provenance-trust-store.json --output-json D:/OncoPrecisionRuns/detection-run-001/registration.json
~~~

The trust store is required for signed executor runs; omit it only for the existing unsigned local Research OS flow. The command writes the standardized report, registers verified result evidence and re-verifies the committed report/artifacts. The result-report JSON and all artifact files remain outside Git.

To independently recheck a previously completed record, use the existing command:

~~~powershell
oncoprecision experiment verify-results --experiment-id study-detection-v1 --result-report D:/OncoPrecisionRuns/detection-run-001/result-report.json --run-root D:/OncoPrecisionRuns/detection-run-001 --registry .oncoprecision/experiments.sqlite3 --trust-store D:/OncoPrecisionAdmin/provenance-trust-store.json
~~~

## 4.1 Mammo-MX BCQE cohort adapter

The patient-grouped Mammo-MX B0/B1 FCM runner is integrated through scripts/training_orchestrator.py. Registry mode requires all three CLI bindings: experiment ID, the exact bundle already registered in BUNDLE_VERIFIED, and the active run root. It refuses metadata-only registry rows, a stale bundle receipt, a changed source/split/protocol hash, an altered code tree, a runtime or random-seed mismatch, output paths outside the active run root, or an unclean repository checkout.

The task writes its native outputs under a run-root subdirectory, for example bcqe_fcm/run_manifest.json. The result adapter resolves artifact paths relative to that nested task manifest while keeping the Experiment Registry run root as the common artifact boundary. The B0 and B1 membership-map artifacts may share a basename; artifact IDs are generated from the full relative path to avoid collisions.

The frozen experiment config must include:

- parameters.bcqe_fcm: the exact object returned by oncoprecision.training.bcqe_fcm.build_bcqe_fcm_configuration() for the selected seed and pathway parameters. The orchestrator computes the expected object and compares it exactly before execution.
- random_seeds: exactly the frozen FCM seed names for this pathway. In Registry mode with a supplied patient split these are fcm and b1; split generation is not rerun.
- parameters.training_result_adapter: all standard provenance/runtime/random-seed/configuration bindings, one endpoint binding for every endpoint in the frozen manifest, artifact-manifest path, artifact roles and limitations.
- endpoint bindings: exact endpoint IDs/statements/reference-standard fields copied from the frozen endpoint contract. The metric paths may address values emitted by the cohort run manifest, such as metrics.B0_train_stability_ari_mean, metrics.B1_train_stability_ari_mean, metrics.B0_validation_uncertain_pixel_fraction, metrics.B1_validation_uncertain_pixel_fraction and their declared sample-size paths under sample_sizes. These are available values, not proposed endpoints; the frozen protocol/investigator must choose which are primary/secondary, define the analysis unit, units/methods and uncertainty, and bind them before bundle registration.

The runner receives the exact protocol snapshot, split manifest and split audit from the verified bundle. It maps each group_sha256 back to an AIME patient pseudonym, rejects unknown/duplicate/missing groups, requires non-empty TRAIN/VALIDATION/TEST partitions and uses the frozen assignment exactly. It fits B0/B1 only on TRAIN and applies fixed-center inference only to VALIDATION. It does not hash, decode, infer from or visualize TEST DICOM files. Its run manifest binds both the externally frozen split hash and a separate hash for the internal execution summary; the primary split_manifest_sha256 binding remains the frozen bundle input.

TRAIN sampling and VALIDATION inference now use `MammoMXCohortFeatureDataLoader`. The loader iterates patient groups deterministically, balances the configured sample count across that patient's images and yields bounded image mini-batches. When a bounded cache is supplied, it copies only the current source DICOM into the shared SHA-256 cache, acquires a lease, performs AIME decoding/feature extraction, releases the lease and evicts the temporary cache copy. The original source file is never deleted. The exact `image_batch_size` is part of the frozen `parameters.bcqe_fcm` object and is also passed through `--image-batch-size`; a mismatch is rejected before execution. The cache byte budget and minimum-free-space reserve are operational controls reported in the run, not scientific model endpoints.

When Registry mode is used, the orchestrator invokes the local disk-budget guard before and after the cohort run, then calls record_training_result() and its Registry verification path. The disk guard can evict only eligible unleased raw-image cache objects; it never deletes the task output, input snapshot, checkpoint, Registry or source data. If the frozen endpoint adapter is absent or inconsistent, the cohort execution cannot be marked complete in the Registry.

Example invocation after the active run has been registered and started:

~~~powershell
python scripts/training_orchestrator.py run --task bcqe-unsupervised-composition --dataset mammo-mx-17740027 --repo-root . --data-root D:/MammoMX/admitted --dataset-manifest D:/MammoMX/admitted/bcqe_density_dataset_manifest.json --dataset-record D:/MammoMX/admitted/dataset_record.local.json --output-dir D:/OncoPrecisionRuns/<run-id>/bcqe_fcm --evidence D:/MammoMX/admitted/training-evidence.json --experiment-id <experiment-id> --experiment-registry D:/OncoPrecisionRuns/experiments.sqlite3 --experiment-bundle experiments/mammo-mx-bcqe.bundle.json --experiment-run-root D:/OncoPrecisionRuns/<run-id> --seed <frozen-fcm-seed>
~~~

The identity key used by AIME remains a local secret/environment input and is never a CLI argument, run-manifest value or repository file. The exact source DatasetRecord, dataset manifest, source-audit artifacts, protocol, split, endpoint contract, preprocessing, config and statistical plan remain governed by the experiment bundle.

## 5. Task and endpoint separation

The adapter is task-agnostic, but each experiment must provide its own frozen config bindings and endpoints. Examples of distinct endpoint families include:
- BCQE FCM: validation-only cluster stability/uncertain-pixel summaries when the frozen protocol defines these as endpoints; a run with test_access_status=NOT_ACCESSED must not be described as sealed-test performance.
- Full-field detection: class-specific FROC/sensitivity at predeclared false-positive-per-image operating points, with patient-level denominators and uncertainty.
- ROI/tissue/lesion U-Net: per-class Dice/IoU/sensitivity and patient-cluster intervals, each for the exact frozen target.
- Reader-density CNN: QWK, macro-F1 and balanced accuracy only when its frozen endpoint contract declares them. Reader density is not tissue segmentation and not malignancy.

The adapter does not infer which metric should be primary. The investigator must define endpoint IDs, reference standard, statements, sample unit, missingness and analysis in the frozen protocol and bundle before starting the run.

## 6. Explicit boundary

A software registry PASS proves schema, hash, artifact, bundle, event-chain and declared-endpoint consistency. It does not establish scientific validity, external generalization, reader agreement, diagnostic accuracy, clinical utility or regulatory conformity. Synthetic adapter integration tests exercise the software lifecycle only. Real model results require an admitted source cohort and a frozen, task-specific analysis plan.
