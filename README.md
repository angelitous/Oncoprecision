# OncoPrecision

Research-first mammography intelligence platform. Clean reconstruction baseline: 2026-12-11.

## Complete pipeline
The canonical full target architecture is in docs/architecture/MASTER_PIPELINE_AND_PHASES.md. It restores the integrated phases AIME, Physics-Aware/Scanner Intelligence, ROI, BCQE, NVCE, MLLE, full-field Detection Intelligence, pathology-linked Malignancy Intelligence, Uncertainty, cross-cutting QC, Evaluation, Research Interface and Hybrid Deployment.

Two engines share infrastructure:
- **Detection Intelligence:** finding detection/localization and, separately, malignancy classification where lesion-linked histopathology exists.
- **Validation & Assurance Intelligence:** acquisition/domain characterization, physics-aware evidence, anatomical integrity, uncertainty, QC, external evaluation and traceability.

Market: Mexico-first collaboration/validation, globally extensible. Deployment: hybrid, local institutional inference and optional central management. PHI/images are not exported by default.

**RESEARCH PROTOTYPE — NOT A MEDICAL DEVICE — NOT FOR CLINICAL USE.** The current code contains engineering primitives, not trained cancer-detection or malignancy models. See docs/STATE.md for exact status.

## Quick start
Python 3.11+:
    python -m venv .venv
    python -m pip install -e ".[dev]"
    pytest
    ruff check --select E4,E7,E9,F,B,I src tests
    python -m oncoprecision --version

## Source map
- src/oncoprecision/: Python research package.
- docs/architecture/MASTER_PIPELINE_AND_PHASES.md: canonical module/phase map.
- docs/STATE.md: implementation status.
- docs/validation/MASTER_VALIDATION_MATRIX.md: full-platform acceptance matrix and INCAN release gates.
- docs/product/MVP_0_1_INTEGRATION_ASSESSMENT.md: MVP phase/status crosswalk and staged release pathway.
- docs/development/MVP_INTEGRATED_DEVELOPMENT_SYSTEM.md: dependency-aware execution and anti-vibe-coding rules.
- docs/development/CONTINUOUS_CODE_ASSURANCE.md: mandatory code bug-hunting and review policy.
- docs/research/: scientific charter and protocol.
- docs/governance/: privacy and integrated development rules.
- legacy/: inert historical Colab export; not imported or executed.

All substantive source changes are saved in GitHub with tests or an explicit blocker. No essential code lives only in chat, notebooks or untracked local files.


## MVP 0.1 build plan

The detailed build spec and phase instructions are under \`docs/product/\`:
- \`MVP_0_1_BUILD_SPEC.md\`
- \`MVP_PHASE_INSTRUCTIONS_P0_P5.md\`
- \`MVP_PHASE_INSTRUCTIONS_P6_P10.md\`
- \`MVP_PHASE_INSTRUCTIONS_P11_P15.md\`
- \`MVP_EXECUTION_BACKLOG.md\`

These define the end-to-end research MVP, exact phase tasks, tests, acceptance gates and release tiers. They preserve existing metrology/phantom work and distinguish engineering implementation from physical and clinical validation.


## MVP release readiness

Run the staged release checks, for example:
    oncoprecision validate-master-validation-matrix --target-tier MVP-0A
    oncoprecision validate-master-validation-matrix --target-tier MVP-0D
    oncoprecision validate-master-validation-matrix --target-tier MVP-0E
    oncoprecision validate-master-validation-matrix --target-tier FULL_PLATFORM

A valid matrix can still report NOT_READY. The result does not authorize clinical use or establish physical/clinical validation.
