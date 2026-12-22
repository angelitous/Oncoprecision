# ADR-0022 — Machine-readable Research OS contracts use strict JSON

- Status: Accepted for MVP 0.1 P0 implementation
- Date: 2026-12-12
- Scope: Evidence registry, pathway specifications and research protocol records

## Context

P0 requires machine-checkable evidence, pathway and protocol artifacts. The existing package does not need a YAML parser or general validation framework solely for its first Research OS increment. Adding dependencies before a demonstrated need would enlarge the software surface.

The research instructions describe YAML as an example format. This first implementation deliberately uses .json files and the standard-library parser so the machine contract is explicit and dependency-free.

## Decision

Use strict, versioned JSON for P0 evidence, pathway and protocol artifacts. The validator rejects duplicate keys, non-finite values, missing/unknown fields, unresolved IDs, unsafe paths, matrix mismatches and protocol/pathway mismatches. Research cohorts must use patient-grouped splits and sealed test access. Synthetic fixtures and phantom acquisition blocks have different non-patient grouping rules. Frozen protocols require deterministic content hashes and a freeze-record reference.

## Consequences

No new runtime dependency is required. Future YAML support may be added only when required by a workflow and must normalize to the same strict contract. VERIFIED records inspected source provenance; they do not certify scientific truth, legal rights, physical accuracy or clinical validity. The first vertical slice validates one controlled-intake pathway; other pathways and the experiment registry remain open.
