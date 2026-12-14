# MVP-0B.2 — Experiment execution and result-evidence contract

**Schema:** execution result report 1.0; event additions RESULTS_RECORDED and verified RUN_COMPLETED.  
**Purpose:** bind one pathway-specific execution output to an immutable experiment manifest, verified input bundle, run identity, frozen endpoints and recomputed artifact hashes.

## 1. Scope and boundary

MVP-0B.2 implements the evidence and lifecycle control plane around an execution. It does **not** implement model training, inference, reader annotation, metrology acquisition or endpoint-specific scientific analysis. A pathway-specific runner must produce the result report and output files. The registry validates provenance, structure and file bytes; it does not establish that a reported metric is scientifically true.

Current supported result-report scopes are those already admitted by the verified DICOM intake bundle: SYNTHETIC_SOFTWARE_FIXTURES and RESEARCH_COHORT. Physical phantom acquisition remains outside this contract and requires a separate acquisition-block evidence bundle. Current tests exercise synthetic software assertions only.

## 2. Verified lifecycle

~~~text
BUNDLE_VERIFIED (event 1)
        |
        v
start-verified
  - revalidates current bundle
  - compares it with registered bundle hash
  - creates run_id and execution-context hash
        |
        v
RUN_STARTED (event 2)
        |
        +---- ARTIFACT_RECORDED / PROTOCOL_DEVIATION (optional)
        |
        v
pathway-specific runner writes files + result-report.json
        |
        v
record-results
  - validates report against manifest and RUN_STARTED
  - re-hashes every listed file under run root
  - rejects missing, changed, unsafe or symlinked artifacts
        |
        v
ARTIFACT_RECORDED (one per result artifact)
        |
        v
RESULTS_RECORDED
        |
        v
RUN_COMPLETED (terminal)
        |
        v
verify-results (reopens report and files; rechecks hashes)
~~~

The event chain is hash-linked. The generic record_event API may preserve a legacy metadata-only RUN_STARTED, but it rejects a full verified start receipt; only start_verified_run() can append that receipt after bundle revalidation. RESULTS_RECORDED and successful RUN_COMPLETED likewise cannot be appended through the generic API. record_verified_results validates all inputs and inserts artifact events, result receipt and terminal completion in one SQLite transaction. A failed validation leaves the run active and creates no result/completion events.

A single immutable experiment manifest admits one execution in this increment. A repeat execution is registered as a new immutable experiment identity (including the declared seed/configuration and a new manifest timestamp/ID). Multi-run replication under one manifest is a later extension.

## 3. Run identity and execution-context hash

start-verified first requires exactly one existing BUNDLE_VERIFIED event and no previous run. It reruns bundle validation against the manifest, bundle file, verified intake run and current source directory. The newly validated bundle hash must equal the stored receipt.

The RUN_STARTED payload contains exactly:

- run_id: unique kebab-case execution identifier;
- runner and host_class: kebab-case non-sensitive identifiers;
- bundle_sha256 and manifest_sha256;
- execution_context_sha256;
- runtime environment and named random seeds copied from the immutable manifest;
- timezone-aware started_utc.

The execution-context digest is the canonical SHA-256 of the run ID, runner, host class, bundle and manifest hashes, runtime, seeds and start timestamp. The report must reproduce this exact context. A changed code commit/tree, Python/platform/package version or seed set requires a newly registered experiment.

## 4. Result report schema 1.0

The JSON object has exactly these top-level fields:

| Field | Contract |
|---|---|
| schema_version | 1.0 |
| experiment_id, run_id | Exact registered experiment and run identity |
| manifest_sha256, bundle_sha256, execution_context_sha256 | Exact immutable manifest, bundle and start receipt bindings |
| data_scope, protocol_sha256, dataset_manifest_sha256, split_manifest_sha256, split_audit_sha256 | Repeated provenance identity |
| preprocessing_sha256, config_sha256, statistical_analysis_plan_sha256 | Exact frozen analysis configuration |
| code_commit_sha, code_tree_sha, runtime, random_seeds | Exact code, runtime and seeds |
| started_utc, finished_utc | Timezone-aware timestamps; finish must be later than start |
| result_status | COMPLETE or COMPLETE_WITH_LIMITATIONS |
| endpoint_results | One result per frozen endpoint, no duplicate or undeclared IDs |
| artifacts | Non-empty file inventory with bytes verified at registration |
| limitations | Explicit run-level limitations |

Each endpoint object contains exactly:

