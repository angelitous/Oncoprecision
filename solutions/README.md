# OncoPrecision — Solutions & Evidence Ledger

This directory is the delivery index for the complete MVP 0.1, not a second or reduced MVP. The authoritative scope remains in the product build specification, P0–P15 phase instructions, master integration plan, architecture, validation matrix and execution backlog.

## What belongs here

Every meaningful implementation/research delivery receives a solution record:

- MVP phase and integrated runtime work;
- source/dataset acquisition and audit;
- DICOM/AIME, scanner, image QC and physics/phantom analysis;
- ROI, BCQE, NVCE, MLLE, detection and other task-specific experiments;
- uncertainty/QC, evaluation, experiment execution and reproducibility;
- API, local viewer, deployment, security and hospital technical-evaluation releases;
- tests, benchmarks, generated results, plots, metrics and acceptance evidence.

The record must link the canonical source code and tests; it should not copy Python source files into this directory just to make the directory look populated.

## Required delivery structure

Use this structure:

solutions/
  README.md
  templates/
    DELIVERABLE.md
  hospital-prototype/
    README.md
  mammo-mx-b0-privacy-derivation/
    README.md
  workstream/
    deliverable-or-run-id/
      README.md
      result.json
      metrics.csv
      artifacts/
      logs/

For a complete run, preserve raw machine-readable outputs when useful and provide a human-readable interpretation. Include exact commands and environment, not only screenshots or a chat summary.

## Mandatory solution record

Copy templates/DELIVERABLE.md and complete:
1. status: PLANNED / IN_PROGRESS / ENGINEERING_TESTED / RESEARCH_EVALUATED / EXTERNALLY_EVALUATED / COMPLETE;
2. product phase and acceptance criteria;
3. branch, PR and exact source commit;
4. dataset/source, exact release/version, license and attribution;
5. protocol, patient/block split and reference-standard identifiers;
6. environment, configuration, seeds and exact commands;
7. test/CI workflow URLs, exact-head status and test denominators;
8. result files, SHA-256 hashes, metrics, units, denominators, CIs and exclusions;
9. deviations, warnings, limitations and next gate;
10. hospital-evaluation instructions and explicit intended-use boundary.

A result is INCOMPLETE if the code commit, input/source identity, protocol or result artifact cannot be reproduced.

## Publication rules

- Publish all code and generated results that are publishable under their source terms.
- For public datasets, preserve source URL/DOI, exact release/version, required attribution/license text and checksums. Re-host files in GitHub when redistribution is allowed and the asset size/storage model is reasonable.
- For large datasets/checkpoints, use a suitable GitHub Release or Git LFS arrangement where available. If they are too large or the preferred storage is not suitable, publish the exact retrieval command, source/version, checksums and storage location. Do not silently omit them.
- Keep authentication tokens, passwords, private signing keys and HMAC/identity secrets out of Git. This is a security boundary, not a reason to omit ordinary public source/result data.
- Do not commit files whose license/redistribution status has not been checked. Public accessibility alone does not prove unrestricted redistribution.

## Current solution index

### Hospital-facing integrated prototype

Status: IN PROGRESS — full MVP 0.1 scope. The owner selected an integrated product, API-first local/hybrid delivery, with speed as the execution priority. This is an implementation strategy, not a reduction of the MVP.

- Product specification: ../docs/product/MVP_0_1_BUILD_SPEC.md
- Phase instructions: ../docs/product/MVP_PHASE_INSTRUCTIONS_P0_P5.md, ../docs/product/MVP_PHASE_INSTRUCTIONS_P6_P10.md, ../docs/product/MVP_PHASE_INSTRUCTIONS_P11_P15.md
- Integration sequence: ../docs/integration/MASTER_CONSOLIDATION_PLAN.md
- Current implementation: ../docs/STATE.md
- Acceptance matrix: ../docs/validation/MASTER_VALIDATION_MATRIX.md
- Work queue: ../docs/product/MVP_EXECUTION_BACKLOG.md

### Mammo-MX B0 privacy/derivation pilot

Status: TECHNICAL DERIVATION PUBLISHED; VISUAL SCREEN CLEAR PENDING GOVERNANCE.

- Secure derivation report: ../reports/research/mammo_mx/b0/aime_b0_derivation-20261215-210101.json
- Pixel privacy validation aggregate: ../reports/research/mammo_mx/b0/aime_b0_pixel_privacy_validation-20261215-213026.json
- Reviewer clarification summary: ../reports/research/mammo_mx/b0/aime_b0_pixel_privacy_submission-summary-20261216-032442.json
- Derivation source commit: 6a7491e0ce9e1f67317f6df98153737a2ec15f0f
- The B0 work is a pilot, not a detector training cohort.
- Patient linkage remains unresolved/not inferred, and independent governance/authorization remains pending. No training eligibility is implied.

## Delivery quality rule

Do not report complete because a class imports, a test fixture passes, a module appears in a registry or an image is visible. Completion requires the phase acceptance criteria, exact source/result lineage, appropriate reference evidence and honest limitations. Synthetic tests are necessary software evidence but do not replace research, physical or clinical validation.
