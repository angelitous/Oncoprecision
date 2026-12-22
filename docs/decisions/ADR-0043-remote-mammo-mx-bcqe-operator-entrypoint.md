# ADR-0043: Installed operator entrypoint for remote Mammo-MX BCQE

- **Status:** Accepted for implementation; campaign execution remains governed by existing approvals.
- **Date:** 2026-12-22
- **Owners:** OncoPrecision engineering
- **Related decisions:** ADR-0041 (remote Mammo-MX audit command), ADR-0042 (remote streaming and Lab/runtime contracts), ADR-0032 (BCQE density training lifecycle).

## Context

PR #49 supplies a remote BCQE operator module and tests. Operators need a stable installed entrypoint without an ad hoc Python launcher or a second orchestration implementation. The module has two modes: a conservative no-image preflight by default and an explicitly requested, Registry-governed cohort execution mode.

## Decision

Add the console entrypoint:

    oncoprecision-mammo-mx-remote-bcqe = oncoprecision.training.remote_bcqe_cli:main

The console script delegates to the implementation already owned by PR #49. Its default invocation performs only pinned Metadata.csv verification and thirteen one-byte HTTP Range probes. ZIP member indexing, DICOM retrieval, AIME member processing and BCQE execution require the explicit --execute-bcqe flag and all existing governance/Registry/protocol/bundle/split/audit inputs.

The operator command must:
1. Reuse the existing remote audit output, source catalog, identity key/version, journal and bounded cache.
2. Reuse an already accepted DatasetRecord and already active verified Experiment Registry run; it must not register a new experiment or start a second run.
3. Bind the frozen patient-level split, bundle, protocol and actual Git commit/tree to the active Registry manifest before the first image request.
4. Invoke the existing run_remote_bcqe_fcm_from_audit runner and ExperimentArtifactWriter. It must not create a parallel cache, DataLoader, scientific engine, result adapter or Registry lifecycle.
5. Keep TEST sealed and expose only TRAIN/VALIDATION to the remote BCQE runner.
6. Keep Metadata.csv out of durable cache and experiment artifacts; execution stages it in an ephemeral protected directory and removes it afterward.

## Consequences

- The command is installable through the package's existing console-script mechanism; no runtime dependency is added.
- Default preflight can verify network capability without touching DICOM images or starting training.
- Explicit execution remains blocked unless the source admission, completed audit, protected identity key, frozen split/protocol, verified bundle and active Registry run pass their existing contracts.
- This ADR does not authorize a dataset, freeze a clinical protocol, initiate a campaign, or certify real-data execution.
- The local supervisor still requires a pathway adapter/job that schedules this command and recovers an interruption using the same Registry and audit-journal state.

## Rejected alternatives

- **Duplicate the runner in the CLI:** rejected because source validation, training, artifact persistence and Registry completion already have canonical owners.
- **Create a new Registry run automatically:** rejected because the run must already be preregistered and bundle-verified.
- **Run the remote audit automatically during training:** rejected because audit is a separate bounded, resumable acquisition phase.
- **Expose TEST for convenience:** rejected; the execution context remains TRAIN/VALIDATION-only and does not request TEST pixels.
