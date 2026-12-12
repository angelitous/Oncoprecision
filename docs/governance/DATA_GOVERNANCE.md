# Data governance

## Git boundary
Git stores source, documentation, synthetic unit-test fixtures and non-identifying manifests only. Never commit DICOM, patient CSVs, patient keys, original patient identifiers, original Study/Series/SOP Instance UIDs, identifiable screenshots, restricted weights or absolute data paths.

## Dataset registry
Every external dataset must have a registry record with a stable internal dataset ID, source/institution, version, acquisition/download date where verified, license identifier/reference, modality, cohort description, annotation schema, documentation reference, version hash, validation state and separate academic/commercial use permissions. Unknown values remain `UNKNOWN`; the registry must not infer licenses, cohort sizes or rights.

## Intake and identity
- Directory scanning hashes complete file bytes using SHA-256 and collapses exact-content duplicates into one manifest entry with an occurrence count.
- PatientID is pseudonymized with keyed HMAC-SHA256 and an explicit namespace; issuer context is included. Study, Series and SOP Instance UIDs are pseudonymized independently.
- The secret key is supplied outside Git (for example through `ONCOPRECISION_IDENTITY_KEY`) and must contain at least 32 bytes. A key change intentionally changes internal pseudonyms.
- Manifests contain file hashes and pseudonymous internal references, never raw paths or original identifiers. Files are matched again by content hash when a run is reconstructed.
- Missing identifiers remain missing. A pseudonym is a linkage token, not proof of anonymity.

## DICOM and pixel privacy
Tag-presence reporting records only field names/counts, never values. Private tags are detected, not automatically removed. Burned-in text, overlays, presentation objects, structured reports and associated documents require separate inspection. DICOM tag filtering alone cannot certify pixel-level de-identification. Governance remains REVIEW_REQUIRED until an institutionally appropriate privacy review is complete.

## Licensing and use gates
Academic and commercial permissions are separate typed fields. An unknown license or permission produces REVIEW_REQUIRED; it is not interpreted as permission. Do not train, publish, redistribute or commercialize dataset-derived artefacts until the exact license, provenance and institutional approvals have been checked.

## Logs and telemetry
Do not log patient identifiers, dates of birth, accession numbers, original DICOM UIDs, raw paths or pixel data. Use random run IDs and aggregate statistics. Exception summaries expose the exception type/code only. Central telemetry is opt-in and non-identifying by default.

## Incident response
If PHI/restricted data enters Git, CI or artifacts, stop publication, restrict access, preserve evidence and follow the institution's incident process. Deleting a Git file does not erase historical clones or caches.
