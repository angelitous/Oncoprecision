# OncoPrecision — active state

**Reconstruction baseline:** 2026-12-11  
**Active branch:** rebuild/research-platform-20261211  
**Product status:** research prototype only; not a medical device; not for clinical use.

## Approved direction
- Thesis: finding detection/localization and malignancy classification as separate tasks with separate reference standards.
- Market: Mexico-first collaboration and validation; globally extensible architecture.
- Deployment: hybrid, with local institutional inference and optional central management; no PHI/image export by default.
- Product: Detection Intelligence + Validation & Assurance Intelligence over shared infrastructure.

## Rebuild gates

| Gate | State | Exit criteria |
|---|---|---|
| R0 — clean foundation | PASS | Clean package, docs, tests and CI; clean install, lint and 20 unit tests pass. |
| R1 — DICOM/data integrity | IN PROGRESS | Single-frame synthetic DICOM decoding and multiframe rejection pass; broader transfer-syntax, malformed input and provenance coverage pending. |
| R2 — anatomical baseline | NOT STARTED | Annotated masks, FCM benchmark and U-Net/nnU-Net comparison. |
| R3 — detection baseline | NOT STARTED | Patient-grouped cohort, spatial annotations, detector and FROC. |
| R4 — malignancy cohort | BLOCKED | Verified lesion/patient-linked histopathology references. |
| R5 — assurance engine | IN PROGRESS | Technical QC aggregation, ROI candidate review and fuzzy ambiguity primitives exist; policies require annotation-based validation. |
| R6 — generalization | NOT STARTED | Independent center/manufacturer testing, calibration and subgroup analysis. |
| R7 — research demo | IN PROGRESS | DICOM-to-profile-to-ROI-candidate CLI works on supported single-frame files; detector/report remain pending. |
| R8 — clinical/regulatory pathway | NOT STARTED | Intended use, risk management, quality system, approvals and prospective evidence. |

## Implemented source components
- PHI-minimized metadata contracts and single-frame DICOM reader.
- Explicit rejection of multiframe/DBT rather than silent frame selection.
- Descriptive image/acquisition profile without destructive normalization.
- Deterministic technical image QC and structural ROI checks.
- Otsu/largest-component ROI candidate, always REVIEW_REQUIRED.
- NumPy/SciPy Fuzzy C-Means; memberships are not probabilities or tissue labels.
- Normalized FCM membership entropy as a measure of clustering ambiguity only.
- Dice/IoU, lesion box matching/FROC and binary classification metrics.
- Patient-level split leakage validation.
- Dataset/split-hash experiment manifest.
- Event-style QC report aggregation.
- Research-only DICOM characterization pipeline and CLI.
- Synthetic DICOM fixtures and unit tests.

These are engineering primitives, not a trained detector, a trained malignancy classifier or a clinically validated workflow.

## Latest verification
GitHub Actions run **48924677496** passed on commit **03f9aded0ac872821a9eb98d290b211817a94643**:
- clean editable installation passed;
- Ruff correctness checks passed for src/ and tests/;
- pytest: **20 passed**.

Earlier lint failures were caused by linting the historical export and enforcing formatting across archived code. CI now limits correctness lint to active source and tests; the legacy archive is not imported or executed.

## Immediate next work
1. Expand DICOM fixtures: missing PixelSpacing, malformed data, transfer syntax/codec failures, photometric interpretation and invalid dimensions.
2. Verify dataset licensing, annotation semantics, patient linkage and acquisition domains.
3. Freeze cohort, patient splits and endpoints before training.
4. Establish expert annotation/adjudication workflow.
5. Implement a detector only after spatial reference labels and data gates are verified.
6. Add independent evaluation for malignancy only when lesion-linked histopathology is available.

## Data and safety rules
- Never commit DICOM, patient CSVs, identifiers, clinical reports, weights or private data.
- BI-RADS is a radiological assessment, not a substitute for histopathology.
- Missing annotations are unknown, not negative.
- ROI is never the sole hard filter for lesion analysis.
- Preserve source pixels and log every derived transform.
- No training/tuning/model selection on held-out test data.
- Unit/synthetic fixtures test software behavior, not clinical efficacy.

## Development rule
Every substantive implementation change is saved to GitHub with tests or an explicit blocker. No essential source remains only in chat, notebooks or untracked local files.


## Integrated operating decisions — 2026-12-11

The project-wide decisions made during the engineering-planning discussion are now consolidated in:
- `docs/governance/INTEGRATED_DEVELOPMENT_FRAMEWORK.md` — governing scientific, technical, infrastructure, collaboration and acceptance rules.
- `docs/decisions/ADR-0002-integrated-scientific-engineering-model.md` — accepted architectural/operational decision.
- `docs/architecture/ARCHITECTURE.md` and `docs/development/DEVELOPMENT_PROTOCOL.md` — execution boundaries and day-to-day implementation rules.

### Explicit infrastructure decisions

- GitHub remains the source of truth for source code, tests, workflows, ADRs, protocols and non-identifying manifests.
- GitHub Actions is the CI/orchestration layer. PostgreSQL in CI is temporary and test-scoped.
- Any persistent relational database, protected image datasets and large artifacts must run/store outside GitHub in controlled local, institutional or external infrastructure. PostgreSQL is a preferred candidate to evaluate, not a final engine/provider selection.
- A persistent PostgreSQL deployment, object-storage provider and GPU provider are intentionally not selected yet; each requires a concrete workload, security/residency analysis and cost comparison.
- The active research-core does not receive a database or GPU dependency until a component requires one.
- Claude.ai's standard GitHub connection provides repository context for research, code proposals and review; it is not assumed to execute tests or write/commit code without an execution-capable integration.
- Model training remains behind the data/protocol gates defined in the research protocol.

This documentation integration does not change the R0–R8 gate statuses, claim a newly passing CI run, start model training, introduce a production database or alter the research prototype's non-clinical status. The new commit on this branch should trigger the existing GitHub Actions workflow; its actual result must be checked separately.
