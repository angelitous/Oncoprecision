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
| R0 — clean foundation | IN PROGRESS | Source package, docs, tests and CI committed; current CI has passed foundational slice; next vertical slice must pass. |
| R1 — DICOM/data integrity | IN PROGRESS | Synthetic DICOM read and explicit multiframe rejection are implemented; broaden fixtures, transfer-syntax and provenance coverage. |
| R2 — anatomical baseline | NOT STARTED | Annotated masks, FCM benchmark and U-Net/nnU-Net comparison. |
| R3 — detection baseline | NOT STARTED | Patient-grouped cohort, spatial annotations, detector and FROC. |
| R4 — malignancy cohort | BLOCKED | Verified lesion/patient-linked histopathology references. |
| R5 — assurance engine | IN PROGRESS | Technical QC aggregation, ROI candidate review and fuzzy ambiguity primitives exist; calibrate policies against annotated data. |
| R6 — generalization | NOT STARTED | Independent center/manufacturer testing, calibration and subgroup analysis. |
| R7 — research demo | IN PROGRESS | First DICOM-to-profile-to-ROI-candidate path exists; detection model and report are still pending. |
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
The initial clean-foundation CI passed installation, Ruff correctness checks and 14 unit tests. A second vertical slice has been added after that run; its CI must pass before it is marked complete.

## Immediate next work
1. Verify CI for the DICOM-to-ROI research path.
2. Add broader DICOM fixtures: malformed input, missing PixelSpacing, transfer-syntax failures and metadata edge cases.
3. Verify dataset licensing, annotation semantics, patient linkage and acquisition domains.
4. Freeze protocol, cohort, patient splits and endpoints before training.
5. Establish expert annotation/adjudication workflow.
6. Add detector architecture only after data/reference gates pass.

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