~~~json
{
  "endpoint_id": "primary-endpoint-id",
  "status": "ESTIMATED",
  "value": 0.91,
  "unit": "dimensionless",
  "sample_size": 120,
  "method": "prespecified-analysis-method",
  "reference_standard_id": "frozen-reference-standard",
  "uncertainty": {
    "method": "prespecified-interval-method",
    "lower": 0.85,
    "upper": 0.96,
    "confidence_level": 0.95
  },
  "limitations": []
}
~~~

uncertainty may be null; otherwise the interval must be finite, ordered, have a confidence level strictly between zero and one, and contain the numeric endpoint value. Every endpoint must name the manifest's reference standard and provide a non-empty unit, method, non-negative integer sample size and limitations array.

Endpoint statuses:
- ESTIMATED: value exists, sample size is at least one, and endpoint-level limitations are empty.
- NOT_EVALUABLE: value is null, sample size is zero, and at least one explicit reason is recorded in endpoint limitations.

The endpoint inventory must exactly match the manifest. The primary endpoint must be ESTIMATED; otherwise no successful completion is possible. Secondary endpoints may be NOT_EVALUABLE, but the report must then be COMPLETE_WITH_LIMITATIONS and include run-level limitations. COMPLETE_WITH_LIMITATIONS is also required if the report or any endpoint contains limitations. A result with no limitations must declare COMPLETE.

Each artifact object contains exactly:

~~~json
{
  "artifact_id": "evaluation-output",
  "role": "evaluation-report",
  "path": "artifacts/metrics.json",
  "media_type": "application/json",
  "sha256": "64-lowercase-hex",
  "byte_size": 2048
}
~~~

Artifact paths are canonical relative paths under the declared run root. Absolute paths, Windows drives, traversal, empty/dot path components, symlinks, missing files, directories, report self-reference and paths outside the run root are rejected. The implementation recomputes the SHA-256 and byte size of every artifact. Artifact IDs must be unique; only hashes, role, media type and size are copied into SQLite, never PHI or local paths.

The report has an exact field allowlist. Sensitive metadata keys for direct identifiers, DICOM UIDs, accessions, secrets and local paths are rejected recursively. This key-based guard is not a de-identification process and cannot prove that arbitrary free text is free of identifying content; users must keep result values and descriptions non-identifying.

## 5. Result receipt and terminal state

RESULTS_RECORDED contains the run ID, result-report SHA-256, execution-context SHA-256, result status, exact endpoint inventory, primary endpoint, artifact count/IDs and canonical artifact-set hash. Each artifact also creates an ARTIFACT_RECORDED event with its digest, media type, byte size and role.

RUN_COMPLETED repeats run ID, report hash, result status, endpoint count, primary endpoint and completion timestamp. The registry verifier checks event order, hashes and consistency between RUN_STARTED, RESULTS_RECORDED and RUN_COMPLETED.

A result report is re-openable via verify-results. This separately re-hashes all result files and compares the recomputed evidence to the stored result and artifact receipts. experiment verify alone verifies the SQLite database and event chain; because artifact paths are deliberately not stored in SQLite, it cannot re-open result files without verify-results.

## 6. CLI

~~~powershell
oncoprecision experiment register-verified --manifest ".\experiments\study.manifest.json" --bundle ".\experiments\study.bundle.json" --intake-run-dir ".\runs\dataset-intake" --source-dir ".\data" --repo-root "."

oncoprecision experiment start-verified --manifest ".\experiments\study.manifest.json" --bundle ".\experiments\study.bundle.json" --intake-run-dir ".\runs\dataset-intake" --source-dir ".\data" --repo-root "." --run-id "study-v1-run-001" --runner "local-research-runner" --host-class "linux-x86-64"

# A pathway runner must create its output files and result-report.json.
oncoprecision experiment record-results --experiment-id "study-v1" --result-report ".\runs\study-v1-run-001\result-report.json" --run-root ".\runs\study-v1-run-001"

oncoprecision experiment verify-results --experiment-id "study-v1" --result-report ".\runs\study-v1-run-001\result-report.json" --run-root ".\runs\study-v1-run-001"

oncoprecision experiment verify --experiment-id "study-v1"
~~~

experiment start is retained as a legacy metadata-only event for compatibility; it cannot be used to register verified results. Successful completion is only available through record-results. experiment finish accepts RUN_FAILED or RUN_ABORTED, not RUN_COMPLETED.

## 7A. Executable synthetic adapter (MVP-0B.3)

