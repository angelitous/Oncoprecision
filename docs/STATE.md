# OncoPrecision — active state

**Reconstruction baseline:** 2026-12-11  
**Branch:** rebuild/research-platform-20261211  
**Product status:** research prototype only; not a medical device; not for clinical use.

## Approved direction
- Thesis: finding detection/localization and malignancy classification as separate tasks with separate reference standards.
- Market: Mexico-first collaboration and validation; globally extensible architecture.
- Deployment: hybrid, with local institutional inference and optional central management; no PHI/image export by default.
- Product: Detection Intelligence + Validation & Assurance Intelligence over shared infrastructure.

## Rebuild gates

| Gate | State | Exit criteria |
|---|---|---|
| R0 — clean foundation | IN PROGRESS | Source package, docs, tests and CI committed; CI green. |
| R1 — DICOM/data integrity | NOT STARTED | DICOM fixtures, metadata rules, pixel decoding and provenance verified. |
| R2 — anatomical baseline | NOT STARTED | Annotated masks, FCM baseline and U-Net/nnU-Net benchmark. |
| R3 — detection baseline | NOT STARTED | Patient-grouped cohort, spatial annotations, detector and FROC. |
| R4 — malignancy cohort | BLOCKED | Verified lesion/patient-linked histopathology references. |
| R5 — assurance engine | IN PROGRESS | Structural QC exists; policies and external validation pending. |
| R6 — generalization | NOT STARTED | Independent center/manufacturer testing, calibration and subgroup analysis. |
| R7 — research demo | NOT STARTED | Reproducible DICOM-to-report workflow; research-only. |
| R8 — clinical/regulatory pathway | NOT STARTED | Intended-use, risk management, quality system, approvals and prospective evidence. |

## Initial components
- PHI-minimized metadata contracts.
- Single-frame DICOM reader; multiframe/DBT rejected explicitly.
- Image profiling without destructive normalization.
- Technical image QC and structural ROI checks.
- Otsu/largest-component ROI candidate generation, always REVIEW_REQUIRED.
- NumPy/SciPy Fuzzy C-Means; memberships are not probabilities or tissue labels.
- Lesion box IoU, matching and FROC.
- Binary classification metrics including AUROC and Brier score.
- Patient-level split leakage validation.
- Experiment manifest with dataset and split hashes.

These are engineering primitives, not trained or clinically validated models.

## Immediate work
1. Run CI; fix all failures before adding architecture.
2. Add synthetic DICOM fixtures for required tags, missing PixelSpacing, malformed data, unsupported transfer syntax and multiframe rejection.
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
