# MVP-0B.1 — Evidence-bound experiment bundle contract

**Schema:** bundle `1.0`; split manifest `1.0`; split audit `1.0`; endpoint contract `1.0`; preprocessing `1.0`; configuration `1.0`; statistical plan `1.0`.  
**Purpose:** fail-closed pre-registration consistency gate. It does not create partitions, train a model or infer labels.

## 1. Required registration path

```text
Verified intake run + source MATCH
        │
        ▼
Frozen protocol + freeze receipt ── pathway READY_FOR_IMPLEMENTATION
        │                             source/evidence audit + matrix
        ▼
Experiment manifest + bundle file
        │
        ▼
Supplied split manifest ──► recomputed split audit
        │
        ▼
Endpoint contract + preprocessing + config + statistical plan
        │
        ▼
Git commit/tree + runtime environment match
        │
        ▼
experiment validate-bundle
        │ PASS only
        ▼
experiment register-verified
        │
        ▼
SQLite event 1: BUNDLE_VERIFIED
        │
        ▼
RUN_STARTED → artifacts/deviations → terminal event
```

The verifier reopens the completed intake bundle and source directory. The intake run must be `VERIFIED`, source comparison must be `MATCH`, and there must be no warnings or failed checks. The experiment bundle is therefore bound to a completed, source-matched intake, not merely to an operator-supplied SHA-256 string.

## 2. Bundle file

The top-level JSON object contains exactly:

| Field | Meaning |
|---|---|
| `schema_version` | `1.0` |
| `experiment_id` | Must equal the immutable ExperimentManifest ID |
| `manifest_sha256` | Canonical hash of the typed experiment manifest |
| `protocol_snapshot_path` | Frozen/preregistered protocol snapshot inside repository |
| `freeze_record_path` | Linked freeze receipt inside repository |
| `pathway_path` | Pathway record inside repository |
| `evidence_registry_path` | Evidence registry |
| `source_audit_registry_path` | Primary-source audit registry |
| `validation_matrix_path` | Master validation matrix |
| `endpoint_contract_path` | Endpoint IDs, roles and exact protocol statements |
| `split_manifest_path` | Supplied split contract |
| `split_audit_path` | Independently recomputed split audit |
| `preprocessing_path` | Ordered preprocessing steps and parameters |
| `config_path` | Configuration and named random seeds |
| `statistical_analysis_plan_path` | Unit, uncertainty/missingness policy and frozen plan |

Every repository path must be relative, resolve inside the repository root and contain no symlink component. Path traversal, absolute paths and Windows drive paths are rejected.

## 3. Frozen protocol and source chain

The validator requires:
- pathway state exactly `READY_FOR_IMPLEMENTATION`; `BLOCKED`, `DRAFT`, `RETIRED` and other states cannot register;
- pathway intended use exactly `RETROSPECTIVE_RESEARCH_ONLY`;
- protocol state `FROZEN` or `PREREGISTERED`, supported schema, valid self-hash and matching protocol ID/pathway/data scope;
- freeze receipt with matching protocol ID/version/hash/status, canonical receipt hash, and source commit;
- evidence registry and source-audit registry to validate and cross-reference;
- protocol, pathway and repository paths to satisfy `validate_research_workspace` against the master validation matrix.

`PREREGISTERED` still requires the existing external DOI/HTTPS registration reference. A local freeze receipt is unsigned and does not constitute an external registration.

## 4. Supported split contract

Split manifest fields are exact:

```json
{
  "schema_version": "1.0",
  "split_id": "study-split-v1",
  "dataset_manifest_sha256": "64-lowercase-hex",
  "data_scope": "RESEARCH_COHORT",
  "split_unit": "PATIENT",
  "split_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
  "sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE",
  "groups": [
    {"group_sha256": "64-lowercase-hex", "partition": "TRAIN"},
    {"group_sha256": "64-lowercase-hex", "partition": "VALIDATION"},
    {"group_sha256": "64-lowercase-hex", "partition": "TEST"}
  ]
}
```

Allowed scope/unit combinations:

| Scope | Split unit | Policy |
|---|---|---|
| `SYNTHETIC_SOFTWARE_FIXTURES` | `TEST_CASE` | `NO_SPLIT_SOFTWARE_CONTRACT_TEST`; all groups in partition `TEST`; `NO_CLINICAL_TEST_SET` |
| `RESEARCH_COHORT` | `PATIENT` | `PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST`; non-empty TRAIN/VALIDATION/TEST; `NO_TEST_ACCESS_BEFORE_FREEZE` |
| `PHANTOM_MEASUREMENTS` | Not supported by this bundle validator | Requires a separate acquisition-block contract |

Group IDs are SHA-256 of the internal pseudonymous patient key for research cohorts, or of source file content hash for synthetic test cases. Raw patient identifiers and source filenames are not stored in the split manifest. The validator derives the expected group set from the intake dataset manifest and requires exact one-to-one coverage. It rejects missing, duplicated or extra groups and inconsistent split metadata.

