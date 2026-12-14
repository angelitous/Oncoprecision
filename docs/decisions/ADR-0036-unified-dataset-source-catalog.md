# ADR-0036 — Unified dataset source catalog and task admission

**Status:** Accepted for implementation  
**Date:** 2026-12-14

## Context

OncoPrecision already has distinct subsystems for AIME dataset governance, DICOM ingestion, source-specific Mammo-MX and VinDr-Mammo audits, canonical spatial and mask manifests, and task/dataset compatibility. Duplicating those systems would fragment provenance and create competing admission decisions.

The remaining gap is a single discovery/preflight layer that binds each source to its release, access/rights state, annotation families, patient-linkage policy, source adapter state, compatible tasks and required evidence. A task cannot safely use a source merely because the source is named in a compatibility registry.

## Decision

1. Keep source-specific auditors, AIME intake/governance, canonical spatial/mask contracts and task compatibility as the authoritative specialized subsystems.
2. Add a versioned dataset source-profile registry with exactly one profile per dataset in the compatibility registry.
3. Add a unified catalog loader that validates profile coverage and exposes the task bindings and source limitations without copying or rewriting underlying annotations.
4. Add a fail-closed eligibility evaluator that composes:
   - declared task/dataset compatibility;
   - actual source-adapter implementation state;
   - AIME `DatasetRecord` admission;
   - source release/version pinning; and
   - explicit source- and task-level evidence gates.
5. Only literal boolean `true` satisfies a required evidence gate. Truthy strings, integers and absent fields do not.
6. Distinguish `IMPLEMENTED_TASK_READY`, `IMPLEMENTED_AUDIT_ONLY`, `NOT_IMPLEMENTED` and `NON_ML_PHYSICAL_MEASUREMENT` adapter states. Audit availability never means training readiness.
7. Add a separate `oncoprecision-data` CLI for catalog discovery and task/dataset eligibility preflight.
8. Preserve the ordering invariant: verified patient-level linkage and frozen patient partitions must precede crops, tiles, patches or augmentation.
9. Do not download external dataset files through the catalog. Data acquisition and evidence review remain governed by source-specific procedures and external approvals.

## Source dispositions

- Mammo-MX: existing auditor; reader density D1-D4 and BI-RADS B0-B6 remain separate image-level endpoints. D1-D4 are not tissue masks.
- VinDr-Mammo: existing source audit remains audit-only for training until legitimate longitudinal patient-level linkage, DUA, local authorization and task reference gates pass.
- CBIS-DDSM: candidate source for lesion ROI/localization, segmentation and a carefully audited pathology-linked subset. Digitized film remains a separate domain; participant crosswalk and source-specific adapters are required.
- INbreast: candidate source for spatial lesion localization/contours. Exact rights terms, release, DICOM/XML mapping, coordinate semantics, patient linkage and explicit negative policy require audit before source-specific adapter implementation.
- Local expert-mask cohort: canonical mask-artifact validator can consume supplied adjudicated masks; annotation creation and cohort admission are separate activities.
- Phantom acquisitions: physical/metrology evidence only, not a patient-image ML dataset.

## Consequences

- Dataset discovery and preflight have one shared interface, while the existing specialized validators remain authoritative for bytes, image semantics and annotation artifacts.
- Candidate status does not imply access permission, legal rights, AIME admission, reference-standard validity, model training eligibility or clinical authorization.
- CBIS-DDSM and INbreast remain blocked from execution until their source adapters are implemented and tested with source-reconciled evidence.
- VinDr-Mammo remains audit-only where patient linkage is not established.
- Synthetic tests establish software-contract behavior only. They do not authenticate a DUA, license, ethics decision, de-identification or real cohort.
- Derived image data must carry parent image and transform provenance, and no crop/tile/augmentation may precede patient-grouped split freezing.

## Implementation

`src/oncoprecision/datasets/catalog.py`, `src/oncoprecision/datasets/catalog_cli.py`, `docs/research/registry/dataset_source_profiles.json`, `tests/test_data_intelligence_catalog.py` and `docs/research/DATA_INTELLIGENCE_FOUNDATION.md`.

The `oncoprecision-data catalog` command lists governed source profiles and compatible task bindings. The `oncoprecision-data eligibility` command returns the decision and missing gates for a requested source/task pair.
