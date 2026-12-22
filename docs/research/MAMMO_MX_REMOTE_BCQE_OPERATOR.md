# Mammo-MX remote BCQE operator command

**Command:** oncoprecision-mammo-mx-remote-bcqe

**Status:** supervised command surface for an already audited, already preregistered exploratory BCQE campaign. This is not a clinical inference endpoint or an autonomous permission to train on a new dataset.

## Preconditions

The command intentionally refuses to become an acquisition or experiment-registration shortcut. Before invocation, the operator must have:

1. Completed the approved remote Mammo-MX source audit (the resumable audit command), including the pinned release catalog, remote ZIP member index, append-only journal and final audit receipts.
2. The external Metadata.csv, remote catalog database, audit journal, audit output directory and bounded-cache directory from that same audit. The command does not recreate or silently substitute these objects.
3. A validated external DatasetRecord whose Mammo-MX admission is ACCEPTED and academic research-use gate is PASS.
4. The external identity key and key-version identifier used by the remote audit. The key file must pass the audit CLI's existing permission checks.
5. A frozen patient-level split manifest and its SHA-256, plus the frozen/preregistered protocol snapshot and verified adapter bundle.
6. An active Experiment Registry run created with the existing experiment start-verified workflow. The --run-root supplied to this command must be that same external intake/run directory; the command will not create a new experiment or start a second run.

## Execution order and fail-closed behavior

The command performs local path, source-governance and identity-key validation first. It constructs the existing Registry and artifact writer, which requires an active RUN_STARTED context. It then calls the same remote BCQE preregistration preflight used by the programmatic runner. That preflight binds the exact split-manifest bytes, protocol, Git commit/tree, bundle SHA-256 and Registry receipts.

Only after that preflight passes does the command read the lightweight Zenodo record metadata to obtain the pinned archive descriptors. It then invokes the existing run_remote_bcqe_fcm_from_audit implementation with the original catalog, audit journal, completed audit output and bounded cache. ZIP data are accessed by byte ranges and one member at a time; there is no whole-archive fallback.

The runner owns artifact persistence and the single Experiment Registry completion handoff. The CLI does not finalize or record the same result a second time. On success it independently checks the run manifest for EXPLORATORY_CLUSTERING_COMPLETE and test_access_status=NOT_ACCESSED. A missing or inconsistent completion manifest is a command failure even when the runner returned.

The downstream BCQE runtime receives only TRAIN and VALIDATION AssetRefs and member locators. TEST remains sealed; its pixels are not opened by this command. This is an exploratory clustering result, not pathology, diagnostic truth, malignancy inference or clinical validation.

## Example

Use the exact external paths and IDs created by the prior audit and the existing Registry workflow. Do not copy identity-key bytes into the command line or repository.

    oncoprecision-mammo-mx-remote-bcqe --repo-root . --dataset-record "D:\OncoPrecision\governance\mammo-mx-dataset-record.json" --identity-key-file "D:\OncoPrecision\secrets\mammo-mx-identity.key" --identity-key-version "mammo-mx-identity-v1" --metadata-csv "D:\OncoPrecision\datasets\mammo-mx\Metadata.csv" --catalog-db "D:\OncoPrecision\state\mammo-mx-remote-catalog.sqlite3" --cache-root "D:\OncoPrecision\cache\mammo-mx" --cache-max-bytes 2147483648 --journal-db "D:\OncoPrecision\state\mammo-mx-audit-journal.sqlite3" --audit-output-dir "D:\OncoPrecision\runs\mammo-mx-audit" --frozen-split-manifest "D:\OncoPrecision\governance\frozen-patient-split.json" --frozen-split-manifest-sha256 "<SHA256_FROM_APPROVED_SPLIT_RECEIPT>" --protocol-snapshot "research/protocols/mammo-mx-bcqe-protocol.json" --bundle "research/bundles/mammo-mx-bcqe.bundle" --registry-db "D:\OncoPrecision\state\experiments.sqlite3" --experiment-id "<EXISTING_EXPERIMENT_ID>" --run-root "D:\OncoPrecision\runs\<EXISTING_ACTIVE_RUN>" --timeout-seconds 45 --report-json "D:\OncoPrecision\runs\mammo-mx-bcqe-operator-report.json"

The values in angle brackets are operator-supplied receipts/IDs, not defaults. The illustrative paths must be replaced with the actual approved audit and active-run artifacts. The example is not a bootstrap command.

## Exit and evidence

- Exit code 0: the writer finalized the result through the existing Experiment Registry and the run manifest says EXPLORATORY_CLUSTERING_COMPLETE / NOT_ACCESSED.
- Exit code 2: the command blocked. The JSON report emits a safe reason code and never includes identity-key contents or raw image/patient identifiers.
- --report-json writes the operator summary outside the repository.
- Synthetic tests verify gate order and fail-closed behavior. They do not demonstrate a live Zenodo Range campaign, real DICOM decode, successful model fit on real Mammo-MX, clinical performance or institutional authorization.

After this CLI increment, the remaining engineering boundary is to let the local supervisor schedule this same command as a governed pathway job, consume its durable Registry state, and recover from a process interruption without starting a second experiment or unsealing TEST.


Decision record: docs/decisions/ADR-0043-remote-mammo-mx-bcqe-operator-entrypoint.md.
