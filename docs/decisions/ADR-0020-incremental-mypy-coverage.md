# ADR-0020 — Incremental Mypy coverage for legacy research modules

**Status:** Accepted  
**Date:** 2026-12-12

## Context

The first broad Mypy run across `src/oncoprecision` reported 184 typing errors in 17 files, including longstanding CLI variable reuse and legacy phantom/DQE provenance typing. Those errors are not all introduced by the MVP governance changes. Disabling all errors or marking the entire package untyped would hide genuine defects; fixing all of them as part of a development-governance PR would create an unbounded refactor.

## Decision

- Keep Mypy enabled in CI, but initially scope the enforced target to the typed validation-matrix module and the PR change-contract checker.
- Do not use global `ignore_errors`, broad error-code suppression or blanket excludes.
- Record the broader package typing debt and expand the checked module set incrementally when each module's contracts are clarified and its tests are in place.
- Keep Ruff bug-pattern checks, Bandit, pip-audit, pytest, branch coverage reporting, package build and traceability checks active across their declared scopes.
- Treat the 184 findings as a known typing baseline, not as 184 confirmed runtime bugs. Each module is reviewed and fixed in its own bounded change.

## Consequences

The enforced Mypy gate currently checks the control-plane modules, not every package module. Full package type coverage remains incomplete and is an explicit backlog item. This is a transparent incremental type-check strategy rather than a false claim of full static typing.
