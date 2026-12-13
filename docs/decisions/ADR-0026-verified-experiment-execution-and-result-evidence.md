# ADR-0026 — Verified experiment execution and result evidence

- **Status:** Accepted for MVP-0B.2
- **Date:** 2026-12-13
- **Scope:** Research Operating System, local experiment registry, run lifecycle and result artifacts
- **Supersedes:** No prior decision; extends ADR-0023 and ADR-0025

## Context

MVP-0B.1 made experiment admission evidence-bound: the registry revalidates an experiment bundle against completed intake provenance, a frozen/preregistered protocol, pathway, source/evidence registries, split audit, endpoints, preprocessing/configuration, statistical plan, Git snapshot and runtime. Only then does it append BUNDLE_VERIFIED.

The next control gap was execution. A generic RUN_STARTED event could be written without a reproducible execution context; ARTIFACT_RECORDED accepted hashes supplied by the caller; RUN_COMPLETED accepted a non-empty payload and therefore did not prove that the preregistered endpoints had been produced or that referenced artifacts still matched their bytes. The SQLite event chain could be internally valid while its terminal success claim was unsupported by a result report.

## Decision

Implement an execution-evidence contract without coupling the registry to a particular scientific model or pathway runner.

1. A new start-verified operation reopens and validates the original bundle immediately before execution. Its hash must match the BUNDLE_VERIFIED receipt.
2. RUN_STARTED stores a deterministic execution-context hash over the run ID, runner, host class, manifest/bundle hashes, runtime, random seeds and timezone-aware start timestamp.
3. A strict result report repeats the immutable experiment context, declares exactly the frozen endpoint inventory, binds every endpoint to the frozen reference-standard ID, provides explicit status/value/unit/method/sample-size/uncertainty/limitations and lists result artifacts by safe relative path, MIME type, SHA-256 and byte size.
4. The primary endpoint must be evaluable for success. A non-evaluable secondary endpoint is permitted only with explicit endpoint and run-level limitations and COMPLETE_WITH_LIMITATIONS status.
5. The result validator rejects extra/missing/duplicate endpoints, context drift, sensitive metadata keys, unsafe/symlinked paths and artifact byte/hash mismatch.
6. The registry API independently validates the report and all listed files, then atomically appends result artifact events, RESULTS_RECORDED and RUN_COMPLETED. The generic event API cannot forge RESULTS_RECORDED or successful completion.
7. A separate verify-results operation reopens the report and result files after registration and compares their hashes and receipts with SQLite. Generic experiment verify continues to validate the database and event chain; it does not claim that external files were re-opened.
8. One immutable experiment identity permits one run in this increment. A repeated execution requires a new manifest identity with explicit seeds/configuration. Multi-run replicates under one manifest are deferred.

## Alternatives considered

- **Keep generic RUN_COMPLETED payloads:** rejected because a caller can write a plausible success marker without an endpoint inventory, result report or artifact verification.
- **Put model execution and result evaluation inside the SQLite registry:** rejected because scientific pathways have distinct estimands/reference standards/analysis methods. The registry should enforce provenance and lifecycle contracts, not invent endpoint algorithms or tightly couple all model modules.
- **Trust artifact hashes supplied by callers:** rejected because a declared digest does not prove that a local file currently has those bytes. The registry now recomputes size and digest from paths constrained to a run root.
- **Copy all result artifacts into SQLite:** rejected due to potentially large files, DICOM/PHI risk and database bloat. Files remain in controlled local storage; SQLite stores hashes and metadata and the separate verifier reopens files.
- **Make SQLite alone authoritative for artifact validity:** rejected because the database intentionally does not store local paths. The explicit verify-results command is needed to recheck external bytes.

## Consequences

- Successful completion now has an evidence contract and cannot be created through the generic API.
- Existing metadata-only RUN_STARTED remains readable for compatibility but cannot register results; use start-verified for a new verified execution.
- A failed result validation does not create a result receipt or terminal success. The run remains active for documented failure/abort handling.
- One result report may mark secondary endpoints NOT_EVALUABLE only when it explains the limitation; the primary endpoint must be ESTIMATED.
- Registry verification and evidence-file verification are explicit, separate operations.
- The event ledger remains local, unsigned and not WORM. A privileged actor can rewrite local files/database and recompute hashes.
- The result report validator does not establish the truth of values, label correctness, reviewer qualification, DUA/ethics authenticity, scientific validity, diagnostic performance or regulatory conformity.
- The current implementation contains no pathway-specific model runner and is tested only with synthetic software contract fixtures. Training/inference adapters and real research cohort evidence remain subsequent tasks.

## Validation

Required tests cover successful synthetic report registration, exact endpoint inventory, primary endpoint abstention, reference-standard mismatch, execution-context drift, artifact byte/hash drift before registration, post-registration file drift, path traversal, sensitive-key rejection, legacy run refusal and prevention of direct RESULTS_RECORDED/RUN_COMPLETED event forgery. CI remains the required integration gate.
