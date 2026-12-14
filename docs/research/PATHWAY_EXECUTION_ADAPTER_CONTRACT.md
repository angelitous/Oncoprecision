# MVP-0B.3 — Pathway execution adapter contract

**Adapter schema:** 1.0  
**Initial allowlisted runner:** synthetic-contract-assertions-v1  
**Supported pathway/data scope:** dataset-intake-governance / SYNTHETIC_SOFTWARE_FIXTURES only

## 1. Purpose

MVP-0B.3 connects the verified execution lifecycle from MVP-0B.2 to a concrete, deterministic pathway runner. It defines how a frozen experiment configuration selects an allowlisted implementation, how assertions are evaluated, and how a run produces the exact result-report 1.0 plus artifacts accepted by the experiment registry.

This is an adapter contract, not an extensible arbitrary-code plugin loader. The initial implementation deliberately supports one software-only runner. ROI, BCQE, Detection, Malignancy, Phantom and image-level QC algorithms are not implemented by this adapter.

## 2. Execution boundary

The CLI command performs one ordered transaction-like workflow across the registry and filesystem:

1. Load the immutable manifest.
2. Independently validate the complete experiment bundle and resolve its config_path.
3. Require the synthetic runner identifier/version and validate the declared assertion inventory.
4. Check that the output run directory does not already exist and has no symlinked parent path.
5. Call register_verified() to create or reuse the BUNDLE_VERIFIED receipt; repeated identical registration is idempotent.
6. Call start_verified_run(), which revalidates the bundle and creates a run-context receipt.
7. Reload the hash-bound runner configuration and compare runner ID/version/assertion inventory with the prepared in-memory plan; any in-memory mutation is rejected.
8. Execute the allowlisted runner against the verified bundle, frozen config, current intake run and source inventory.
9. Revalidate the bundle and config hash again immediately before producing output files.
10. Write a path-free deterministic runner summary plus the MVP-0B.2 result report.
11. Call record_verified_results() to hash-check the report and files and atomically append result/artifact/completion events.
12. Call verify_result_evidence() to reopen the report and artifact bytes.

A failure before a successful terminal receipt creates RUN_FAILED with a sanitized reason code. A completed runner whose assertions include failures still preserves the measured assertion fractions and assertion artifact; the command exits non-zero to signal the failed software gate. RUN_COMPLETED means the runner finished and its evidence was registered, not that every assertion passed.

## 3. Frozen runner configuration

The configuration remains part of the bundle and its SHA-256 remains bound by the immutable experiment manifest. The existing configuration top-level fields are unchanged:

~~~json
{
  "schema_version": "1.0",
  "random_seeds": {
    "python": 7,
    "numpy": 7
  },
  "parameters": {
    "mode": "synthetic-contract-only",
    "runner": {
      "runner_id": "synthetic-contract-assertions-v1",
      "runner_version": "1.0",
      "assertions": [
        {
          "assertion_id": "bundle-manifest-binding",
          "endpoint_id": "bundle-integrity-pass",
          "check_id": "BUNDLE_MANIFEST_BINDING"
        },
        {
          "assertion_id": "config-seed-binding",
          "endpoint_id": "bundle-integrity-pass",
          "check_id": "CONFIG_SEED_BINDING"
        },
        {
          "assertion_id": "endpoint-contract-binding",
          "endpoint_id": "bundle-integrity-pass",
          "check_id": "ENDPOINT_CONTRACT_BINDING"
        },
        {
          "assertion_id": "intake-run-verified",
          "endpoint_id": "bundle-integrity-pass",
          "check_id": "INTAKE_RUN_VERIFIED"
        },
        {
          "assertion_id": "split-audit-reconciliation",
          "endpoint_id": "group-coverage-pass",
          "check_id": "SPLIT_AUDIT_RECONCILIATION"
        }
      ]
    }
  }
}
~~~

The runner contract has an exact allowlist. It rejects an unknown runner/version, extra or missing runner fields, duplicate assertion IDs, duplicate check IDs, unsupported checks, endpoint IDs not present in the manifest, missing endpoint coverage and more than 32 assertions. The initial runner never imports a module or executes a command named in configuration.

## 4. Supported assertions

