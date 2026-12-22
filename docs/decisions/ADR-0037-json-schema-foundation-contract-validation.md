# ADR-0037 — Runtime validation of foundation interoperability contracts

**Status:** Proposed for review  
**Date:** 2026-12-14  
**Scope:** Dataset, Image, Task, Experiment and Result foundation contracts  
**Intended use:** retrospective computational research only

## Context

The foundation contract family defines shared handoffs between the five OncoPrecision development blocks. Markdown specifications and JSON Schemas alone do not prevent invalid records from entering a runtime workflow. The same validation behavior must work in a source checkout and in an installed wheel.

The repository already uses strict, domain-specific validators for dataset governance, task/dataset compatibility, DICOM/AIME, spatial annotations, experiment bundles and immutable results. A new generic layer must complement those systems without replacing or weakening them.

## Decision

1. Use JSON Schema Draft 2020-12 through the \`jsonschema\` runtime dependency (\`jsonschema>=4.23,<5\`).
2. Bundle schema resources inside the Python package for installed-wheel operation. Keep repository-reference copies under \`schemas/contracts/v1/\`; CI tests require byte-for-byte identity with packaged copies under \`src/oncoprecision/contract_schemas/v1/\`.
3. Make each task schema self-contained by carrying a namespaced copy of the shared definitions. The schema loader verifies that embedded shared definitions match \`common.schema.json\`; no network schema retrieval is used.
4. Reject duplicate JSON object keys, non-finite JSON constants and symlinked input files. Keep reports PHI-minimized: codes and JSON pointer paths only, never raw values or absolute paths.
5. Add cross-field rules for dataset acceptance gates, image/frame dimensions and derived lineage, detector full-field/coordinate requirements, scope-specific experiment splits, result geometry, calibration semantics, abstention reasons and unique artifact identities.
6. Expose the validator as \`oncoprecision validate-contract\`. Exit code 0 means structural/software contract PASS; exit code 2 means invalid or unreadable input.
7. Keep source-specific rights, task/dataset eligibility, patient-linkage, annotation adjudication, experiment admission, signed run provenance and artifact verification in their existing authoritative modules.

## Consequences

- The core install gains one runtime dependency.
- JSON Schema files are distributed with the wheel and can be validated offline.
- Repository-reference and packaged schema copies are maintained in byte parity by automated tests.
- Structural validation becomes executable, but it does not authorize data use, admit a dataset, validate biomedical truth, train a model or establish external/physical/clinical validity.
- Future contract changes must update schemas, tests, documentation and validation evidence together.

## Alternatives rejected

- **Documentation-only:** leaves the runtime unable to enforce the published contracts.
- **Custom JSON Schema interpreter:** duplicates a mature standards implementation and risks incomplete Draft 2020-12 behavior.
- **Remote schema resolution:** adds availability/supply-chain dependencies and makes offline institutional validation brittle.
- **Replacing existing domain validators:** would collapse distinct rights, source, task and evidence gates into one generic structural layer.

## Validation plan

- Positive and negative fixtures for all five contracts.
- Duplicate-key, invalid-JSON and non-finite-number rejection.
- Cross-field fail-closed tests.
- Exact parity tests for packaged and repository schema copies.
- CLI exit-code/report tests.
- Full Ruff, Mypy, Bandit, pytest, wheel build/install and GitHub Actions execution.
