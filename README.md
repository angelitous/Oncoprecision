# OncoPrecision

Clean reconstruction baseline: 2026-12-11. Research-first mammography intelligence platform.

## Two engines
- **Detection Intelligence:** finding detection/localization and, as a separate task, malignancy classification where lesion-linked histopathology exists.
- **Validation & Assurance Intelligence:** DICOM integrity, acquisition/domain characterization, anatomical ROI integrity, uncertainty, domain-shift monitoring, reproducible evaluation and auditability.

Market: Mexico-first collaboration/validation, globally extensible. Deployment: hybrid, with local institutional inference and optional central management. PHI and images are not exported by default.

**RESEARCH PROTOTYPE — NOT A MEDICAL DEVICE — NOT FOR CLINICAL USE.** No trained detector/classifier or clinical performance is claimed in this foundation.

The old Colab export is kept as inert historical reference under legacy/ and is not imported or executed.

## Quick start
Python 3.11+:
```bash
python -m venv .venv
python -m pip install -e ".[dev]"
pytest
ruff check .
python -m oncoprecision --version
```

## Source map
- src/oncoprecision/dicom: DICOM ingestion, PHI-minimized metadata.
- src/oncoprecision/domain: image/acquisition profiling.
- src/oncoprecision/anatomy: experimental FCM and ROI candidate.
- src/oncoprecision/qc: deterministic controls and fail-safe decisions.
- src/oncoprecision/evaluation: detection and classification metrics.
- src/oncoprecision/validation: patient split checks.
- docs: research pathway, architecture, governance and development process.

All substantive source changes are saved in GitHub with tests or an explicit blocker; no essential code remains only in chat or notebooks.
