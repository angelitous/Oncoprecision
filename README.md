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
    ruff check --select E4,E7,E9,F,B src tests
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


## Research Operating System (P0)

The first machine-validated P0 slice binds an internal evidence registry, one controlled dataset-intake pathway and its synthetic software protocol. Validate it from the repository root:

    oncoprecision research validate-workspace --evidence-registry docs/research/registry/evidence_registry.json --pathway docs/research/pathways/dataset-intake-governance/PATHWAY.json --protocol docs/research/pathways/dataset-intake-governance/PROTOCOL.json --matrix docs/validation/master_validation_matrix.json --repo-root .

A passing result establishes document-contract and repository traceability only. It does not establish external scientific, legal, physical or clinical validity. See docs/research/RESEARCH_OPERATING_SYSTEM_P0.md and ADR-0022.


## Research catalog and experiment control

Validate the six-pathway catalog:

    oncoprecision research validate-catalog

Retrieve bounded publisher metadata (no PDFs or dataset payloads):

    oncoprecision research retrieve-source --url https://pubmed.ncbi.nlm.nih.gov/42813998/ --output-json .oncoprecision/source-metadata.json

Freeze a reviewed protocol snapshot:

    oncoprecision research freeze-protocol --protocol docs/research/pathways/roi-anatomy/PROTOCOL.json --source-commit <full-git-sha> --rationale "..." --approver-role "Principal investigator"

Validate and register experiments through the evidence-bound bundle workflow:

    oncoprecision experiment validate-bundle --manifest experiments/study.manifest.json --bundle experiments/study.bundle.json --intake-run-dir runs/dataset-intake --source-dir data --repo-root .
    oncoprecision experiment register-verified --manifest experiments/study.manifest.json --bundle experiments/study.bundle.json --intake-run-dir runs/dataset-intake --source-dir data --repo-root .
    oncoprecision experiment start-verified --manifest experiments/study.manifest.json --bundle experiments/study.bundle.json --intake-run-dir runs/dataset-intake --source-dir data --repo-root . --run-id study-v1-run-001 --runner local-research-runner --host-class linux-x86-64
    # The pathway-specific runner writes result-report.json and its artifacts.
    oncoprecision experiment record-results --experiment-id study-v1 --result-report runs/study-v1-run-001/result-report.json --run-root runs/study-v1-run-001
    oncoprecision experiment verify-results --experiment-id study-v1 --result-report runs/study-v1-run-001/result-report.json --run-root runs/study-v1-run-001
    oncoprecision experiment verify --experiment-id study-v1

The execution/evidence contract validates provenance and bytes; it does not implement model training/inference or determine scientific truth. See docs/research/EXPERIMENT_BUNDLE_CONTRACT.md, docs/research/EXPERIMENT_EXECUTION_CONTRACT.md and docs/decisions/ADR-0026-verified-experiment-execution-and-result-evidence.md.

Malignancy remains BLOCKED until lesion-to-specimen pathology linkage is approved. See docs/research/RESEARCH_PATHWAY_METHODS.md and SOURCE_AUDIT_AND_RETRIEVAL.md.

## Deterministic synthetic pathway execution

The first executable adapter is deliberately limited to the synthetic dataset-intake/governance pathway. It loads an allowlisted runner contract from the hash-bound experiment configuration, revalidates the bundle, evaluates bundle/config/split/endpoint/intake assertions, writes a deterministic runner summary and the MVP-0B.2 result report, then records and re-verifies the result evidence:

    oncoprecision experiment run-pathway --manifest experiments/study.manifest.json --bundle experiments/study.bundle.json --intake-run-dir runs/dataset-intake --source-dir data --repo-root . --run-id study-v1-run-001 --host-class windows-x86-64 --run-root runs/study-v1-run-001 --registry .oncoprecision/experiments.sqlite3

The runner ID and assertion list come from the frozen config; no arbitrary module or command can be executed. The output is a software assertion fraction, not model/diagnostic/clinical/physical performance. A recorded run with assertion failures is still retained for audit and returns a non-zero CLI code. See docs/research/PATHWAY_EXECUTION_ADAPTER_CONTRACT.md and ADR-0027.

## Persisted intake verification

Every new dataset-intake run writes `run_integrity_manifest.json` and then writes `intake_report.json` as the final completion marker. The independent verifier reopens the persisted bundle; it does not rerun DICOM processing.

Verify internal run integrity:

```powershell
oncoprecision intake verify-run `
  --run-dir ".\runs\dataset-intake" `
  --output-json ".\runs\verification-report.json"
```

Also compare the current source-folder inventory (SHA-256, byte size and duplicate multiplicity):

```powershell
oncoprecision intake verify-run `
  --run-dir ".\runs\dataset-intake" `
  --source-dir ".\data" `
  --output-json ".\runs\verification-report.json"
```

Exit codes: `0` for `VERIFIED` or `VERIFIED_WITH_WARNINGS`; `1` for `FAILED`; `2` for `INCOMPLETE` or `NOT_VERIFIABLE`. Without `--source-dir`, source correspondence is `NOT_REQUESTED` and a warning is emitted: the verifier establishes internal consistency of the stored run, not correspondence with the current DICOM source directory. The local SHA-256 sidecar is unsigned and mutable; it does not provide authenticity against an actor able to rewrite the entire run, nor prove de-identification, clinical validity or regulatory conformity. See `docs/architecture/MVP_0A_RUN_INTEGRITY_CONTRACT.md`.

## Foundation contract validation

Validate a machine-readable Dataset, Image, Task, Experiment or Result contract:

    oncoprecision validate-contract --input path/to/contract.json
    oncoprecision validate-contract --input path/to/contract.json --contract-type IMAGE --output-json validation-report.json

The command validates against locally packaged JSON Schema Draft 2020-12 resources and applies cross-field checks. Duplicate JSON keys and non-finite numeric values are rejected. Exit code 0 means PASS; exit code 2 means invalid or unreadable input. Reports intentionally omit contract values and absolute paths.

PASS means structural/software contract conformance only. It does not grant data-use rights, establish task/dataset scientific compatibility, verify patient identity, approve a reference standard, train a model or establish clinical/physical validity. See `docs/contracts/README.md`.


### Emit contracts from intake

Add `--emit-contracts` to the normal `oncoprecision intake` command to write validated Dataset, Image and Task v1 contracts into the run directory. Optional evidence booleans and SHA-256 references are supplied through `--contract-evidence-json`; the identity-key version label is supplied separately with `--identity-key-version`. Rights and eligibility remain fail-closed. The command returns exit code 2 when contract generation or validation fails, while retaining the AIME intake evidence.
