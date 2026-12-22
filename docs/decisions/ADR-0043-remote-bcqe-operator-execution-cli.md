# ADR-0043 — Explicit operator CLI for remote Mammo-MX BCQE

- **Status:** Accepted for the research prototype
- **Date:** 2026-12-22
- **Scope:** Remote Mammo-MX B0/B1 exploratory BCQE execution
- **Owners:** OncoPrecision engineering

## Context

The remote source chain now has separate, tested owners for the Zenodo Range provider, protected HMAC catalog, single-image AIME intake, resumable audit, frozen patient split and remote BCQE campaign runner. The campaign runner is callable as Python, but operators still need to assemble the provider, catalog, cache, audit journal, frozen split, Experiment Registry and artifact writer themselves.

A command that silently constructs a new experiment or derives a split would bypass the existing governance and preregistration owners. Conversely, forcing every user to construct Python objects makes the validated runner operationally inaccessible.

## Decision

Add the installed command \`oncoprecision-mammo-mx-bcqe\` and repository shim \`scripts/research/run_mammo_mx_remote_bcqe.py\`.

### Default mode

Without \`--execute-bcqe\`, the command:
1. Fetches the pinned Zenodo record metadata and the small \`Metadata.csv\`.
2. Verifies the pinned source identity and metadata integrity.
3. Performs one-byte HTTP 206 probes against the thirteen ZIP archive endpoints.
4. Writes a sanitized preflight report.

It does not build the ZIP member index, access DICOM bytes, open AIME, construct an experiment, or start training.

### Explicit execution mode

\`--execute-bcqe\` is mandatory to continue. It requires:
- An existing accepted Mammo-MX DatasetRecord whose academic research-use gate is PASS.
- The protected identity-key file and its version label.
- The existing external HMAC catalog, completed audit journal and audit output directory.
- The exact frozen patient-split manifest.
- The existing Experiment Registry database, experiment ID and active verified run root.
- The preregistered bundle and frozen BCQE protocol snapshot from the repository checkout.
- The external bounded cache root.

The command refuses to generate a DatasetRecord, create a split, register a new experiment, start an unverified run, or repair missing audit receipts. It computes the split file SHA-256 from its exact bytes; the campaign runner then compares it with the active Experiment Manifest.

The preflight Metadata.csv bytes are written only to a short-lived temporary directory under the external cache root for the duration of campaign preparation/execution. The temporary directory is removed on normal completion. Metadata.csv is not inserted into the content-addressed image cache, artifact archive, report, repository or Registry.

The command instantiates the existing \`MammoMXRemoteCatalog\`, \`BoundedAssetCache\`, \`ExperimentRegistry\` and \`ExperimentArtifactWriter\`, then calls \`run_remote_bcqe_fcm_from_audit()\`. That owner verifies the completed audit, member locators, patient split, bundle, protocol, code/tree, runtime, configuration, seeds and endpoint bindings before DICOM member access. The final result is completed through the existing artifact-writer and Training Result Adapter/Registry lifecycle.

## Safety invariants

- ZIP archives are read with bounded HTTP Range; there is no whole-archive fallback.
- The configured cache hard ceiling remains authoritative.
- Per-image source bytes are requested only after the audit, DatasetRecord, bundle, protocol and split gates pass.
- TRAIN features are fitted; VALIDATION receives fixed-center inference; TEST DICOM pixels are not opened.
- TRAIN/VALIDATION per-image artifacts are persisted while the cache lease is held.
- The command does not read source BI-RADS/density assertions as FCM targets or tissue truth.
- Reports contain reason codes, run identifiers and bounded cache counters only; source-patient tokens, raw ImageID, member paths and identity-key bytes are not emitted.
- Failed execution may leave durable Registry/artifact progress; the report does not claim a rollback or zero work after the campaign has started.

## Validation and limitations

Synthetic tests cover default preflight-only behavior, required argument gates, blocked Range preflight, reuse of existing audit/Registry resources, ephemeral Metadata.csv cleanup and report redaction. Exact-head CI is required for this increment.

No live Zenodo endpoint probe, real Mammo-MX DICOM retrieval, cohort-scale execution, measured storage reduction, clinical validity or institutional approval is claimed. The command does not itself perform the bounded source audit; operators must first complete \`oncoprecision-mammo-mx-audit --execute-audit\` using the same release, catalog, key-version and journal.
