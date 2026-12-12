# OncoPrecision

Clean reconstruction baseline: 2026-12-11. Research-first mammography intelligence platform.

## Two engines
- **Detection Intelligence:** finding detection/localization and, as a separate task, malignancy classification where lesion-linked histopathology exists.
- **Validation & Assurance Intelligence:** DICOM integrity, acquisition/domain characterization, anatomical ROI integrity, uncertainty, domain-shift monitoring, reproducible evaluation and auditability.

Market: Mexico-first collaboration/validation, globally extensible. Deployment: hybrid, with local institutional inference and optional central management. PHI and images are not exported by default.

**RESEARCH PROTOTYPE — NOT A MEDICAL DEVICE — NOT FOR CLINICAL USE.** No trained detector/classifier or clinical performance is claimed.

The old Colab export is kept under legacy/ as inert historical reference. It is not imported or executed by the active code.

## Quick start
Python 3.11+:
```bash
python -m venv .venv
python -m pip install -e ".[dev]"
pytest
ruff check --select E4,E9,F src tests
python -m oncoprecision --version
```

## First research path
Inspect one de-identified single-frame mammography DICOM. Foreground polarity must be explicitly selected; the current ROI is an experimental candidate and will always require anatomical review.

```bash
oncoprecision inspect /path/to/deidentified_image.dcm --foreground-polarity bright
```

To save a candidate mask and summary locally:
```bash
oncoprecision inspect /path/to/deidentified_image.dcm --foreground-polarity bright --output-dir ./local-output
```

Do not place images or outputs containing patient information in Git. This command performs image characterization and creates an experimental ROI candidate; it does not detect cancer or produce a clinical interpretation.

## Integrated operating framework

The governing research/engineering rules, evidence standard, GitHub/database/storage/compute boundaries, Claude.ai collaboration model, training gates and definition of done are consolidated in [the Integrated Scientific Research & Engineering Framework](docs/governance/INTEGRATED_DEVELOPMENT_FRAMEWORK.md). Material architecture choices are recorded as ADRs under docs/decisions/.

## Source map
- src/oncoprecision/dicom: DICOM ingestion, PHI-minimized metadata.
- src/oncoprecision/domain: image/acquisition profiling.
- src/oncoprecision/anatomy: experimental FCM, ROI and overlap metrics.
- src/oncoprecision/qc: deterministic controls and report aggregation.
- src/oncoprecision/uncertainty: FCM membership ambiguity.
- src/oncoprecision/evaluation: detection and classification metrics.
- src/oncoprecision/validation: patient split checks.
- src/oncoprecision/pipeline.py: first research characterization path.
- docs: research pathway, architecture, governance and development process.

All substantive source changes are saved in GitHub with tests or an explicit blocker; no essential code remains only in chat or notebooks.
