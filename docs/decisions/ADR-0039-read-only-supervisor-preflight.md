# ADR-0039 — Read-only local supervisor preflight

- **Status:** Accepted
- **Date:** 2026-12-22
- **Scope:** Local Mammo-MX D1-D4 research-training operations.

## Context

The supervisor already has a fail-closed training command, but operators need a safe first command to identify missing local approvals and acquisition files without initializing scheduler state or entering AIME. Running \`status\` initializes the SQLite ledger, while running \`run --once\` is an execution command and may invoke the canonical source/pixel audit after human governance gates pass.

## Decision

Add \`oncoprecision-supervisor preflight --config <path>\` as a read-only command, separate from \`run\`, \`status\` and \`verify-ledger\`.

The preflight checks:
1. Strict supervisor configuration and path boundaries.
2. DatasetRecord parsing, dataset identity, ACCEPTED admission and source-version agreement.
3. The four externally reviewed rights/license, local-authorization, privacy/de-identification and density-label-semantics attestations.
4. Presence and minimum length of the configured local identity-key environment variable without returning its value.
5. Local Metadata.csv/acquisition-manifest/DICOM inventory, acquisition archive hashes and complete B0-B6 archive coverage.
6. A frozen density protocol and its internally consistent freeze-copy hash, outside the repository and source-data root.

If the DatasetRecord, external governance or identity gate is missing, source inventory and archive inspection are not started.

## Non-goals and safety properties

- Does not create or open CampaignLedger SQLite state.
- Does not invoke AIME or parse DICOM headers.
- Does not access or decode DICOM pixel data.
- Does not generate dataset manifests, patient splits, model checkpoints, metrics or run artifacts.
- Does not authenticate the underlying institutional evidence or approver.
- Does not declare a cohort training-ready or authorize clinical use.

A successful result is \`PREFLIGHT_PASS\` with next stage \`CANONICAL_AIME_SOURCE_AUDIT_REQUIRED\`. It is not a training authorization. The subsequent \`run --once\` command remains the explicit transition into the canonical AIME audit after the external human gates have passed.
