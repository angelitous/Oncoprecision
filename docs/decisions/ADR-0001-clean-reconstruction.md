# ADR-0001 — Clean reconstruction and two-engine product

- **Status:** Accepted.
- **Date:** 2026-12-11.
- **Decision owner:** Founder.

## Context
The prior active implementation is considered lost/unavailable for new development. Project memory is a design reference only. Active code is reconstructed from a clean Python package. The old Colab export is retained only as an inert historical archive.

## Decisions
1. Build a clean Python source package; do not continue development inside the historical Colab export.
2. Archive the previous export under legacy/ and never import/execute it in the active runtime.
3. Build Detection Intelligence and Validation & Assurance Intelligence over shared data/contracts/evaluation infrastructure.
4. Thesis includes detection/localization and malignancy classification as separate tasks with distinct reference standards.
5. Mexico is first collaboration/validation market; design for international extension.
6. Target hybrid deployment: local inference plus optional central control; no PHI/image export by default.
7. Reuse mature DICOM/scientific/ML libraries; focus original engineering on acquisition profiling, ROI integrity, QC orchestration, assurance and reproducibility.
8. Save all source, tests and research decisions in GitHub.

## Consequences
- No legacy implementation is trusted as active code.
- No trained detector/classifier or clinical performance is claimed in the foundation.
- Malignancy classification requires lesion-linked histopathology.
- BI-RADS is not a substitute for histopathology.
- ROI cannot be the sole hard filter for lesion analysis.
- Clinical use is out of scope until independent evidence and applicable authorization.