For research cohorts, every patient pseudonym must map to exactly one partition. This is a partition-consistency check, not proof that the upstream patient identity linkage is factually correct. Synthetic fixtures are software-contract test cases and must never be described as a clinical holdout or a performance benchmark.

## 5. Split audit

The audit is recomputed from the supplied split manifest and a source-matched verified intake run. It records:
- dataset manifest hash and split manifest hash;
- data scope, split unit and strategy;
- total source-group and declared-group counts;
- per-partition counts;
- duplicate-group count and leakage count;
- sealed-test access status;
- `audit_status=PASS` only when exact group coverage and scope policy agree.

The bundle validator recalculates this audit and compares the complete JSON object with the supplied `split_audit_path`. A precomputed audit with a valid-looking hash is not accepted if its contents do not reconcile.

## 6. Endpoint, preprocessing, config and statistical plan

The endpoint contract contains a frozen protocol hash, primary endpoint ID, endpoint ID list, reference-standard ID and exact reference-standard statement. Each endpoint has one ID, role (`PRIMARY` or `SECONDARY`) and exact statement copied from the frozen protocol. There must be one primary endpoint and no undeclared endpoint.

Preprocessing uses a strict, ordered list of unique step IDs, operation names and parameter objects. The configuration contains named non-negative random seeds that exactly match the experiment manifest. The statistical plan repeats the protocol hash, endpoints, reference standard and frozen statistical-analysis text, then declares analysis unit, uncertainty method, missingness policy and sealed-test policy.

Preprocessing, config and statistical-plan file-byte SHA-256 values must match the experiment manifest. Endpoint-contract and all other bundle artifacts are included in the validation receipt's artifact inventory.

## 7. Code and environment

The current Git HEAD commit and tree SHA must equal the immutable experiment manifest. Runtime Python version, platform/machine and OncoPrecision package version must also match. A run with a changed code tree or environment requires a new manifest/experiment ID.

`dataset_version` remains an operator-declared field because the current intake manifest records dataset ID and content hashes but not independently audited external release/version metadata. It must not be presented as source-authenticated.

## 8. Registration event state machine

The registry's recommended path is:

1. `validate-bundle` returns `PASS`.
2. `register-verified` calls the validator again immediately before registry insertion.
3. One SQLite transaction writes the immutable manifest and the first hash-chained event, `BUNDLE_VERIFIED`.
4. `RUN_STARTED` is allowed only as the next event.
5. Artifacts and protocol deviations append to the chain. One terminal event closes the run.

The generic `record_event()` API cannot create `BUNDLE_VERIFIED`. Metadata-only `register()` remains for compatibility, but cannot start a run and verifies as `NOT_VALID` until a verified receipt is present. The CLI's metadata-only `experiment register` path is disabled in favor of `register-verified`.

The verified event binds the bundle, manifest, validation report, dataset manifest, intake report, run-integrity manifest, split manifest, split audit and the artifact role/hash/size inventory. Sequence numbers and previous-event hashes are recomputed by the registry verifier.

## 9. CLI

```powershell
oncoprecision experiment audit-split --split-manifest ".\experiments\split.json" --intake-run-dir ".\runs\dataset-intake" --source-dir ".\data" --output-json ".\experiments\split-audit.json"

oncoprecision experiment validate-bundle --manifest ".\experiments\study.manifest.json" --bundle ".\experiments\study.bundle.json" --intake-run-dir ".\runs\dataset-intake" --source-dir ".\data" --repo-root "." --output-json ".\experiments\bundle-validation.json"

oncoprecision experiment register-verified --manifest ".\experiments\study.manifest.json" --bundle ".\experiments\study.bundle.json" --intake-run-dir ".\runs\dataset-intake" --source-dir ".\data" --repo-root "." --registry ".\.oncoprecision\experiments.sqlite3"

oncoprecision experiment start --experiment-id study-v1 --runner local
oncoprecision experiment verify
```

Exit code `0` indicates validation/registration command success; `2` indicates validation failure. A failed bundle creates no experiment row or run event through `register-verified`.

## 10. Explicit exclusions and limitations

- No split creation, randomization or patient partitioning is automated; the investigator supplies the split manifest.
- No training/evaluation runner, model weights, DICOM pixels or PHI are stored in the experiment registry.
- Physical phantom acquisitions require independent acquisition-block identity, calibration and metrology provenance; this DICOM bundle validator does not accept them.
- Malignancy remains BLOCKED. No binary malignancy experiment may proceed without audited lesion-to-patient-to-specimen pathology correspondence.
- The gate checks source references and hashes, not the truth/authenticity of rights documents, DUA, consent, ethics, patient identity or reference labels.
- Local freeze receipts and SQLite are unsigned and mutable, not trusted timestamps/WORM. A privileged actor who rewrites all files/database may recompute hashes.
- Passing software tests establishes implementation behavior only, not scientific, physical, clinical or regulatory validity.
