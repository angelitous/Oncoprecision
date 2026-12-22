# Mammo-MX remote BCQE operator command

**Installed command:** oncoprecision-mammo-mx-remote-bcqe

**Status:** supervised operator surface for an already audited and preregistered exploratory BCQE campaign. It is not a clinical inference endpoint or permission to train on a new dataset.

## Default mode: non-destructive network preflight

Run the command without --execute-bcqe:

    oncoprecision-mammo-mx-remote-bcqe --timeout-seconds 45 --report-json "D:\OncoPrecision\runs\mammo-mx-bcqe-preflight.json"

The default mode validates the pinned Zenodo record and Metadata.csv, then performs one-byte HTTP Range probes against all thirteen pinned cohort archive endpoints. It reports whether the source supports the required 206 responses and captures sanitized release/endpoint integrity data.

It does not download complete ZIP archives, read ZIP central directories, index member paths, request DICOM bytes, create the bounded image cache, run AIME, create an experiment or start training. It is safe to run before the image-execution gates are admitted.

## Explicit cohort execution

Only add --execute-bcqe after the remote audit has already completed and the experiment is preregistered. The command requires:
1. An external DatasetRecord for Mammo-MX with ACCEPTED admission and PASS academic research-use gate.
2. The protected identity-key file and the same key-version identifier used for the remote audit.
3. The existing remote HMAC catalog, bounded cache root, append-only audit journal and completed audit output directory from that same audited release/key/config.
4. The frozen patient-level split manifest.
5. An already active and verified Experiment Registry run created through the canonical start-verified workflow.
6. The experiment bundle and frozen/preregistered protocol snapshot referenced by that Registry manifest.
7. The repository checkout root whose actual Git commit/tree matches the immutable ExperimentManifest.

The execution option names are:

    --execute-bcqe
    --repository-root
    --dataset-record
    --identity-key-file
    --identity-key-version
    --catalog-db
    --cache-root
    --cache-max-bytes
    --journal-db
    --audit-output-dir
    --frozen-split-manifest
    --experiment-registry-db
    --experiment-id
    --run-root
    --bundle-path
    --protocol-snapshot
    --trust-store-path (optional)

Example (replace all paths and IDs with the approved artifacts already on disk):

    oncoprecision-mammo-mx-remote-bcqe --execute-bcqe --repository-root "C:\OncoPrecision" --dataset-record "D:\OncoPrecision\governance\mammo-mx-dataset-record.json" --identity-key-file "D:\OncoPrecision\secrets\mammo-mx-identity.key" --identity-key-version "mammo-mx-identity-v1" --catalog-db "D:\OncoPrecision\state\mammo-mx-remote-catalog.sqlite3" --cache-root "D:\OncoPrecision\cache\mammo-mx" --cache-max-bytes 2147483648 --journal-db "D:\OncoPrecision\state\mammo-mx-audit-journal.sqlite3" --audit-output-dir "D:\OncoPrecision\runs\mammo-mx-audit" --frozen-split-manifest "D:\OncoPrecision\governance\frozen-patient-split.json" --experiment-registry-db "D:\OncoPrecision\state\experiments.sqlite3" --experiment-id "<EXISTING_EXPERIMENT_ID>" --run-root "D:\OncoPrecision\runs\<EXISTING_ACTIVE_RUN>" --bundle-path "research/bundles/mammo-mx-bcqe.bundle" --protocol-snapshot "research/protocols/mammo-mx-bcqe-protocol.json" --report-json "D:\OncoPrecision\runs\mammo-mx-bcqe-report.json"

The values in angle brackets are supplied by the operator from the verified Registry and split receipts, not defaults. The command computes the SHA-256 of the exact frozen split bytes and binds them to the active Registry run; there is no independent split hash argument.

## Execution and safety behavior

The explicit execution path first completes the metadata/13-endpoint Range preflight. It then validates the DatasetRecord, identity key, source catalog/journal, frozen split, bundle, protocol, active Registry run and Git provenance before requesting image members.

It calls the existing run_remote_bcqe_fcm_from_audit implementation. It does not implement a second DataLoader, cache, scientific engine, artifact writer or Registry. Metadata.csv is staged only in a short-lived protected temporary directory for the duration of the runner and removed afterward. DICOM retrieval stays member-selective over HTTP Range and inside the existing bounded cache/lease system. There is no full-ZIP fallback.

The downstream BCQE execution context exposes TRAIN and VALIDATION only. TEST remains sealed and the report states test_pixel_access=NOT_ACCESSED. B0/B1 outputs are exploratory unsupervised composition representations; they are not tissue labels, pathology, diagnostic truth, malignancy inference or clinical validation.

If execution is interrupted after durable work may have started, reuse the same audit catalog, journal, cache and already active Experiment Registry run. Do not create a second experiment/run to resume.

## Exit states and evidence

- Exit code 0: the preflight passed, or an explicit execution returned a non-blocked completion report from the canonical runner.
- Exit code 2: preflight or execution was blocked. Read the sanitized reason_code and resume from the same durable journal/Registry state only as directed.
- --report-json writes a sanitized operator report outside the repository.
- Synthetic tests cover default preflight, missing execution arguments, failed Range preflight, reuse of Registry/audit receipts, ephemeral Metadata.csv handling and report-path policy.

No live 13-endpoint operator-network probe, real DICOM retrieval, real FCM campaign, cohort-scale benchmark, external reader/clinical validation or institutional authorization is claimed. The local supervisor still needs a governed pathway adapter to schedule this command and recover interruptions without creating a second Registry run.

Decision record: docs/decisions/ADR-0043-remote-mammo-mx-bcqe-operator-entrypoint.md.
