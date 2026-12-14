# ADR-0030 — Multi-run replication campaigns and bounded execution recovery

- **Status:** Proposed for E0.18 implementation; pending PR review.
- **Date:** 2026-12-13.
- **Decision owners:** OncoPrecision research-platform maintainers.

## Context

E0.17 deliberately enforces one run per experiment registry: a verified bundle receipt is followed by one RUN_STARTED identity and one terminal result/failure state. Allowing a second run inside that same event stream would require a new event-state machine, compatibility migration and redefinition of how result reports and per-run artifacts are selected. It would also risk weakening the already validated E0.16 snapshot and E0.17 Ed25519 attestation contracts.

The project needs repeated execution under one unchanged preregistered experiment identity, bounded retry after failure, replay prevention and crash reconciliation. A retry is not the same thing as a new scientific replicate: a logical replicate slot can have multiple execution attempts, but each attempt must remain independently identifiable and auditable.

## Decision

Implement a parent **ReplicationCampaign** ledger while retaining the existing E0.17 registry unchanged. A campaign is created only from one immutable manifest and an existing verified bundle registry containing exactly one BUNDLE_VERIFIED event and no run. The campaign plan freezes the manifest and bundle digests, allowlisted runner ID, fixed seed policy, replicate limit and attempts-per-replicate limit.

Every attempt receives:

- a logical `replicate_id` and ordinal;
- a unique `attempt_id` and attempt number;
- a unique `run_id` that is never reused for another attempt;
- a dedicated E0.17 SQLite registry and run-root;
- a deterministic idempotency key derived from the campaign, replicate, attempt number and run ID.

The campaign database stores an append-only, SHA-256 hash-chained event stream: CAMPAIGN_CREATED, ATTEMPT_RESERVED, ATTEMPT_STARTED, ATTEMPT_COMPLETED, ATTEMPT_FAILED and RETRY_AUTHORIZED. Event writes occur under BEGIN IMMEDIATE, check the expected chain head, validate the prospective full state machine and commit atomically. Per-attempt registries retain their own E0.17 event chains and signed evidence. Campaign verification reopens each registry and cross-checks all manifest/bundle/run-start/provenance/snapshot/result/terminal digests.

Retries are bounded (1–5 attempts per replicate) and require a previous terminal failure plus a separate authorization event with a machine-readable reason code and authorizing role. Replayed run IDs return an already-reserved response and are never executed again. Failed attempt files, registries and campaign events are retained; retry attempts use new run IDs and isolated storage.

Recovery is reconciliation, not process resumption. Attempts that have not reached RUN_STARTED may be marked failed-before-start. Existing terminal RUN_COMPLETED/RUN_FAILED/RUN_ABORTED events can be reconciled into the campaign ledger. If RUN_STARTED exists with no terminal event, recovery reports a pending operator action and does not close it unless the operator explicitly confirms the executor process has stopped. A completed signed run can be reconciled only when its report/artifacts are reverified with the current external trust store.

## Scope and seed policy

The first adapter remains `synthetic-contract-assertions-v1` for `SYNTHETIC_SOFTWARE_FIXTURES` only. The campaign fixes each attempt to the exact seed set in the immutable manifest (`MANIFEST_FIXED`); the adapter declares `randomness_used=false`. This deliberately validates repeated software-contract execution and provenance lifecycle only. It does not claim stochastic replication, independent model replicates, population inference, diagnostic performance or clinical/physical validation. A later scientific runner must preregister its replicate/seed policy, independence unit, sample size, stopping rules and statistical analysis before execution.

## Consequences

**Positive:** no migration of E0.17 run state; immutable experiment identity remains stable; attempts are isolated; failures are preserved; replay is constrained; retries are bounded/authorized; crash states can be reconciled without unsafe automatic resume; campaign verification can cross-check the individual signed chains.

**Costs:** each attempt requires a separate SQLite database and run-root; campaign and run registries are local SQLite artifacts; campaign creation requires an untouched verified bundle registry; campaign state is not a distributed scheduler or concurrency lease service; the CLI does not guarantee automatic process liveness detection.

**Authorization boundary:** `authorized_by_role` is an operator-declared role string recorded in the campaign chain. The current local CLI does not authenticate institutional identities, bind an authorization to a separately enrolled signing key, enforce RBAC or require a second approver. The reason-coded event enforces retry workflow state and preserves attribution metadata, but it is not independent proof of institutional authorization.

**Threat boundary:** SQLite triggers and hash chains are application-level tamper evidence, not WORM. A privileged local actor may rewrite databases and local artifacts. E0.17's executor-key and trust-store boundaries remain unchanged. No trusted timestamp, TPM/HSM/KMS, remote transparency log or external witness is introduced.

## Validation and exit criteria

- Campaign creation rejects mutable/unverified manifests, started source registries, non-synthetic pathways and out-of-range limits.
- Attempt IDs, run IDs, report paths and idempotency keys are unique and deterministic; same-run replay never launches execution.
- Retry is rejected without a terminal failure, explicit authorization, role and remaining retry budget.
- New campaign events are validated before commit; hash-chain tampering and update/delete attempts are detected.
- Recovery reconciles pre-start, orphaned start, terminal failure and completed states; active execution closure requires explicit operator confirmation.
- End-to-end test runs two independently signed replicates using isolated per-attempt registries under one unchanged manifest and verifies both with the current trust store.
- Full CI suite, static/security analysis, package build/clean install, dependency audit and PR traceability contract pass on the exact PR HEAD.


## Verification result semantics

A campaign with completed attempts must not report `PASS` solely because its SQLite event chain and registry links are valid. The current external administrator trust store is mandatory to reverify Ed25519 attestations and report/artifact bytes, and to apply current executor revocation. Without it the verifier returns `EVIDENCE_VERIFICATION_REQUIRED` (not `NOT_VALID`), enumerates which attempts require a trust-store check and the CLI exits non-zero. A campaign can report `PASS` only after every required signature/artifact verification succeeds.
