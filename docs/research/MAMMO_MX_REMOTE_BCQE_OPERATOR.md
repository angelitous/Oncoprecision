# Remote Mammo-MX BCQE operator command

**Installed command:** \`oncoprecision-mammo-mx-bcqe\`

**Repository shim:** \`scripts/research/run_mammo_mx_remote_bcqe.py\`

## Safe default

The command defaults to a non-destructive preflight:
- Fetches the pinned record metadata and small Metadata.csv.
- Checks the release identity and published file inventory.
- Requires a real HTTP 206 one-byte Range response from each of the thirteen ZIP endpoints.
- Emits a sanitized JSON report.

No ZIP central directory, DICOM member, AIME pixel decode, experiment or model is accessed in default mode.

## Explicit cohort execution

A full campaign is started only with \`--execute-bcqe\`. The command refuses to invent missing governance or experiment state. The operator must point it at an ACCEPTED DatasetRecord, protected identity key, existing remote catalog, completed remote audit journal/output, frozen patient-split manifest, existing Experiment Registry database, active experiment ID/run root, preregistered bundle and frozen protocol snapshot.

Example shape (all data paths must be outside the Git checkout):

~~~powershell
oncoprecision-mammo-mx-bcqe --execute-bcqe --dataset-record "D:\OncoPrecision\governance\mammo-mx-dataset-record.json" --identity-key-file "D:\OncoPrecision\secrets\mammo-mx-identity.key" --identity-key-version "local-key-v1" --catalog-db "D:\OncoPrecision\catalog\mammo-mx.sqlite3" --cache-root "D:\OncoPrecision\cache" --cache-max-bytes 2147483648 --journal-db "D:\OncoPrecision\audit\mammo-mx-audit.sqlite3" --audit-output-dir "D:\OncoPrecision\audit\completed-release" --frozen-split-manifest "D:\OncoPrecision\experiments\split-manifest.json" --experiment-registry-db "D:\OncoPrecision\registry\experiments.sqlite3" --experiment-id "mammo-mx-bcqe-preregistered-experiment" --run-root "D:\OncoPrecision\runs\mammo-mx-bcqe-001" --bundle-path "research\bundles\mammo-mx-bcqe\bundle.json" --protocol-snapshot "docs\research\pathways\bcqe-composition\FCM_PROTOCOL.json" --repository-root "C:\Users\angel\Oncoprecision" --report-json "D:\OncoPrecision\runs\mammo-mx-bcqe-001\operator-report.json"
~~~

The values above are a usage template, not a claim that a valid local bundle, DatasetRecord, completed journal or active Registry run already exists. Replace every path and ID with the exact locally approved artifacts.

The command calculates the SHA-256 of the frozen split file's exact bytes and hands that digest to the remote runner. The runner verifies it against the active Experiment Manifest. The metadata bytes downloaded during preflight are written to a temporary directory under the external cache root only for the campaign invocation and removed on normal exit. They are not inserted into the image cache or durable experiment artifacts.

## Execution sequence

\`preflight → accepted DatasetRecord/key → existing catalog + completed audit → exact split-byte hash → active verified Registry/bundle/protocol → remote central-directory binding → TRAIN member features → TRAIN B0/B1 fit → fixed-center TRAIN/VALIDATION inference → per-image receipts under cache leases → run manifest/artifact hashes → existing Training Result Adapter → verified Registry completion\`.

TEST contributes only aggregate frozen split counts. No TEST AssetRef or DICOM member is passed to the TRAIN/VALIDATION loaders.

## Resume and failure semantics

The command does not create a new audit or a new experiment run. It requires the same completed journal/catalog and the same active verified Registry run. If remote execution fails after the campaign begins, the report states that durable progress may exist; it does not claim a rollback. Do not start another run ID against the same run root. Inspect the existing Registry/audit journal and use the repository's recovery workflow before retrying.

## Evidence boundary

Synthetic CLI tests cover no-training default mode, required inputs, Range-preflight blocking, existing-resource reuse, ephemeral Metadata.csv cleanup and report redaction. CI does not establish live Zenodo connectivity, full-cohort throughput or scientific performance. This remains exploratory unsupervised B0/B1 composition research, not tissue truth, density classification, diagnosis, clinical validation or malignancy inference.
