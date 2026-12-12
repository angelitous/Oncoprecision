# ADR-0002 — Integrated scientific and engineering execution model

- **Status:** Accepted for the active reconstruction line.
- **Date:** 2026-12-11.
- **Decision owner:** Founder.
- **Scope:** repository workflow, infrastructure boundaries, AI-assisted collaboration and validation policy.

## Context

The current clean reconstruction already contains a research-first Python package, DICOM characterization, ROI/QC/uncertainty primitives, a research protocol, data governance, development rules and CI. The project also needs an explicit way to integrate the decisions made about scientific rigor, GitHub-based execution, databases, data storage, compute and Claude.ai's GitHub connection without creating a parallel project or claiming capabilities the tools do not provide.

## Decisions

1. The active implementation line remains `rebuild/research-platform-20261211`; its open PR #4 remains the integration path to `main`. Do not start a parallel architecture or overwrite the clean reconstruction.
2. The repository is the durable source of truth for implementation, tests, protocols, ADRs, non-identifying manifests and state. Chat and notebooks are not the sole home of project-critical knowledge.
3. Continue with a modular Python package and explicit data/stage contracts. Introduce services only when measured requirements justify them.
4. Use GitHub Actions for CI, synthetic-data tests, lint, packaging and integration tests. A PostgreSQL service in CI is ephemeral and test-scoped, not persistent production hosting.
5. Evaluate PostgreSQL as the preferred relational candidate when persistent relational functionality is required; do not treat the engine or hosting provider as finally selected until the data model, security/residency, operations and cost are assessed. Any persistent database must run in a controlled local, institutional or external environment. Do not add database infrastructure to the current research-core until a concrete data model/use case requires it.
6. Keep DICOM, PHI, patient tables, restricted datasets and large research artifacts outside Git. Use controlled object storage or institutional storage with appropriate access controls, encryption, backup and provenance. The provider remains deferred pending requirements and cost analysis.
7. Use CPU for current data-independent and small workloads. Use local, institutional or external GPU compute for demanding training only after profiling. Standard GitHub Actions runners are not assumed to be persistent GPU training infrastructure.
8. Claude.ai's standard GitHub connection is treated as repository context for research, reasoning, code proposals and review. Without Claude Code or another execution integration, it is not treated as a command runner, CI executor or Git writer.
9. Use the authorized ChatGPT GitHub integration for supported repository operations when required, with every write recorded on a named branch and verified by CI or an appropriate external run. Human approval governs scientific scope, sensitive data, test protocol and high-impact merges.
10. Preserve existing training gates: no clinical-cohort training until provenance, rights, patient linkage, annotation semantics, patient-level split, prespecified endpoints and test isolation have been verified.

## Consequences

- Scientific rigor and engineering execution become one workflow: evidence → specification → implementation → tests → experiment → recorded result.
- Database, object-storage and GPU vendors are not selected prematurely.
- The project can advance now on data-independent components while cohort access, annotations, approvals or hardware remain pending.
- Passing CI remains engineering evidence only; research and clinical claims require their own study designs and reference standards.
- Existing gate states in `docs/STATE.md` remain unchanged by this ADR.

## Governing document

See `docs/governance/INTEGRATED_DEVELOPMENT_FRAMEWORK.md` for operating rules, architecture boundaries, collaboration roles, evidence labels and current development sequence.
