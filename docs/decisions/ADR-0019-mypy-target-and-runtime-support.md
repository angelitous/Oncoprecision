# ADR-0019 — Static type-checker target and runtime support

**Status:** Accepted  
**Date:** 2026-12-12

## Context

The project declares `requires-python >=3.11`, while the current GitHub Actions verification runtime is Python 3.12. The installed supported NumPy release exposes type-stub syntax that the Mypy parser rejects when configured for Python 3.11, before it can inspect the application package.

## Decision

- Run Mypy with `python_version = "3.12"` to match the actual CI interpreter and the current NumPy stubs.
- Keep the package's declared minimum runtime at Python 3.11; this decision does not raise the public package minimum.
- Add a separate Python 3.11 installation/test job before claiming the minimum runtime is verified in CI. The current workflow only executes the expanded assurance gate on Python 3.12.

## Consequences

Static type analysis covers the active CI interpreter. It does not establish Python 3.11 runtime compatibility; that is a separate environment test and remains an explicit gap until added and passed.
