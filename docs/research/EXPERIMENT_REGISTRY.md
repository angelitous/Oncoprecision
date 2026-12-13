# Experiment Registry — immutable manifests and run evidence

## Rationale

A protocol defines what will be tested; an experiment manifest defines the exact immutable instance of protocol, data, partitions, code, configuration and environment. A change to dataset, split, preprocessing, hyperparameters, model code, endpoint or statistical plan creates a new experiment identity.

## Manifest contract

Every experiment binds pathway/protocol IDs, frozen/preregistered status and protocol SHA-256; dataset ID/version and manifest SHA; split manifest and split-audit SHA plus split strategy/unit; preprocessing/config SHA; full Git commit/tree SHA; Python/platform/package versions and named seeds; endpoint IDs and primary endpoint; reference-standard ID; statistical-plan SHA; data scope and timezone-aware creation timestamp.

Research cohorts require PATIENT grouping. Phantom measurements require INDEPENDENT_ACQUISITION_BLOCK. Synthetic fixtures use TEST_CASE. These units cannot be interchanged.

Strict manifests exclude DICOM, pixels, patient identifiers, original UIDs, absolute data paths, HMAC keys and model weights. The registry stores only metadata/hashes for large artifacts.

## Local append-only registry

SQLite defaults to .oncoprecision/experiments.sqlite3 and is ignored by Git. It enables WAL, FULL synchronous commits and foreign keys; triggers reject UPDATE/DELETE to manifest/event rows. Re-registering identical ID/hash is idempotent; redefining an ID with different content is rejected.

A runnable experiment begins with a `BUNDLE_VERIFIED` receipt inserted only by `register_verified()` after it reruns the complete bundle validator. `RUN_STARTED` is permitted only as the next event. Artifact hashes and protocol deviations are appended; one terminal event ends a run. Each event stores sequence, previous hash and canonical SHA-256. Verification checks SQLite integrity, manifest hashes, sequence, verified-bundle receipt and event chain. Metadata-only `register()` remains for library compatibility but cannot start a run and does not verify as PASS.

## Protocol deviations

Each deviation cites the frozen protocol hash, affected endpoint, severity, rationale, recorder and reviewer. Unapproved deviations remain visible. A primary endpoint change is not a deviation; it requires a new protocol version and experiment manifest.

## Commands

    oncoprecision research validate-catalog
    oncoprecision research retrieve-source --url https://pubmed.ncbi.nlm.nih.gov/42813998/ --output-json .oncoprecision/source-metadata.json
    oncoprecision research freeze-protocol --protocol docs/research/pathways/roi-anatomy/PROTOCOL.json --source-commit <full-git-sha> --rationale "..." --approver-role "Principal investigator"
    oncoprecision experiment register --manifest experiments/roi-baseline.manifest.json
    oncoprecision experiment start --experiment-id roi-baseline-v1 --runner local
    oncoprecision experiment verify

PREREGISTERED requires a supplied external registration DOI/URL; FROZEN creates a local content-locked snapshot. Freeze receipt is currently unsigned.

## Immutability and security boundary

SQLite triggers plus a hash chain provide application-level immutability and tamper evidence, not WORM. A privileged user able to rewrite the database/schema can also rebuild events. Trusted signatures, timestamps, WORM storage and multi-user authorization remain future controls. The database must stay local; never commit patient data, images, weights or identifiers.
