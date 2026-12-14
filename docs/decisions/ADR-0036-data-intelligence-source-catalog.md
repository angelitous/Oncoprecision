# ADR-0036 — Unified data-intelligence catalog and dataset admission CLI

**Status:** Accepted  
**Date:** 2026-12-14

## Context

OncoPrecision already has a typed AIME dataset-governance record, file/pixel hashing, HMAC hierarchy, DICOM ingestion, source-specific Mammo-MX and VinDr-Mammo audits, canonical spatial/mask manifests and a task/dataset compatibility registry. A single discovery/admission interface was missing. Without it, a dataset could be visible in the compatibility registry as a candidate while its source importer was absent, source metadata was not audited, or its AIME admission record remained unresolved.

The foundation must support Mammo-MX, VinDr-Mammo, CBIS-DDSM and INbreast without merging image-level reader labels, spatial annotations, pixel masks or histopathology. It must also keep local expert-mask and phantom sources visible without pretending they are public datasets.

## Decision

1. Add `dataset_source_profiles.json` as the source-specific registry for source identity, release, modality/domain, image formats, annotation families, access/rights state, patient-linkage policy, adapter availability, required evidence and known limitations.
2. Bind each external profile to one or more `source_audit_registry.json` record IDs. The catalog checks that referenced records exist and that at least one primary source record matches the profile URL and identifier. Local cohorts and physical phantom protocols carry no external dataset-source record and remain governed by their own dossier/protocol.
3. Compose the source profiles with the existing task/dataset compatibility registry. Every task binding preserves its own required evidence gates and blocked states.
4. Require a source-adapter implementation state. `NOT_IMPLEMENTED`, `IMPLEMENTED_AUDIT_ONLY` and `NON_ML_PHYSICAL_MEASUREMENT` cannot be promoted into training-ready status by operator-supplied evidence.
5. Require an accepted AIME `DatasetRecord` for an executable cohort. The source profile does not grant rights or institutional authorization. Version mismatches block admission; unpinned candidate source versions remain blocked while their adapter is unavailable.
6. Evidence values are satisfied only by the literal boolean `true`. Missing, string, numeric or other truthy values do not open a gate.
7. Add the `oncoprecision-data` CLI with `catalog` and `eligibility` commands through a project console-script entry. No production dependency is added.
8. Keep data downloads, raw DICOM, participant crosswalks, identity keys, DUA documents and local authorization evidence outside Git.

## Consequences

- All sources can be discovered from one interface while remaining task-specific.
- Mammo-MX density labels cannot be used as tissue masks or histopathology.
- VinDr-Mammo remains audit-only until verified patient-level linkage is available; registered-user DUA requirements are represented as restricted access, not open or credentialed access.
- CBIS-DDSM requires participant-level linkage because DICOM PatientIDs are not unique participants. Digitized-film domain and imperfect ROI semantics remain explicit.
- INbreast is not assigned a permissive license by inference; written reuse terms must be confirmed.
- CBIS-DDSM and INbreast remain blocked until source-specific importers and annotation adapters are implemented.
- `READY_FOR_TASK_ADAPTER` is a data-preparation gate only. It does not establish clinical validity, model performance or permission for patient care.
- Source records reviewed in a browser without retained raw bytes do not receive a fabricated source-content hash.
