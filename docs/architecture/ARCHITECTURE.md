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
