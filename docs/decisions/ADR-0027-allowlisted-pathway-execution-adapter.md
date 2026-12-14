# ADR-0027 — Allowlisted pathway execution adapter

- **Status:** Accepted for MVP-0B.3
- **Date:** 2026-12-13
- **Scope:** Research Operating System, first executable pathway adapter
- **Extends:** ADR-0023, ADR-0025 and ADR-0026

## Context

MVP-0B.1 established evidence-bound admission of an experiment bundle. MVP-0B.2 established a strict run receipt, result report, artifact hash verification and successful terminal event. However, the workflow still required an external actor to implement a runner and manually create a result report. That gap left no working reference integration proving that the result contract could be consumed by a concrete pathway implementation.

The current pathway portfolio includes scientific and engineering pathways at different maturity levels. Some are blocked by unavailable references; others do not yet have implementable algorithms or valid cohorts. A generic plugin executor or an invented diagnostic algorithm would conceal those limitations and create a false impression of scientific readiness.

## Decision

Implement one deterministic, allowlisted software-contract runner for the existing synthetic dataset-intake/governance experiment fixture.

1. The runner is selected from the hash-bound experiment config; its ID and version are not arbitrary command strings or Python import paths.
2. Only the exact runner ID synthetic-contract-assertions-v1, version 1.0, mode synthetic-contract-only and a fixed assertion allowlist are executable.
3. Assertion declarations are strict: unique kebab-case assertion IDs, unique check IDs, endpoints declared in the manifest, all endpoints covered, and no more than 32 checks.
4. Supported assertions recheck bundle/manifest identity, config/seed binding, recomputed split-audit coverage, endpoint/reference-standard binding and current intake/source verification.
5. The adapter reloads the hash-bound config at execution time and compares the runner ID/version/assertion inventory against the prepared in-memory plan, rejecting any mutation.
6. The adapter revalidates the bundle and configuration after RUN_STARTED and before it writes output artifacts.
6. The runner writes a deterministic, path-free runner summary and an MVP-0B.2 result report. Per-endpoint values are pass fractions over declared software assertions, with the denominator equal to the number of assertions for that endpoint.
7. The frozen random seeds are copied into the report for provenance but are not consumed because the runner is non-stochastic.
8. The integrated experiment run-pathway command performs preflight, idempotent register_verified() admission (creating or reusing BUNDLE_VERIFIED), verified start, adapter execution, registry result recording and post-registration result re-verification.
9. A run whose assertions fail still records the measured assertion output as a completed evaluation and returns a non-zero CLI code. RUN_COMPLETED records completion of the runner/evidence lifecycle, not a scientific or clinical pass.
10. The runner refuses to overwrite an existing run directory, rejects symlinked existing parent components and prevents run output from being placed inside the verified intake or source directory.
11. The optional CLI summary destination must be outside the verified run root and must not overwrite an existing file or symlink.

## Alternatives considered

- **Run arbitrary Python modules or shell commands named in the config:** rejected because an experiment bundle is untrusted input and should not become a code-execution mechanism. Dynamic imports, eval and subprocess launch are not allowed.
- **Claim a generic adapter can execute ROI, BCQE, Detection, Malignancy and Phantom pathways immediately:** rejected because these need distinct scientific estimands, reference standards, data and validated algorithms. The adapter should not fabricate their outputs.
- **Start with a model inference runner:** rejected because no selected pathway currently has a complete, validated, approved model + reference cohort + endpoint package bound to this exact bundle interface.
- **Use random values to demonstrate deterministic execution:** rejected because this would not validate an actual software contract. The first runner exercises known bundle/intake/split invariants.
- **Treat all assertion failures as RUN_FAILED without preserving results:** rejected because the runner may have completed and measured a failed contract. The result report preserves the observed fractions and assertion evidence; the command returns non-zero to propagate the failed software gate.
- **Treat all completed reports as successful science:** rejected. The adapter names outputs software assertion fractions, marks the scope limitation, and makes no clinical/physical claim.

## Consequences

- The MVP-0B.2 lifecycle now has a concrete, end-to-end reference implementation.
- run-pathway is executable for the synthetic dataset-intake/governance bundle from a fresh registry: it registers/reuses the verified bundle receipt before starting the run; unsupported scopes/pathways fail closed.
- The runner's assertion values are deterministic software-contract measures only. They cannot be interpreted as image quality, segmentation performance, lesion detection or malignancy performance.
- The current runner repeats a subset of bundle admission checks. This is deliberate defense-in-depth and does not replace independent bundle validation.
- Inputs are revalidated before the runner writes outputs, but the filesystem is not locked for the entire process. The future cohort/physical runner must consume an immutable captured input snapshot and bind a complete digest inventory of the exact bytes it reads.
- Run output is kept outside the verified intake and source directories. The optional CLI summary must be written to a new path outside the run root, preventing post-verification overwrite of runner-summary.json or result-report.json.
- Result files remain external to SQLite. The registry stores path-free hashes/metadata; verify-results reopens the files.
- There is no stochastic algorithm, ML model, reader study, pathology adapter or physical measurement adapter in this increment.
- The Research Operating System remains PARTIAL / UNIT_AND_SYNTHETIC_TESTED. No clinical, physical or external scientific validity is established.

## Validation

Required tests cover allowlisted runner preparation, successful full registry lifecycle, deterministic summary bytes, execution-context mismatch, post-start bundle/config drift, existing run-directory preservation, symlink-parent rejection and one-command CLI integration. CI must pass the full suite, static/security checks, package build/install smoke and PR traceability contract.
