# ADR-0021 — Explicit dataset admission evidence and study-level acquisition dossiers

**Status:** Accepted  
**Date:** 2026-12-12

## Context

The existing local intake already records source SHA-256 hashes, exact binary duplicates, HMAC pseudonymous patient/study/series/instance linkage, a fail-closed academic-use gate, AIME decoding, scanner characterization, basic image QC and derived-pixel lineage. The integrated command did not yet preserve a complete file-level disposition after a decode failure, emit a dedicated dossier per study, or express all governance evidence required for admission. The previous gate only checked license identity/reference, validation status and an academic-use permission.

A dataset may be legally or ethically restricted even when a license identifier is present. Missing consent/ethics/privacy state must not silently become approval. Conversely, a technical DICOM parse or an HMAC transform does not establish de-identification.

## Decision

1. Add explicit dataset governance fields for rights holder, permitted-use scope, redistribution conditions, research restrictions, consent status, ethics status, de-identification status, authorization date/reference and intake responsibility.
2. Use the existing registry contract and persist three explicit states:
   - ACCEPTED: every required declared evidence field is resolved and academic research use is explicitly allowed.
   - REJECTED: a rights/consent/ethics/privacy state is explicitly denied or the record is blocked.
   - REQUIRES_REVIEW: evidence is missing, unknown, incomplete or ambiguous.
3. Keep the gate before AIME pixel decoding. A synthetic no-patient-data fixture may explicitly state SYNTHETIC_NO_PATIENT_DATA; this does not authorize a real cohort.
4. Give each unique source-file hash an explicit processing outcome and stable reason codes. A failed object is isolated; its failure must not suppress sibling image results.
5. Build study dossiers using the keyed pseudonymous patient/study pair. If Study Instance UID linkage is absent, emit a per-instance dossier rather than inventing a study group.
6. Aggregate scanner class profiles without asserting a unique physical scanner identity. DICOM-declared values retain tag/unit lineage.
7. Version image technical QC rules and serialize stable rule IDs and severity. Boundary code occupancy is a technical warning only.
8. Persist per-study dossier JSON, a dossier manifest, scanner registry and a final intake report. The final report is written last and is the completion marker for the CLI run.

## Consequences

- The existing P1/AIME architecture is extended rather than duplicated.
- Existing registry records created before these fields were added deserialize with UNKNOWN defaults and therefore require review; they do not become accepted automatically.
- Software records declared authorization references but cannot authenticate the underlying license, ethics letter, consent record or institutional approval. Those must be reviewed outside the software.
- HMAC pseudonymization preserves controlled linkage and is not anonymization. Pixel-burned text, private tags, overlays and external documents require their own review.
- Synthetic fixtures can verify software behavior but cannot establish a real cohort's rights, privacy, technical distribution or clinical adequacy.
- Scanner metadata and technical QC do not establish physical detector calibration, diagnostic quality or clinical performance.