# OncoPrecision — active state

**Reconstruction baseline:** 2026-12-11  
**Active branch:** rebuild/research-platform-20261211  
**Product status:** research prototype only; not a medical device; not for clinical use.

## Approved direction
- Thesis: finding detection/localization and malignancy classification as separate tasks with separate reference standards.
- Market: Mexico-first collaboration/validation; globally extensible.
- Deployment: hybrid, local institutional inference and optional central management; no PHI/image export by default.
- Product: Detection Intelligence + Validation & Assurance Intelligence over shared infrastructure.
- Canonical full target pipeline: docs/architecture/MASTER_PIPELINE_AND_PHASES.md.

## Critical clarification
The first clean reconstruction did **not** implement the whole previously designed pipeline. It established reusable software primitives. The complete target includes AIME, Physics-Aware/Scanner Intelligence, equipment and image-level QA, ROI, BCQE, NVCE, MLLE, full-field lesion Detection Intelligence, separate pathology-linked Malignancy Intelligence, Uncertainty & Integrity, cross-cutting QC Orchestrator, Evaluation, Research Interface and Hybrid Deployment. The master map distinguishes implemented, partial, specified and blocked components.

## Rebuild gates

| Gate | State | Exit criteria |
|---|---|---|
| R0 — clean foundation | PASS | Clean package, docs, tests and CI; 20 unit tests passed on recorded run. |
| R1 — AIME/DICOM/data integrity | IN PROGRESS | Basic single-frame synthetic decoding/multiframe rejection; full DICOM semantics, provenance and cohort linkage pending. |
| R2 — physics/scanner/image QC | NOT STARTED | Mammography-specific profiles, validated image QC and separate phantom protocol. |
| R3 — ROI/anatomy | PROTOTYPE | Heuristic candidate only; expert masks and U-Net/nnU-Net comparison pending. |
| R4 — BCQE | PARTIAL | Classic FCM primitive only; adaptive variants, tissue mapping and validation pending. |
| R5 — NVCE/MLLE | NOT STARTED | Feature/calibration experiments and validated 2D measurements. |
| R6 — detection | NOT STARTED | Patient-grouped cohort, spatial labels, detector and FROC. |
| R7 — malignancy | BLOCKED | Verified lesion/patient-linked histopathology references. |
| R8 — uncertainty/QC | PARTIAL | Basic QC aggregation and FCM entropy; complete OOD, ensemble, calibration and policy validation pending. |
| R9 — evaluation/generalization | PARTIAL | Metric primitives and split check; external cohort, confidence intervals and subgroup analysis pending. |
| R10 — research demo | PARTIAL | DICOM-to-profile-to-ROI-candidate CLI; detector/report path pending. |
| R11 — hybrid deployment | NOT STARTED | Local inference, integration, security and regulatory requirements. |

## Implemented source components
- PHI-minimized metadata contract and single-frame DICOM reader.
- Explicit multiframe/DBT rejection.
- Descriptive image profile without destructive normalization.
- Deterministic technical image QC and structural ROI checks.
- Otsu/largest-component ROI candidate, always REVIEW_REQUIRED.
- NumPy/SciPy Fuzzy C-Means and normalized membership entropy primitive.
- Dice/IoU, box matching/FROC and binary classification metric primitives.
- Patient-level split leakage validation and experiment manifest hashes.
- Event-style QC aggregation.
- Research-only DICOM characterization CLI and synthetic DICOM tests.

These are engineering primitives, not complete AIME/BCQE/NVCE/MLLE, not a trained detector/classifier and not a clinically validated workflow.

## Latest verification before master-map documentation
GitHub Actions run 48924677496 passed on commit 03f9aded0ac872821a9eb98d290b211817a94643: clean editable installation, Ruff correctness checks, pytest 20 passed. The current master-map/documentation commit requires its own CI run.

## Immediate next implementation
1. Add this complete module map and phase dependency to every relevant design/research workflow.
2. Complete AIME DICOM semantics and fixtures.
3. Verify datasets, licenses, annotation semantics, patient linkage and acquisition domains.
4. Implement full ROI/anatomy using reference masks.
5. Build BCQE experiments, followed by NVCE and MLLE.
6. Build full-field detection; gate malignancy on pathology-linked cohort.
7. Integrate full uncertainty and QC rule engine.
8. Build visual research interface and hybrid deployment only after research gates.

## Data and safety
- Never commit DICOM, patient CSVs, identifiers, clinical reports, weights or private data.
- BI-RADS is radiological assessment, not histopathology.
- Missing annotations are unknown, not negative.
- ROI is never the sole hard filter for lesion analysis.
- Preserve source pixels and record every transform.
- No training/tuning/model selection on held-out test data.
- Synthetic fixtures test software behavior, not clinical efficacy.

## Development rule
Every substantive implementation change is committed to GitHub with tests or an explicit blocker. Update the master map and this state when module status changes. No essential source remains only in chat, notebooks or untracked files.
