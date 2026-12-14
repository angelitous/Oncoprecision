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

The integrated `run-pathway` flow now captures its inputs after plan preflight and before bundle registration/run start:

1. Create a new private run root and capture the referenced repository files, all verified intake-run files and the source-directory file inventory to `run-root/input-snapshot/`.
2. Store deduplicated bytes in `blobs/<sha256>` and a separate isolated `workspace/{repository,intake,source}`. The manifest is canonical and path-minimized; each input entry contains only `input_id`, `scope`, `sha256` and `byte_size`.
3. Re-read each source while copying and compare file identity/size/timestamps around the read. Reject symlinks, special files, copy drift, inventory ambiguity, excess file count or the configured total-byte limit.
4. Recompute the live input inventory immediately before registry admission/start. Any addition, deletion or byte change between capture and this gate aborts before `RUN_STARTED`.
5. Rebind the pathway adapter to the snapshot workspace. `RUN_STARTED` receives `input_snapshot_sha256`, and that value is part of `execution_context_sha256`. The adapter reads all bundle/config/split/intake/source files from the snapshot workspace rather than the original live directories.
6. Re-verify the snapshot before and after assertion execution and report writing. The result report repeats the snapshot SHA and includes `input-snapshot/manifest.json` as a verified result artifact.
7. Both `record-results` and `verify-results` independently re-hash the snapshot manifest, every content-addressed blob, every workspace file and the full inventory before recording or confirming result evidence.

The default capture limit is 2 GiB; use `--snapshot-max-bytes` to define another positive byte limit. A limit or validation failure before `RUN_STARTED` leaves no started run event. A failure after the start is closed by the existing sanitized `RUN_FAILED` control.

The snapshot is a local immutable-by-convention copy, not an atomic filesystem-wide snapshot. Per-file double-read and metadata checks detect observed mutation during capture; the pre-start live inventory comparison catches drift that persists until admission. A transient change that occurs and is restored before the comparison cannot be ruled out without filesystem-level locking or storage snapshots. The local blob/workspace is not WORM or signed, and a privileged actor can rewrite it and recompute hashes. Keep the run root private and never commit datasets, DICOM, PHI, restricted weights or secrets.

Only the synthetic dataset-intake/governance runner consumes this snapshot in this increment. The snapshot infrastructure does not turn the current software assertions into mammography performance, scientific, clinical, diagnostic or physical evidence.


## 9. E0.17 — execution provenance and snapshot assurance

The production CLI `experiment run-pathway` now requires an administrator-enrolled Ed25519 executor key and emits a detached execution attestation. The E0.16 snapshot remains the mandatory byte source for this signed CLI path.

### Key lifecycle and trust policy

Create a key pair outside the repository, source, intake and run-root trees:

```bash
oncoprecision experiment generate-executor-key \
  --private-key ~/.local/share/oncoprecision/executor-private.pem \
  --public-key ~/.local/share/oncoprecision/executor-public.pem \
  --passphrase-env ONCOPRECISION_SIGNING_KEY_PASSPHRASE
```

Enroll the public key into an administrator-managed trust store. The executor ID is a declared operational identity, not a hostname-derived claim. Restrict each key to the exact runner IDs it may sign:

```bash
oncoprecision experiment trust-executor-key \
  --public-key ~/.local/share/oncoprecision/executor-public.pem \
  --trust-store ~/.local/share/oncoprecision/provenance-trust-store.json \
  --executor-id research-host-01 \
  --allowed-runner synthetic-contract-assertions-v1
```

The trust store records the key fingerprint, executor ID, Ed25519 public key, status, validity interval and runner allowlist. Duplicate keys are rejected. Keys can be revoked with `experiment revoke-executor-key --trust-store ... --key-id ...`. Revocation is evaluated against the current trust store during result registration and later evidence verification.

### Signed execution sequence

1. Preflight the bundle and create the E0.16 input snapshot. The signing key and trust store must be external to all snapshot-captured roots; the CLI rejects keys/policy files inside the repository, source, intake or run-root trees.
2. Load the private key only after checking the matching public-key fingerprint against the administrator-managed trust store, executor ID, runner allowlist, validity interval and POSIX owner-only file permissions. A passphrase is read from the named environment variable, not argv.
3. Copy the exact trust-store bytes to `run-root/provenance-trust-store.json`. Its SHA-256 is bound into the run-start execution context and the copied public policy is included in the final report as a hashed artifact.
4. Append `RUN_STARTED` with `executor_id`, `executor_key_id`, `trust_store_sha256` and a 256-bit random `provenance_nonce`. These fields are part of `execution_context_sha256`.
5. Execute only from the E0.16 snapshot workspace. Build a canonical attestation statement binding the manifest/bundle hashes, snapshot hash, execution-context hash, exact `RUN_STARTED` event hash, executor/key identity, nonce, runner/version, host class, runtime/seeds, start/finish/attestation timestamps, canonical report-payload hash and output-artifact-set hash.
6. Sign the canonical statement with Ed25519 and write the detached `run-root/execution-attestation.json`. The final report records the trust-store and attestation artifacts. The signature covers the report payload before the detached attestation's own artifact record is appended, preventing a circular hash.
7. `record-results` verifies the report, snapshot and files, then checks the detached signature against both the captured historical trust policy and the current administrator-managed trust store. It rejects revoked/untrusted keys, executor/runner policy mismatch, altered report payloads, altered artifact sets or a changed start-event binding before appending result events.
8. `verify-results` repeats cryptographic verification using the current trust store. This means a later key revocation causes subsequent verification to fail, even though the historical attestation bytes remain unchanged.

