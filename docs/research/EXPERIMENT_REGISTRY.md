# Experiment Registry — immutable manifests and run evidence

## Rationale

A protocol defines what will be tested; an experiment manifest defines the exact immutable instance of protocol, data, partitions, code, configuration and environment. A change to dataset, split, preprocessing, hyperparameters, model code, endpoint or statistical plan creates a new experiment identity.

## Manifest contract

Every experiment binds pathway/protocol IDs, frozen/preregistered status and protocol SHA-256; dataset ID/version and manifest SHA; split manifest and split-audit SHA plus split strategy/unit; preprocessing/config SHA; full Git commit/tree SHA; Python/platform/package versions and named seeds; endpoint IDs and primary endpoint; reference-standard ID; statistical-plan SHA; data scope and timezone-aware creation timestamp.

Research cohorts require PATIENT grouping. Phantom measurements require INDEPENDENT_ACQUISITION_BLOCK. Synthetic fixtures use TEST_CASE. These units cannot be interchanged.

Strict manifests exclude DICOM, pixels, patient identifiers, original UIDs, absolute data paths, HMAC keys and model weights. The registry stores only metadata/hashes for large artifacts.

## Local append-only registry

SQLite defaults to .oncoprecision/experiments.sqlite3 and is ignored by Git. It enables WAL, FULL synchronous commits and foreign keys; triggers reject UPDATE/DELETE to manifest/event rows. Re-registering identical ID/hash is idempotent; redefining an ID with different content is rejected.

A runnable experiment begins with a `BUNDLE_VERIFIED` receipt inserted only by `register_verified()` after it reruns the complete bundle validator. The `start-verified` operation reopens the same bundle before execution, compares its hash to the receipt and records a deterministic execution-context hash over run ID, runner, host class, bundle/manifest, runtime, seeds and start time.

The result engine requires an exact report for every frozen endpoint, binds each to the manifest's reference-standard ID, requires the primary endpoint to be evaluable, records explicit uncertainty/limitations and recomputes every artifact's SHA-256 and byte size. Only `record_verified_results()` can atomically append result-artifact events, `RESULTS_RECORDED` and successful `RUN_COMPLETED`. The generic event API cannot forge result evidence or successful completion. A failed result check leaves the run active. One experiment manifest admits one execution in MVP-0B.2; a repeat run uses a new experiment identity.

`verify-results` reopens the stored report and files to detect post-registration drift. `experiment verify` checks the SQLite state machine/hash chain but cannot re-open external files because paths are deliberately not stored in the registry. Metadata-only `register()` and legacy `RUN_STARTED` remain for library compatibility but cannot be used to register result evidence or successful completion.

## Protocol deviations

Each deviation cites the frozen protocol hash, affected endpoint, severity, rationale, recorder and reviewer. Unapproved deviations remain visible. A primary endpoint change is not a deviation; it requires a new protocol version and experiment manifest.

## Commands

    oncoprecision research validate-catalog
    oncoprecision research retrieve-source --url https://pubmed.ncbi.nlm.nih.gov/42813998/ --output-json .oncoprecision/source-metadata.json
    oncoprecision research freeze-protocol --protocol docs/research/pathways/roi-anatomy/PROTOCOL.json --source-commit <full-git-sha> --rationale "..." --approver-role "Principal investigator"
    oncoprecision experiment register-verified --manifest experiments/roi-baseline.manifest.json --bundle experiments/roi-baseline.bundle.json --intake-run-dir runs/dataset-intake --source-dir data --repo-root .
    oncoprecision experiment start-verified --manifest experiments/roi-baseline.manifest.json --bundle experiments/roi-baseline.bundle.json --intake-run-dir runs/dataset-intake --source-dir data --repo-root . --run-id roi-baseline-run-001 --runner local-research-runner --host-class linux-x86-64
    oncoprecision experiment record-results --experiment-id roi-baseline-v1 --result-report runs/roi-baseline-run-001/result-report.json --run-root runs/roi-baseline-run-001
    oncoprecision experiment verify-results --experiment-id roi-baseline-v1 --result-report runs/roi-baseline-run-001/result-report.json --run-root runs/roi-baseline-run-001
    oncoprecision experiment verify --experiment-id roi-baseline-v1

The initial deterministic synthetic pathway adapter can execute and register one end-to-end software-contract run:

    oncoprecision experiment run-pathway --manifest experiments/study.manifest.json --bundle experiments/study.bundle.json --intake-run-dir runs/dataset-intake --source-dir data --repo-root . --run-id study-v1-run-001 --host-class windows-x86-64 --run-root runs/study-v1-run-001 --registry .oncoprecision/experiments.sqlite3

The runner ID and assertion inventory are read from the hash-bound config; arbitrary module imports and shell commands are rejected. It supports only the synthetic dataset-intake/governance pathway and reports deterministic assertion fractions, not biomedical metrics. See docs/research/PATHWAY_EXECUTION_ADAPTER_CONTRACT.md and ADR-0027.

