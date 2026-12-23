# ADR-0043 — Operator entry point for remote Mammo-MX BCQE

- **Status:** Accepted for implementation; real-data execution remains separately governed.
- **Date:** 2026-12-22
- **Scope:** Remote Mammo-MX B0/B1 exploratory BCQE campaign.
- **Canonical command:** `oncoprecision-mammo-mx-remote-bcqe`.
- **Short alias:** `oncoprecision-mammo-mx-bcqe`.

## Context

PR #49 provides the remote Range/AIME/catalog/audit/DataLoader/BCQE/Registry chain. The scientific runner is already owned by `run_remote_bcqe_fcm_from_audit()`, and result persistence is owned by the existing ExperimentArtifactWriter and Training Result Adapter. Operators need an installed command, but that command must not create a parallel scientific runner, cache, DatasetRecord, split or Registry lifecycle.

## Decision

Expose both console-script names as aliases to one implementation in `oncoprecision.training.remote_bcqe_cli:main`. Provide the repository shim `scripts/research/run_mammo_mx_remote_bcqe.py`.

### Default mode

Without `--execute-bcqe`, the command performs only the pinned Zenodo/Metadata.csv integrity check and thirteen one-byte HTTP Range probes. It does not index ZIP members, request DICOM bytes, decode AIME pixels, mutate Registry state or start training.

### Explicit execution mode

`--execute-bcqe` is required and must be supplied with the existing accepted DatasetRecord, identity-key file/version, HMAC catalog, completed audit journal/output, frozen patient split, Experiment Registry database, experiment ID, active verified run root, bundle and frozen protocol snapshot. The command refuses to create or replace these records.

**Local-first gate order is normative.** Before constructing the remote provider or issuing any HTTP request, the CLI validates the DatasetRecord and academic-use gate, identity key, path boundaries, exact frozen split file SHA-256, frozen protocol, bundle digest, active Registry/run receipts and actual Git commit/tree by calling the existing `_preflight_remote_bcqe_preregistration()` owner. Only after that succeeds does the command validate Metadata.csv and probe the thirteen ZIP endpoints. The canonical remote runner repeats preregistration checks and then reconciles the completed audit journal, catalog, AIME receipts, member locators and source bindings before any DICOM member request.

The CLI composes existing owners: MammoMXRemoteCatalog, BoundedAssetCache, ExperimentRegistry, ExperimentArtifactWriter, `run_remote_bcqe_fcm_from_audit()` and the existing Training Result Adapter/Registry completion path. It does not implement a second DataLoader, scientific engine, artifact writer or Registry.

Metadata.csv is staged only in a short-lived protected temporary directory below the external cache root and removed on exit. The operator report excludes identity-key bytes, source-patient tokens, raw ImageID and ZIP member paths. Cache capacity remains hard-bounded.

### Scientific scope

TRAIN is fitted, VALIDATION receives fixed-center inference and TEST remains pixel-inaccessible. BI-RADS and breast-density assertions are not used as FCM targets or tissue ground truth. B0/B1 outputs are exploratory unsupervised composition representations and are not diagnostic, pathology, density-classification or malignancy outputs.

## Recovery boundary

Remote source acquisition resumes from the append-only per-image audit journal. BCQE now resumes verified per-image TRAIN feature batches and TRAIN/VALIDATION inference results through the existing ExperimentArtifactWriter manifest. Rehydration validates the exact HMAC AssetRef, dataset/version, split, active run, processor version, every artifact's path containment, byte size and SHA-256. Inference reuse additionally verifies source/patient/split bindings and any persisted membership-map/valid-mask hashes.

A campaign state receipt binds the output directory to the exact dataset manifest, audit, remote catalog, frozen protocol and receipt, patient split, configuration, statistical plan, code commit/tree and active Registry run. Re-execution is permitted only with that exact context. Corrupt/mismatched evidence blocks; it is not silently replaced or re-downloaded. The same active Registry run and clean exact-code checkout must be used. This is resumability, not rollback or WORM protection.

## Validation

Synthetic tests cover default preflight-only behavior, required arguments before HTTP, local preregistration rejection before network, blocked Range preflight, reuse of existing audit/Registry state, ephemeral Metadata.csv cleanup, report redaction and console-script metadata. Exact-head Linux/Windows CI and clean-wheel smoke are mandatory for acceptance.

No live Zenodo thirteen-endpoint probe, real Mammo-MX DICOM retrieval, cohort-scale FCM campaign, clinical validation or institutional authorization is claimed by this ADR.

## Rejected alternatives

- **Duplicate the remote runner in the CLI:** rejected because the audit, scientific execution, artifact persistence and Registry lifecycle already have canonical owners.
- **Perform remote preflight before local governance:** rejected because invalid local bundle/split/Registry state must be stopped before any external request.
- **Create an experiment or run automatically:** rejected because execution must bind to an already verified preregistration.
- **Expose TEST pixels:** rejected; TEST remains sealed and is represented only through aggregate split counts.
