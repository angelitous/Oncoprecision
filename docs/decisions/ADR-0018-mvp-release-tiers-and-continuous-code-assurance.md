# ADR-0018 — MVP 0.1 release tiers and continuous code assurance

**Status:** Accepted  
**Date:** 2026-12-12  
**Decision owners:** OncoPrecision project owner and research engineering process

## Context

The MVP 0.1 Build Specification defines a staged product: MVP-0A data/acquisition, MVP-0B anatomy/composition, MVP-0C detection, MVP-0D integrated research MVP and MVP-0E physical assurance evidence. The previous machine validation matrix used one all-module release gate and treated all 25 modules as simultaneously required. This did not express conditional malignancy, the local-folder MVP boundary or the separate physical-validation stage.

The current CI ran Ruff with a narrow rule set and pytest. It did not type-check the full package, scan common Python security patterns or dependency advisories, report branch coverage, smoke-test an installed wheel, or enforce the MVP requirement that source changes carry tests and architecture/state/matrix updates.

AI-generated changes create additional risks: duplicate modules, fabricated API assumptions, untested fallbacks, scope drift, misleading claims and large mixed-purpose diffs.

## Decision

1. Preserve P0–P15 module identities and existing working code; do not create a second architecture.
2. Add cumulative MVP-0A–MVP-0E gates to the existing machine-readable validation matrix and expose target-tier evaluation in the CLI.
3. Keep FULL_PLATFORM as a separate broader future-system gate.
4. Allow malignancy to remain BLOCKED at MVP-0D only with explicit NOT_AVAILABLE semantics and a reason code; never default to benign/negative.
5. Keep public download connectors and production PACS/DICOMweb outside the initial local-folder MVP boundary.
6. Make full-diff independent review, relevant regression tests, static/type/security checks, dependency audit, coverage reporting, clean package smoke and PR traceability mandatory for every source change.
7. Require code changes to update tests, master architecture, machine validation matrix and docs/STATE in the same PR.
8. Run CI automatically on reconstruction pushes and PRs; AI review is performed during explicit development/review interactions, not represented as an unattended background service.

## Consequences

- Releases can be assessed incrementally without claiming the whole platform is complete.
- A blocked pathology pathway no longer forces the system to invent a negative label or hold unrelated work.
- Physical software readiness and actual institutional metrology validation remain separate.
- CI becomes more comprehensive and may expose existing technical debt; findings must be fixed or narrowly dispositioned rather than globally suppressed.
- Branch protection settings must require the resulting checks; the GitHub connector used for this work could not read branch-protection settings, so enforcement at repository settings remains to be verified.
- The project remains RESEARCH PROTOTYPE — NOT A MEDICAL DEVICE — NOT FOR CLINICAL USE.