A signed execution uses:

```bash
oncoprecision experiment run-pathway ... \
  --executor-id research-host-01 \
  --signing-key ~/.local/share/oncoprecision/executor-private.pem \
  --signing-key-passphrase-env ONCOPRECISION_SIGNING_KEY_PASSPHRASE \
  --trust-store ~/.local/share/oncoprecision/provenance-trust-store.json
```

For later verification, supply the current trust store:

```bash
oncoprecision experiment verify-results ... \
  --trust-store ~/.local/share/oncoprecision/provenance-trust-store.json
```

### Threat model and limits

The private key must be stored and backed up outside captured trees. POSIX permissions are checked for owner-only access; this increment can use a passphrase-protected PEM, but it does not integrate TPM, HSM, OS keychain, remote signer, cloud KMS or hardware attestation. A compromised executor with access to the private key can sign false claims.

The trust store is a public-key trust anchor supplied separately by the verifier and must be protected/provisioned independently. It must be outside the run root and, on POSIX, must not be group/world writable. The run copy preserves the policy used at execution but cannot substitute for the current external trust anchor. If a local privileged actor can replace the external trust store, registry database and all run files, local verification cannot provide a remote trust boundary. The event chain is not WORM.

The attestation timestamps are local wall-clock values. There is no trusted timestamp authority, clock attestation, remote transparency log, external witness or immutable remote archive. The signature verifies the signed statement and its declared provenance; it does not establish that the software was uncompromised, that the named executor corresponds to a particular physical machine, that inputs were ethically authorized, or that scientific results are true.

Only the existing synthetic governance runner is enabled. E0.17 does not implement a mammography model, ROI/BCQE, detection, malignancy, MTF/NPS/DQE, physical QA or clinical validation.



## E0.18 — multi-run campaign and recovery contract

E0.17 retains one run per individual registry. To execute multiple repetitions without weakening that invariant, E0.18 introduces a parent campaign ledger and one isolated E0.17 registry/run root per attempt. The campaign is created only from a verified bundle whose registry contains exactly the BUNDLE_VERIFIED receipt and no prior run. Its canonical plan freezes the manifest digest, bundle digest, synthetic runner allowlist, seed policy and maximum replicate/attempt counts.

The attempt identity is distinct from the logical replicate identity:

- `replicate_id` identifies the requested repetition slot.
- `attempt_id` identifies one try at that slot.
- `run_id` identifies the immutable E0.17 run and its dedicated files/database.
- `idempotency_key` is derived from campaign, replicate, attempt ordinal and run ID. A previously used run ID cannot start again.

A campaign may run different replicate slots independently. A retry of the same slot is accepted only after a terminal failed attempt and an explicit `RETRY_AUTHORIZED` event containing the previous attempt, next ordinal, reason code and authorizing role. Attempt and replicate limits are validated and enforced by the campaign state machine; failed run files and event chains remain unchanged.

The campaign ledger has its own append-only SQLite hash chain. Each event append validates the resulting complete campaign state before commit and checks the event-chain head again inside a write transaction. The verifier independently checks the plan hash, contiguous sequence, previous-event hash, event hash, attempt identities, idempotency key, retry authorization and per-attempt registry links. Signed completion verification additionally reopens the report and artifacts against the current external E0.17 trust store.

**Crash-recovery semantics:** recovery never restarts a process or reuses a run root. A missing/empty per-attempt registry or a registry containing only BUNDLE_VERIFIED can be closed as pre-start failure. If RUN_STARTED exists but its campaign receipt was not committed, recovery imports the exact start-event hash and signed identity from the per-attempt registry. An already completed/failed/aborted run is reconciled from its terminal event. A started run with no terminal event remains unresolved until an operator explicitly confirms the executor process has stopped; only then can the controller append RUN_FAILED and permit a separately authorized retry. A completed signed run is reconciled only after current-trust-store result verification.

Current limits: only the deterministic synthetic dataset-intake/governance runner is enabled; the seed policy is fixed to the immutable manifest and the adapter declares no stochastic operations. These execution repetitions do not establish independent statistical replicates. Per-attempt and campaign databases remain local, non-WORM storage. The E0.16 snapshot is still stable per file rather than filesystem-wide atomic. No mammography model, scientific endpoint, cohort, physical QA, trusted timestamp, remote transparency log or hardware-backed execution attestation is added.



A completed campaign can return `PASS` only when the **current external administrator trust store** is supplied and all per-attempt signed reports/artifacts are reverified against it, including executor revocation. Omitting `--trust-store` is not an integrity failure, but returns `EVIDENCE_VERIFICATION_REQUIRED` and a per-attempt list of missing trust-store checks; the CLI exits non-zero. This keeps a hash-chain-only review distinct from a full signed-evidence verification.


## 11. Task training result adapter (MVP-0B.3)

A completed pathway trainer may use oncoprecision experiment record-training-result to translate its run manifest into this standard result-report contract. The adapter's endpoint IDs, reference-standard statements, metric JSON paths, denominators, units, methods, uncertainty paths and artifact roles are read from the exact config bytes bound by the immutable ExperimentManifest. It rejects endpoint inventory drift, metric substitution, mismatched runtime/seeds/configuration, mismatched code/dataset/split/protocol hashes, and changed artifact bytes.

This adapter is a bridge into the existing registry, not a second experiment store. It obtains the active BUNDLE_VERIFIED/RUN_STARTED receipts from the verified registry, invokes record_verified_results(), then invokes verify_result_evidence(). Each task must still use its own frozen endpoint contract. Synthetic tests establish software integration only; they do not establish scientific performance.
