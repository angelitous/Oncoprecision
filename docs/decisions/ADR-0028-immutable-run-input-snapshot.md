# ADR-0028 — Immutable, path-minimized run input snapshot

- **Status:** Accepted — implementation and push CI verified; PR remains Draft.
- **Date:** 2026-12-13
- **Scope:** MVP-0B.3 experiment run-pathway lifecycle.

## Context

MVP-0B.3 revalidated the experiment bundle before execution and checked selected files again before writing outputs. It did not preserve a private copy of every input byte for the complete run. A bundle/source/intake file could therefore change after the start receipt or between a prior validation and a later read. A digest in the registry alone proves what was hashed at one point; it does not guarantee that the runner subsequently consumed those same bytes.

## Decision

Add a local immutable-by-convention input snapshot, captured before RUN_STARTED and consumed by the runner.

The capture boundary is explicit and finite: (1) experiment manifest and bundle; (2) every repository file path referenced by the strict bundle schema; (3) every regular file in the verified intake-run directory; and (4) every regular file in the declared source directory.

Each source file is copied into a SHA-256 content-addressed blob store. The source is read twice during copy; file identity, size, modification time and change time are compared around the reads. A change detected during capture fails closed. Identical bytes share one blob. A workspace copy is materialized under workspace/repository, workspace/intake and workspace/source, preserving the relative path semantics expected by current validation and the synthetic adapter.

The canonical manifest.json uses a strict schema and binds snapshot schema, experiment ID and run ID; capture policy and timezone-aware capture interval; file count and aggregate byte size; sorted inventory entries containing only opaque input ID, scope, SHA-256 and byte size; and a canonical SHA-256 over the complete manifest body.

The opaque input ID is derived from scope and the original relative path. Original paths are not serialized in the snapshot manifest or the event registry. They are retained only by the local workspace structure required for execution. The whole run root must remain private.

Before registering/starting the run, the implementation compares the current live repository/intake/source inventory with the captured inventory. Any persistent addition, deletion, path change or byte drift aborts before RUN_STARTED. The run start receipt includes input_snapshot_sha256; the snapshot digest participates in execution_context_sha256. The pathway plan is rebound to the snapshot workspace. The runner re-verifies the snapshot before and after assertion execution and output writing. Its result report repeats the snapshot digest and includes the snapshot manifest as a hashed result artifact. Both result registration and later verify-results re-hash every blob and workspace file, then reconcile the complete inventory.

The capture has a configurable total-byte ceiling (--snapshot-max-bytes), default 2 GiB, and a 100,000-file ceiling. Symlinks and special files are rejected rather than followed or silently omitted.

## Alternatives considered

### Add only another hash to RUN_STARTED

Rejected. A hash of the current files cannot force the runner to read those bytes later. This leaves the time-of-check/time-of-use gap unresolved.

### Lock source files in place for the duration of execution

Rejected as the first implementation. Portable, cross-platform locking of a directory tree is not reliable as a universal guarantee. It also prevents cooperating writes only; non-cooperating processes and privileged actors may bypass it. Snapshot consumption gives the runner a stable byte source independent of subsequent source mutation.

### Use OS/filesystem-native snapshots or copy-on-write volumes

Deferred. These can provide stronger filesystem-level consistency, but require platform-specific privileges, storage support and operational provisioning. They are not a low-friction baseline for the current Windows/Linux research prototype.

### Copy all inputs without content-addressed storage

Rejected. It duplicates identical content, provides no stable blob identity, and makes post-capture content integrity less explicit. The content-addressed store deduplicates bytes and permits independent digest verification.

### Store original paths in the snapshot manifest or SQLite

Rejected. The registry is intended to remain path-free and metadata-only. Opaque IDs, scope, size and digest are sufficient to bind identity without serializing local directory names. The local workspace still preserves its relative directory layout to support current validators.

## Consistency model and security boundary

This is a stable per-file capture, not an atomic filesystem-wide point-in-time snapshot. Each file's bytes are read twice while metadata/file identity are checked; this detects observed per-file mutation during copying. The live inventory is then compared again immediately before admission/start. A concurrently changing directory may nevertheless be captured over a time interval, and a transient mutation that is restored before the pre-start comparison cannot be ruled out without filesystem-level snapshotting or locking. The guarantee is therefore: the runner consumes the captured and reverified byte set, and the live tree must match that set at the final pre-start comparison. It is not a claim that all input files existed in exactly that combination at one universal instant.

SHA-256 establishes byte equality, not authenticity. Local content-addressed files and read-only permissions are not WORM, signatures, trusted timestamps, remote anchoring or protection against a privileged administrator able to rewrite the snapshot and recompute hashes. Those controls remain separate work. A hash-valid synthetic snapshot does not establish scientific truth, data rights, de-identification or clinical validity.

## Consequences

- The run's exact consumed inputs are bound to the experiment, run-start receipt, result report and subsequent evidence verification.
- The runner no longer depends on live source/intake/repository files after the snapshot plan is built.
- Disk/time cost increases because inputs are copied and re-hashed. The default cap is 2 GiB and can be configured explicitly.
- Run roots may contain sensitive relative filenames and source bytes; they must stay local/private and be excluded from Git. No DICOM, patient data, PHI, restricted model weights or secrets may be committed.
- Only the current synthetic dataset-intake/governance runner is enabled. No scientific pathway is enabled by this ADR.

## Verification evidence

- Push CI run [49196816255](https://github.com/angelitous/Oncoprecision/actions/runs/49196816255) succeeded on `891a37b4994ac9f69346f73e77363c91d53e415e`.
- 552 tests passed; global branch coverage 80%; pathway-runner branch coverage 81%.
- Ruff, incremental Mypy, Bandit, compileall, source/wheel build, clean wheel install plus CLI smoke test and pip-audit passed.
- The PR-only change-contract job was skipped by the former `pull_request` base-branch filter. The workflow filter was extended to `rebuild/**` in the follow-up commit; verify that run before marking PR automation fully closed.

## Verification plan

- Deterministic tests for complete inventory, path-minimized manifest and content-addressed storage.
- Adversarial tests for original-source drift, workspace/blob modification, symlink/special files, per-file mutation and byte-limit handling.
- End-to-end run test: mutate the original source after RUN_STARTED; the synthetic adapter must still complete using the snapshot workspace.
- Verify that the snapshot hash is part of the execution-context receipt and result report, and that result registration and verify-results reject snapshot tampering.
- Full CI, static analysis, security scan, dependency audit, build/install/CLI smoke and PR traceability contract.