PREREGISTERED requires a supplied external registration DOI/URL; FROZEN creates a local content-locked snapshot. Freeze receipt is currently unsigned.

The strict result-report fields, endpoint states, artifact path rules, CLI sequence and evidence limitations are specified in `docs/research/EXPERIMENT_EXECUTION_CONTRACT.md` and ADR-0026. The current slice validates reports supplied by a pathway-specific runner; it does not implement a model-training, inference, annotation or physical-measurement runner. Synthetic software fixture tests are not a scientific benchmark.

## Immutability and security boundary

SQLite triggers plus a hash chain provide application-level immutability and tamper evidence, not WORM. A privileged user able to rewrite the database/schema can also rebuild events. Trusted signatures, timestamps, WORM storage and multi-user authorization remain future controls. The database must stay local; never commit patient data, images, weights or identifiers.


## Immutable run input snapshots (E0.16)

The integrated `experiment run-pathway` captures its verified inputs under `run-root/input-snapshot/` before `RUN_STARTED`. The capture includes every file referenced by the experiment bundle, every file in the verified intake-run directory, and every file in the declared source directory. Symlinks and non-regular files are rejected. A configurable total-byte cap prevents an unbounded copy; the default is 2 GiB.

The snapshot contains:
- `blobs/<sha256>`: deduplicated content-addressed copies of the captured bytes;
- `workspace/repository`, `workspace/intake` and `workspace/source`: isolated copies preserving relative layout for existing validators and runners;
- `manifest.json`: a canonical, path-minimized inventory with opaque input IDs, scope, SHA-256 and byte size, plus capture timestamps and aggregate counts. Original file paths are not stored in this manifest or in SQLite.

Each source file is read twice while its file identity, size and timestamps are checked. The capture is then independently compared against the live repository/intake/source inventories before admission. The runner plan is rebound to the snapshot workspace; it does not consume the live inputs. `RUN_STARTED` carries `input_snapshot_sha256`, and that value is included in the execution-context hash. The result report repeats the snapshot hash and includes `input-snapshot/manifest.json` as a separately hashed result artifact.

Both `record-results` and `verify-results` re-open the snapshot and verify the manifest digest, all content-addressed blobs, all workspace bytes and the complete file inventory before accepting/re-verifying the report. The snapshot is therefore bound at capture, run start, result registration and later evidence reverification.

`run-pathway` supports `--snapshot-max-bytes` (default 2 GiB). The snapshot is a local run artifact and must remain private; do not commit run roots or source data.

**Limits:** the capture is stable per file, not a filesystem-wide atomic snapshot; a concurrent directory mutation can cause the inventory to represent files captured over an interval, but it will be rejected if still present at the pre-start inventory comparison. Local hashes and read-only permissions are not signatures, WORM, trusted timestamps or protection against privileged rewriting. The snapshot manifest is path-minimized while the local workspace necessarily retains relative filenames. This engineering control is tested with synthetic fixtures only and does not validate a scientific endpoint.


## Signed execution provenance (E0.17)

The integrated `experiment run-pathway` CLI now requires a trusted Ed25519 executor key for every new production CLI run. The start event binds an operator-declared executor ID, public-key SHA-256 fingerprint, exact public trust-store SHA-256 and random nonce into the canonical execution-context hash. The private key must remain outside every E0.16 snapshot-captured root; the CLI rejects key/trust-store files located inside the repository, source, intake or run directory.

`run-root/provenance-trust-store.json` preserves the exact public trust policy used at start. `run-root/execution-attestation.json` is a detached signature over a canonical statement binding the start-event hash, experiment manifest, bundle, E0.16 input snapshot, execution context, executor/key identity, runner/version, runtime/seeds, timing fields, result-report payload and output artifact set. The final report records both files as byte-hashed artifacts. The attestation signs the report payload with its own artifact record excluded, avoiding a hash cycle.

The public trust store is administrator-managed and supports executor IDs, explicit runner allowlists, key validity intervals and revocation. `generate-executor-key`, `trust-executor-key` and `revoke-executor-key` manage the local key lifecycle. Optional passphrases are obtained from environment variables; they are never supplied as command-line values. POSIX private-key files must be owner-only.

`record-results` and `verify-results` require the current trust store for attested runs, verify the captured and current trust policies, reject revoked/untrusted keys and compare the detached signature to the current report/artifact bytes and exact RUN_STARTED event hash. This is more than a local digest check: it establishes that the signing key was enrolled for the declared executor/runner under the supplied administrator trust anchor.

