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
