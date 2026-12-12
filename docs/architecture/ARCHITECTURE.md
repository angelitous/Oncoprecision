# Reference architecture v0.2

## Canonical full pipeline
The full module definitions, phases and honest implementation registry are maintained in [MASTER_PIPELINE_AND_PHASES.md](MASTER_PIPELINE_AND_PHASES.md). That document is the authoritative target architecture; this file defines software/runtime boundaries.

## Two connected engines
1. **Detection Intelligence:** full-field finding detection/localization, followed by separate pathology-linked malignancy classification.
2. **Validation & Assurance Intelligence:** acquisition/domain characterization, physics-aware evidence, anatomical integrity, uncertainty, QC, evaluation and traceability.

Both share AIME, image/domain profiling, provenance, experiment registry, QC contracts and deployment controls.

## Integrated paths
- Research/data governance → AIME → physics/scanner characterization → image-level QC.
- Anatomy path: valid-pixel mask → whole-breast/pectoral ROI → BCQE → NVCE → MLLE.
- Lesion path: full-field image/tiles → detection/localization → lesion candidates → pathology-linked malignancy classification when supported.
- Uncertainty & Integrity Engine and QC Orchestrator supervise every stage.
- Evaluation/benchmark and research interface expose intermediate results and evidence.

ROI is context, never an absolute exclusion boundary for lesion detection.

## Stage contracts
Every stage reports its name, algorithm/model version, parameters, result, QC report, warnings/failure reason and source/transform provenance. Source pixels are immutable; transformations create derived arrays.

## QC semantics
- PASS: technical checks for this stage passed; not proof of clinical correctness.
- WARNING: non-critical limitation exists.
- REVIEW_REQUIRED: reference comparison or expert review is required.
- ABSTAIN: do not emit a conclusive downstream interpretation.

QC is event/contract based and bounded, not an uncontrolled loop.

## Hybrid runtime
Local institutional inference; optional central management for signed model/configuration versions and authorized aggregate telemetry. No PHI/images exported by default.

## Persistence and compute boundaries
GitHub stores software, tests, workflows, ADRs, protocols and non-identifying manifests, not DICOM or PHI. GitHub Actions runs CI and synthetic tests; a PostgreSQL service in CI may be ephemeral. Persistent relational data, object storage and GPU compute require workload, security/residency, backup and cost assessment. Use CPU for ingestion/QC/small experiments and local/institutional/external GPU only when profiling justifies it.

## Deferred
Multiframe/DBT, DICOMweb/PACS, four-view relational models, production GPU serving, continual learning and clinical reporting require dedicated requirements and validation. Their location in the full pipeline is recorded in the master map.
