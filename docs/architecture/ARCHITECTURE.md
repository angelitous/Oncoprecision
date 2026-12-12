# Reference architecture v0.1

## Research-stage design
Use a modular monolith with explicit contracts. Do not introduce microservices before deployment needs justify them.

## Flow
1. DICOM ingestion reads pixels and PHI-minimized metadata.
2. Image profiling describes matrix/acquisition properties without modifying source pixels.
3. Anatomy distinguishes valid-pixel, whole-breast, tissue-composition and lesion representations.
4. Detection analyzes full images or controlled multiscale tiles; ROI is context, never an absolute exclusion boundary.
5. Malignancy classification runs only on pathology-linked cohorts.
6. Uncertainty/QC evaluates each stage and emits task-specific decisions.
7. Experiment manifests bind code, data, split, configuration and model version.
8. Research reporting presents results and limitations.

## Stage contract
Every stage reports its name, algorithm/model version, parameters, result, QC report, warnings/failure reason and source/transform provenance. Source pixels are immutable; transforms produce derived arrays.

## QC semantics
- PASS: technical checks for this stage passed, not proof of clinical correctness.
- WARNING: a non-critical limitation exists.
- REVIEW_REQUIRED: reference comparison or expert review is required.
- ABSTAIN: do not emit a conclusive downstream interpretation.

A mask can be structurally valid but anatomically unverified.

## Hybrid runtime target
Local institutional inference; optional central control plane for version/configuration management and authorized aggregate telemetry. No PHI/images exported by default.

## Deferred
Multiframe/DBT, DICOMweb/PACS, four-view relational models, production GPU serving, continual learning and clinical reporting require separate requirements and validation.


## Execution, persistence and compute boundaries

The GitHub repository is the source of truth for software, tests, workflows, ADRs, protocols and non-identifying manifests. It is not the data lake or a persistent database host.

- **CI/control:** GitHub Actions runs lint, packaging, synthetic fixtures, unit tests and integration tests. When database-backed functionality is implemented, a temporary PostgreSQL service may be started for CI. CI artifacts must not contain PHI, DICOM or restricted research data.
- **Persistent relational data:** PostgreSQL is the preferred relational candidate to evaluate when an actual use case requires persistent structured metadata, annotation references, cohort records or experiment registry; neither the database engine nor hosting provider is finally selected yet. Its persistent deployment must be local, institutional or externally hosted with access control, backup, encryption and a documented cost/residency assessment. Do not add a production database to the current foundation pre-emptively.
- **Image/data artifacts:** DICOM, pixel arrays, derived images, masks, datasets and checkpoints live in approved external or institutional storage, never in Git. Store only non-identifying manifests, hashes and provenance in the repository.
- **Compute:** use CPU for ingestion, QC, deterministic preprocessing and modest experiments. Use a local, institutional or external GPU environment for workloads whose measured resource requirements justify it. GitHub Actions orchestrates and verifies; standard runners are not assumed to provide persistent GPU training.
- **Hybrid deployment:** local/institutional inference remains the default target. Central management and aggregate telemetry are optional, authorized and non-identifying by default.

The provider for persistent PostgreSQL, object storage and GPU compute is deliberately deferred until workload, privacy, residency, licensing, backup, availability and cost requirements are measured. See the Integrated Development Framework and ADR-0002.