The first concrete runner consumes a strictly allowlisted, hash-bound configuration for the dataset-intake/governance synthetic software pathway. It revalidates bundle and intake evidence, evaluates five bounded assertions (bundle/manifest, config/seeds, split audit, endpoint contract and intake source verification), and generates runner-summary.json plus a result-report 1.0 accepted by record_verified_results().

Run it end to end with:

~~~powershell
oncoprecision experiment run-pathway --manifest "./experiments/study.manifest.json" --bundle "./experiments/study.bundle.json" --intake-run-dir "./runs/dataset-intake" --source-dir "./data" --repo-root "." --run-id "study-v1-run-001" --host-class "windows-x86-64" --run-root "./runs/study-v1-run-001" --registry "./.oncoprecision/experiments.sqlite3"
~~~

The runner's endpoint values are fractions of deterministic software assertions, not biomedical performance metrics. A completed assertion failure is retained as an auditable result and makes the CLI return non-zero. Exact configuration schema, allowlist and limitations are specified in docs/research/PATHWAY_EXECUTION_ADAPTER_CONTRACT.md and ADR-0027.

## 7. Explicit limitations

- MVP-0B.3 supplies only the allowlisted deterministic synthetic dataset-intake/governance runner. No model-training/inference, ROI/BCQE/Detection, reader, image-quality or physical-acquisition runner is supplied.
- No endpoint value, reference label, scientific truth, clinical effectiveness, physical performance or generalization is independently adjudicated here.
- The only current tests are deterministic synthetic software fixtures; they do not constitute a clinical cohort or reference benchmark.
- Result files remain in the local run directory. SQLite records their hashes and metadata, not copies of the files. verify-results must be run when independent byte-level re-verification is required.
- The event hash chain and SHA-256 records are tamper-evident, not signatures, trusted timestamps or WORM storage. A privileged actor able to rewrite all local records and files can recompute hashes.
- Artifact key-name checks are not a full de-identification guarantee; raw identifiers, DICOM and PHI remain prohibited.
- Passing this contract is a software/provenance result only. OncoPrecision remains a research prototype, not a medical device and not for clinical use.


## 8. E0.16 — immutable run input snapshot

The integrated \`run-pathway\` flow now captures its inputs after plan preflight and before bundle registration/run start:

1. Create a new private run root and capture the referenced repository files, all verified intake-run files and the source-directory file inventory to \`run-root/input-snapshot/\`.
2. Store deduplicated bytes in \`blobs/<sha256>\` and a separate isolated \`workspace/{repository,intake,source}\`. The manifest is canonical and path-minimized; each input entry contains only \`input_id\`, \`scope\`, \`sha256\` and \`byte_size\`.
3. Re-read each source while copying and compare file identity/size/timestamps around the read. Reject symlinks, special files, copy drift, inventory ambiguity, excess file count or the configured total-byte limit.
4. Recompute the live input inventory immediately before registry admission/start. Any addition, deletion or byte change between capture and this gate aborts before \`RUN_STARTED\`.
5. Rebind the pathway adapter to the snapshot workspace. \`RUN_STARTED\` receives \`input_snapshot_sha256\`, and that value is part of \`execution_context_sha256\`. The adapter reads all bundle/config/split/intake/source files from the snapshot workspace rather than the original live directories.
6. Re-verify the snapshot before and after assertion execution and report writing. The result report repeats the snapshot SHA and includes \`input-snapshot/manifest.json\` as a verified result artifact.
7. Both \`record-results\` and \`verify-results\` independently re-hash the snapshot manifest, every content-addressed blob, every workspace file and the full inventory before recording or confirming result evidence.

The default capture limit is 2 GiB; use \`--snapshot-max-bytes\` to define another positive byte limit. A limit or validation failure before \`RUN_STARTED\` leaves no started run event. A failure after the start is closed by the existing sanitized \`RUN_FAILED\` control.

The snapshot is a local immutable-by-convention copy, not an atomic filesystem-wide snapshot. Per-file double-read and metadata checks detect observed mutation during capture; the pre-start live inventory comparison catches drift that persists until admission. A transient change that occurs and is restored before the comparison cannot be ruled out without filesystem-level locking or storage snapshots. The local blob/workspace is not WORM or signed, and a privileged actor can rewrite it and recompute hashes. Keep the run root private and never commit datasets, DICOM, PHI, restricted weights or secrets.

Only the synthetic dataset-intake/governance runner consumes this snapshot in this increment. The snapshot infrastructure does not turn the current software assertions into mammography performance, scientific, clinical, diagnostic or physical evidence.
