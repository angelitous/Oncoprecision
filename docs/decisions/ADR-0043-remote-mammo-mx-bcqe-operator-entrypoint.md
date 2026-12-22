# ADR-0043: Installed operator entrypoint for remote Mammo-MX BCQE

- **Status:** Accepted for implementation; campaign execution remains governed by existing approvals.
- **Date:** 2026-12-22
- **Owners:** OncoPrecision engineering
- **Related decisions:** ADR-0041 (remote Mammo-MX audit command), ADR-0042 (remote streaming and Lab/runtime contracts), ADR-0032 (BCQE density training lifecycle).

## Context

The remote Mammo-MX pipeline now has separate, tested components for release-pinned HTTP Range access, protected HMAC member cataloguing, canonical AIME single-image intake under a cache lease, resumable source audit, and Registry-backed remote BCQE execution. The programmatic runner already binds the completed audit, frozen patient split, protocol, verified bundle, source/code provenance and active Experiment Registry run.

The remaining operator gap is a stable local command surface. Requiring operators to write an ad hoc Python launcher would duplicate orchestration logic and risks bypassing preregistration, audit-resume state, split binding or the sealed-TEST boundary.

## Decision

Add the console entrypoint:

\`oncoprecision-mammo-mx-remote-bcqe = oncoprecision.training.remote_bcqe_cli:main\`

and a repository shim at \`scripts/research/run_mammo_mx_remote_bcqe.py\`.

The command is a thin operator adapter. It must:
1. Reuse the existing accepted DatasetRecord, protected identity key, Metadata.csv, remote catalog, bounded cache, audit journal and completed audit receipts.
2. Reuse an already active Experiment Registry run and its ExperimentArtifactWriter; it must not register a new experiment or start a second run.
3. Run the existing preregistration preflight before the first network request, binding the exact split-manifest bytes, protocol, bundle, source and executed Git commit/tree to the active Registry receipts.
4. Invoke the existing \`run_remote_bcqe_fcm_from_audit\` implementation. It must not implement another loader, cache, scientific engine, result adapter or Registry.
5. Leave per-image artifact persistence and the one result-completion lifecycle to the existing runner/writer.
6. Return success only after the durable run manifest says \`EXPLORATORY_CLUSTERING_COMPLETE\` and \`test_access_status=NOT_ACCESSED\`.

## Consequences

- The entrypoint is independently installable and discoverable by the local operator environment.
- \`pyproject.toml\` changes only the console-script mapping; no runtime dependency is added.
- The command has synthetic tests for ordering, fail-closed preregistration and TEST non-access.
- This ADR does not authorize a dataset, freeze a clinical protocol, initiate a campaign, or certify real-data execution.
- The local supervisor still needs a pathway adapter/job that invokes this command, persists the same experiment/run identifiers and resumes the same Registry/journal state after interruption.
- Live Zenodo Range capability, real DICOM retrieval, a real cohort BCQE run, throughput/storage benchmarks and institutional approval remain independent gates.

## Rejected alternatives

- **Duplicate the runner in the CLI:** rejected because it would create a second implementation of source validation, training and Registry completion.
- **Create a new Registry run automatically:** rejected because the run must already be preregistered and bundle-verified by the canonical workflow.
- **Run audit automatically as part of training:** rejected because audit is a separate, bounded, resumable acquisition phase with its own approval and receipts.
- **Expose TEST for convenience:** rejected; the command inherits the TRAIN/VALIDATION-only execution context and never opens TEST pixels.