| Check ID | Independent software assertion |
|---|---|
| BUNDLE_MANIFEST_BINDING | Bundle experiment ID, manifest hash and current bundle byte hash match the immutable manifest and verified bundle report. |
| CONFIG_SEED_BINDING | Frozen config SHA-256 is unchanged and its seed mapping exactly matches the manifest. |
| SPLIT_AUDIT_RECONCILIATION | Stored split audit equals a recomputed audit from the split manifest, verified intake run and current source inventory; group counts reconcile, duplicate/leakage counts are zero and status is PASS. |
| ENDPOINT_CONTRACT_BINDING | Endpoint IDs, primary endpoint, reference-standard ID and protocol hash match the immutable manifest. |
| INTAKE_RUN_VERIFIED | Independent intake verification still reports VERIFIED, source MATCH, zero failed checks and zero warnings. |

The bundle validator already performs these core checks during admission. The runner repeats a bounded subset to produce explicit, machine-readable assertions at execution time. This is a software regression and provenance check, not independent scientific adjudication.

## 5. Runner output and endpoint semantics

The runner writes two files under a new, private run directory:

- runner-summary.json: stable, path-free assertion inventory with check IDs, observed/expected values, per-check PASS/FAIL, endpoint fractions, manifest/bundle/config hashes and an overall assertion outcome.
- result-report.json: strict MVP-0B.2 report schema, bound to the RUN_STARTED execution context and listing the summary file by SHA-256 and byte size.

Each configured endpoint receives one numeric software assertion fraction:

assertions passed for endpoint / assertions evaluated for endpoint

The report uses unit fraction, sample size equal to the number of configured assertions for that endpoint, method deterministic-synthetic-software-assertions-v1, frozen reference-standard ID and no inferential uncertainty interval. These are deterministic software-contract endpoints only. They are not sensitivity, specificity, FROC, Dice, malignancy probability, DQE, MTF, NPS, clinical accuracy or diagnostic-performance estimates.

runner-summary.json is deterministic for the same manifest, bundle, configuration and same check outcomes. The result report itself includes the actual run start and finish timestamps and is therefore run-specific. The frozen random-seed mapping is retained as provenance but is not consumed because this initial adapter is non-stochastic.

## 6. CLI

~~~powershell
oncoprecision experiment run-pathway --manifest ".\experiments\study.manifest.json" --bundle ".\experiments\study.bundle.json" --intake-run-dir ".\runs\dataset-intake" --source-dir ".\data" --repo-root "." --run-id "study-v1-run-001" --host-class "windows-x86-64" --run-root ".\runs\study-v1-run-001" --registry ".\.oncoprecision\experiments.sqlite3" --output-json ".\runs\study-v1-run-001-summary.json"
~~~

The runner ID is selected from the hash-bound configuration; callers cannot override it with arbitrary code or a command string. The command creates or reuses the BUNDLE_VERIFIED registry receipt via idempotent register_verified(), then runs the verified lifecycle, produces the report and records/re-verifies the evidence. assertion_outcome is either ALL_ASSERTIONS_PASS or ASSERTION_FAILURES; a completed run with assertion failures is registered for audit but returns a non-zero CLI exit code.

## 7. Failure and safety behavior

- A bundle/config/manifest/context mismatch fails closed.
- A result directory that already exists is never overwritten.
- Existing symlinked parent components are rejected before run start.
- The new run directory cannot be created inside the source directory or verified intake run.
- The optional CLI summary JSON must be outside the run root and may not overwrite an existing file or symlink; it cannot replace result-report.json or runner-summary.json after verification.
- No source directory, intake path, DICOM path, patient identifier or local path is written to result artifacts.
- Unsupported runner IDs, versions or assertion names are rejected; no dynamic import/eval/subprocess runner is used.
- Failures after RUN_STARTED append a sanitized RUN_FAILED event where the registry remains non-terminal.
- Artifact bytes are independently verified by the MVP-0B.2 registry and can be reverified later.

## 8. Explicit limitations

- Only synthetic software-contract assertions for dataset-intake-governance are supported.
- No DICOM images are analyzed by the runner and no model is trained or invoked.
- No real patient cohort, reader annotations, pathology reference, scanner acquisition, phantom measurements or physical metrology result is produced.
- The primary and secondary endpoint fractions are software test summaries, not biomedical performance measurements.
- Source and input bytes are revalidated but not locked against modification for the full duration of the process. A future runner must consume a captured, immutable input snapshot and record the exact input digest inventory actually used.
- The local registry/report hashes remain unsigned and not WORM.
- OncoPrecision remains a research prototype, not a medical device and not for clinical use.
