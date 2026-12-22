# Experiment Contract — OncoPrecision

**ID:** ONCOPRECISION-EXPERIMENT · **Version:** 1.0 · **Owner:** Block 05  
**Schema:** `schemas/contracts/v1/experiment.schema.json` · **Status:** reference specification

## Purpose and authority

Define the immutable portable identity of one preregistered research design. Bind Task Contract, admitted dataset snapshots, annotation/reference evidence, split, preprocessing, code, configuration, runtime, random seeds and statistical plan.

This common envelope does **not** replace existing detailed execution controls:
- `docs/research/EXPERIMENT_BUNDLE_CONTRACT.md`: preregistration and bundle consistency.
- `docs/research/EXPERIMENT_EXECUTION_CONTRACT.md`: run context, result report and artifact registration.
- `docs/research/PATHWAY_EXECUTION_ADAPTER_CONTRACT.md`: allowlisted adapter and execution lifecycle.
- Replication contracts/ADRs: repeat runs, recovery and aggregation.

Implementations map to these detailed records; they do not create a competing experiment registry or weaken exact-field/hash rules.

## Immutable identity

An experiment has stable ID/version. Any result-affecting change to target, data version, annotation, split, protocol, preprocessing, method, code commit/tree, configuration, statistical plan or runtime creates a new immutable experiment revision/ID. Retries/recovery follow the existing replication/execution contracts. Completed runs and registered artifacts are never overwritten.

## Frozen protocol and datasets

Reference a frozen/preregistered protocol by ID/version/state/hash. It binds hypothesis, population, endpoints, reference standards, eligibility/inclusion/exclusion, analysis, missingness and uncertainty/abstention rules.

Each dataset binding names exact dataset ID/version, manifest hash, rights/admission evidence, task-compatibility decision, annotation/reference identity and source domain. Only exact `ELIGIBLE` bindings with current rights/privacy gates can execute. A registry record does not prove local files exist.

## Split and leakage policy

- `RESEARCH_COHORT`: verified patient-grouped train/validation/sealed-test for patient-image modeling.
- `PHANTOM_MEASUREMENTS`: independent acquisition blocks; dependent repeated measurements stay grouped as prespecified.
- `SYNTHETIC_SOFTWARE_FIXTURES`: test-case identity and no clinical test set.

All views, breasts, lesions, crops, tiles and augmentations from one patient remain in one partition. Sealed test cannot be used for model selection, thresholds, calibration, feature selection or preprocessing fit. Normalization/imputation/feature selection and learned transforms fit on TRAIN only. Bind split manifest and independently recomputed audit to admitted inventory. Unverified patient linkage blocks patient-independent evaluation.

## Code, environment and method

Bind Git commit/tree, clean/dirty snapshot state, dependency lock/environment hash, runtime, OS/architecture or container digest, named seeds, method/architecture version, initialization/pretrained-weight provenance and configuration hash.

No manifest-supplied command, shell string or arbitrary module path may execute. Dispatch only through an explicit allowlisted adapter registry with frozen config.

## Endpoints and run lifecycle

Freeze endpoint IDs/roles, metric definitions/units, reference-standard IDs, analysis unit, matching/operating point, CI/uncertainty method and statistical plan as applicable. Metrics must fit the task (e.g. FROC for detection; Dice for referenced segmentation; QWK for ordinal reader density; ICC/CV for stability; bias/repeatability for measurement; traceable metrology for physics; cluster stability for exploratory FCM).

Common lifecycle: `PLANNED → PREFLIGHTED → REGISTERED → RUNNING → SUCCEEDED / SUCCEEDED_WITH_LIMITATIONS / FAILED / ABORTED`. PREFLIGHTED alone does not authorize execution. Detailed execution contracts govern receipts, events, artifact hashes and verification. Failures retain sanitized reason codes.

## Example

~~~json
{
  "schema_version": "1.0", "contract_type": "EXPERIMENT",
  "experiment_id": "bcqe-density-baseline-v1", "experiment_version": "1.0.0",
  "task_id": "bcqe-reader-density-agreement", "task_version": "1.0.0", "data_scope": "RESEARCH_COHORT",
  "dataset_bindings": [{"dataset_id": "mammo-mx-17740027", "dataset_version": "1.0.0", "dataset_manifest_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "eligibility_decision": "ELIGIBLE", "reference_standard_id": "source-reader-density-v1"}],
  "protocol": {"protocol_id": "bcqe-density-protocol", "protocol_version": "1.0.0", "status": "FROZEN", "sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},
  "split": {"split_id": "patient-split-v1", "split_unit": "PATIENT", "strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST", "split_manifest_sha256": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc", "split_audit_sha256": "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd", "sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE"},
  "preprocessing": [],
  "method": {"method_id": "bcqe-reader-density-cnn", "method_version": "1.0.0", "method_family": "DEEP_LEARNING", "configuration_sha256": "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"},
  "code": {"commit_sha": "1111111111111111111111111111111111111111", "tree_sha": "2222222222222222222222222222222222222222", "worktree_state": "CLEAN"},
  "environment": {"runtime": "Python 3.11", "dependency_lock_sha256": "3333333333333333333333333333333333333333333333333333333333333333", "platform": "linux-x86_64"},
  "random_seeds": {"python": 7, "numpy": 7, "torch": 7},
  "endpoints": [{"endpoint_id": "density-qwk", "role": "PRIMARY", "metric": "QUADRATIC_WEIGHTED_KAPPA", "reference_standard_id": "source-reader-density-v1"}],
  "status": "SPECIFIED", "created_at": "2026-12-14T00:00:00Z"
}
~~~

Illustrative design only; not evidence that this run occurred or achieved a metric.

## Acceptance tests

Reject non-frozen protocol, data binding without exact version/hash/ELIGIBLE decision and independent rights evidence, overlapping patient groups, crops/tiles split separately, sealed-test use for tuning, unfrozen code/config/environment/seeds/endpoints, arbitrary manifest execution and post-registration artifact mutation. A schema-valid experiment may still be blocked by absent data, non-executable adapter or unapproved protocol.
