# Mammo-MX remote BCQE operator command

**Canonical installed command:** `oncoprecision-mammo-mx-remote-bcqe`

**Short alias:** `oncoprecision-mammo-mx-bcqe`

**Repository shim:** `scripts/research/run_mammo_mx_remote_bcqe.py`

This command delegates to the existing remote audit, AIME, BCQE, bounded-cache and Experiment Registry owners. It is not a clinical inference endpoint and does not grant permission to admit or train on a new dataset.

## 1. Default mode: network capability preflight only

Run without `--execute-bcqe`:

```powershell
oncoprecision-mammo-mx-remote-bcqe --timeout-seconds 45 --report-json "D:\OncoPrecision\reports\mammo-mx-bcqe-preflight.json"
```

The default mode validates the pinned Zenodo release and Metadata.csv, then performs one-byte HTTP Range probes for all thirteen pinned cohort ZIP endpoints. It requires HTTP 206 and exact Content-Range semantics.

It does not read ZIP central directories, index member names, request DICOM bytes, build a patient split, access AIME pixels, create an experiment or start a model. No complete ZIP is downloaded.

## 2. Explicit cohort execution

Use `--execute-bcqe` only after the remote source audit has completed and the experiment has been preregistered. The command requires existing governance and run artifacts:

1. A Mammo-MX DatasetRecord with ACCEPTED admission and PASS academic research-use gate.
2. The protected identity-key file and the exact key-version used by the audit/catalog.
3. The existing HMAC catalog, bounded cache root, append-only audit journal and completed audit output from the same release/key/config.
4. The frozen patient-level split manifest.
5. The existing Experiment Registry database, experiment ID and already active verified run.
6. The exact bundle and frozen protocol snapshot referenced by that run.
7. The repository checkout whose actual Git commit and tree match the immutable Experiment Manifest.

All persistent data paths must be outside the Git checkout. The command refuses to create a DatasetRecord, generate a split, register an experiment or start a new Registry run.

Example shape; replace all paths and IDs with the exact locally approved artifacts:

```powershell
oncoprecision-mammo-mx-remote-bcqe `
  --execute-bcqe `
  --repository-root "C:\OncoPrecision" `
  --dataset-record "D:\OncoPrecision\governance\mammo-mx-dataset-record.json" `
  --identity-key-file "D:\OncoPrecision\secrets\mammo-mx-identity.key" `
  --identity-key-version "mammo-mx-identity-v1" `
  --catalog-db "D:\OncoPrecision\state\mammo-mx-remote-catalog.sqlite3" `
  --cache-root "D:\OncoPrecision\cache\mammo-mx" `
  --cache-max-bytes 2147483648 `
  --journal-db "D:\OncoPrecision\state\mammo-mx-audit-journal.sqlite3" `
  --audit-output-dir "D:\OncoPrecision\runs\mammo-mx-audit" `
  --frozen-split-manifest "D:\OncoPrecision\governance\frozen-patient-split.json" `
  --experiment-registry-db "D:\OncoPrecision\state\experiments.sqlite3" `
  --experiment-id "EXISTING_VERIFIED_EXPERIMENT_ID" `
  --run-root "D:\OncoPrecision\runs\EXISTING_ACTIVE_RUN" `
  --bundle-path "research\bundles\mammo-mx-bcqe.bundle" `
  --protocol-snapshot "research\protocols\mammo-mx-bcqe-protocol.json" `
  --report-json "D:\OncoPrecision\reports\mammo-mx-bcqe-report.json"
```

The experiment ID and active run ID must come from the existing verified Registry receipts. Do not invent replacement IDs to make a blocked run pass.

## 3. Gate order

The order is enforced:

1. **Local-only preregistration, before HTTP:** validate DatasetRecord and academic-use gate, key loading, external/repository path boundaries, exact frozen split byte SHA-256, frozen protocol, bundle digest, active Registry/run receipts, and actual Git commit/tree.
2. **Remote source preflight:** only after step 1 passes, verify Metadata.csv and perform thirteen one-byte HTTP 206 Range probes.
3. **Completed audit reconciliation:** the canonical runner validates source catalog, completed audit journal, manifests, HMAC AssetRefs, AIME/DICOM receipts, release/config/code hashes and full cohort metadata/member coverage.
4. **Member indexing:** only after the previous gates pass, read remote ZIP central directories using bounded Range requests and reconcile locators. No full ZIP fallback.
5. **Scientific execution:** TRAIN features are built under per-image cache leases; B0/B1 FCM is fitted on TRAIN and fixed-center inference runs on TRAIN/VALIDATION. Per-image artifacts are persisted while leases are held.
6. **Experiment completion:** the existing ExperimentArtifactWriter, Training Result Adapter and Experiment Registry lifecycle record results and terminal completion.

The command hashes the exact frozen split file bytes. The runner repeats the preregistration checks at its own boundary and binds the split to the active Experiment Manifest.

## 4. Data handling and scientific semantics

Metadata.csv contains source-level identifiers. It is staged only in a short-lived temporary directory below the external cache root and removed on exit. It is not inserted into the image cache, durable artifact archive, Registry or operator report.

The report excludes the identity key, source-patient token, raw ImageID and ZIP member path. Cache use remains bounded by `--cache-max-bytes`; the default is 2 GiB and is an operator setting, not a universal capacity recommendation.

TRAIN is fitted. VALIDATION receives fixed-center inference. TEST contributes only frozen split aggregates and remains pixel-inaccessible: `test_pixel_access=NOT_ACCESSED`. BI-RADS and breast-density assertions are not FCM targets or tissue ground truth. B0/B1 outputs are exploratory unsupervised composition representations, not diagnosis, density classification, pathology or malignancy inference.

## 5. Failure and recovery

The source audit journal supports resumable per-image acquisition receipts. The BCQE campaign itself is not yet automatically restartable after a mid-run interruption. A failure may leave durable artifacts or Registry events. The report therefore requires manual recovery review; it does not claim rollback or automatic checkpoint resume.

Do not start a second run ID or rerun into a non-empty run root. Inspect the existing Registry event chain, artifact manifests, audit journal and per-image receipts; reconcile them before deciding whether a separately preregistered run is needed.

## 6. Exit status and evidence boundary

- Exit code 0: default source preflight passed, or the explicit runner returned a non-blocked completion state.
- Exit code 2: governance, preflight or execution was blocked; inspect the sanitized `reason_code`.
- `--report-json` writes a sanitized report outside the repository.

Synthetic tests cover default preflight-only behavior, missing arguments before networking, local preregistration rejection before HTTP, failed Range preflight, reuse of existing audit/Registry resources, temporary Metadata.csv cleanup, report redaction and packaged console-script names.

Those tests do not establish live Zenodo availability, real DICOM retrieval, full-cohort performance or scientific model performance. A live thirteen-endpoint network probe and an authorized real-data pilot remain required. No clinical validity, institutional deployment approval or regulatory status is claimed.

Decision record: `docs/decisions/ADR-0043-remote-bcqe-operator-execution-cli.md`.