**Threat-model limits:** executor IDs are operator-declared; key possession does not attest a physical machine, secure boot or clean runtime. The trust store itself is an externally supplied trust anchor and must be provisioned/protected independently. It must not be group/world writable on POSIX, and verification rejects a trust-store path inside the run root. Local root/administrator access can still rewrite the trust store, SQLite database and local run artifacts. No TPM/HSM/KMS/OS keychain, TSA/trusted clock, remote transparency log, external witness or WORM storage is integrated. Attestation time is local wall clock. The signature authenticates the statement bytes, not the scientific truth or clinical validity of any endpoint. Direct-library E0.16 snapshot execution remains supported for compatibility; the integrated CLI requires E0.17 signed provenance.



## E0.18 — replication campaigns and per-attempt registries

The single-run-per-database contract remains intact. E0.18 does not append a second RUN_STARTED to an E0.17 registry and does not alter historical manifests or result receipts. Instead, a campaign ledger groups independent per-attempt registries under one immutable experiment identity and one verified bundle digest:

- The campaign plan freezes the manifest SHA-256, bundle SHA-256, runner ID, seed-policy digest and bounded replicate/attempt limits.
- Each attempt receives an opaque run ID, `attempt_id`, registry database, run root, report location and deterministic idempotency key. A repeated run ID is returned as already reserved and is never re-executed.
- Each per-attempt database is a normal E0.17 registry: it must independently revalidate the bundle, capture an E0.16 input snapshot, create a signed RUN_STARTED record, attest execution, validate report/artifact bytes, and close with a verified result receipt.
- The campaign ledger appends `ATTEMPT_RESERVED`, `ATTEMPT_STARTED`, `ATTEMPT_COMPLETED`, `ATTEMPT_FAILED` and `RETRY_AUTHORIZED` receipts. A hash-chain verifier cross-links the campaign receipts to each corresponding per-attempt event chain.
- A retry requires a terminal failed attempt, a reason code, a role string and remaining attempt budget. The role is operator-declared metadata: institutional identity authentication, RBAC enforcement and independent/multi-party approval are not part of this local CLI increment. No failed attempt or artifact is overwritten; the retry uses a new run ID and a separate registry/run root.
- Recovery reconciles an existing registry. A reserved attempt with no RUN_STARTED can be recorded as pre-start failure. Existing RUN_COMPLETED and RUN_FAILED/RUN_ABORTED terminal events can be reconciled. A RUN_STARTED record with no terminal event is left open until the operator explicitly confirms that the executor process has stopped; completed-run reconciliation additionally needs the current trust store to reverify signed result files.

### CLI outline

Create a campaign only from a verified, not-yet-started bundle registry. The campaign directory must be a dedicated path outside the repository root, source directory and intake-run directory; the CLI rejects overlap or symlinked paths:

```bash
oncoprecision experiment create-replication-campaign \\
  --manifest experiments/manifest.json --bundle experiments/bundle.json \\
  --intake-run-dir data/intake-run --source-dir data/source --repo-root . \\
  --campaign-dir /srv/oncoprecision-campaigns/detection-v1 \\
  --max-replicates 3 --max-attempts-per-replicate 2
```

Execute one preregistered replicate using the campaign's isolated registry and run root:

```bash
oncoprecision experiment run-pathway ... \\
  --run-id detection-v1-replicate-001-attempt-01 \\
  --campaign-dir /srv/oncoprecision-campaigns/detection-v1 --replicate-index 1 \\
  --executor-id research-host-01 --signing-key /secure/keys/executor-private.pem \\
  --trust-store /secure/policy/provenance-trust-store.json
```

Authorize a new attempt only after the prior attempt has failed, then run it with a new `--run-id`. Reconcile a crashed attempt with `experiment recover-replication-attempt --campaign-dir ... --attempt-id ...`; active started executions additionally require `--confirm-executor-stopped`. When reconciling an already completed signed attempt, pass `--trust-store`. Verify the campaign and all attempt registries with `experiment verify-replication-campaign --campaign-dir ... --trust-store ...`.

**Interpretation:** the campaign currently supports only the deterministic synthetic governance runner and fixes seeds to the immutable manifest. Its repetitions validate software-contract reproducibility and ledger/recovery mechanics; they do not create stochastic independence or model-level statistical replication. A campaign PASS is therefore not a scientific, diagnostic, clinical or physical performance claim.



A completed campaign can return `PASS` only when the **current external administrator trust store** is supplied and all per-attempt signed reports/artifacts are reverified against it, including executor revocation. Omitting `--trust-store` is not an integrity failure, but returns `EVIDENCE_VERIFICATION_REQUIRED` and a per-attempt list of missing trust-store checks; the CLI exits non-zero. This keeps a hash-chain-only review distinct from a full signed-evidence verification.


## Task-specific training result ingestion

Use the MVP-0B.3 adapter after a pathway trainer has completed and the immutable experiment has an active verified RUN_STARTED event. It reads metric bindings from the bundle's hash-bound config and calls the registry's verified result lifecycle. Do not use CLI-provided metric values or endpoint names. See docs/research/EXPERIMENT_TRAINING_RESULT_ADAPTER.md for the exact mapping contract and CLI.
