# Data governance

## Git boundary
Git stores source, documentation, synthetic unit-test fixtures and non-identifying manifests only. Never commit DICOM, patient CSVs, patient keys, original patient identifiers, original Study/Series/SOP Instance UIDs, identifiable screenshots, restricted weights or absolute data paths.

## Dataset registry
Every external dataset must have a registry record with a stable internal dataset ID, source/institution, version, acquisition/download date where verified, license identifier/reference, modality, cohort description, annotation schema, documentation reference, version hash, validation state, separate academic/commercial use permissions, rights holder, permitted-use scope, redistribution conditions, research restrictions, consent/ethics states, de-identification state, authorization date/evidence reference and intake responsibility. Unknown values remain UNKNOWN; the registry must not infer licenses, cohort sizes or rights.

## Intake and identity
- Directory scanning hashes complete file bytes using SHA-256 and collapses exact-content duplicates into one manifest entry with an occurrence count.
- PatientID is pseudonymized with keyed HMAC-SHA256 and an explicit namespace; issuer context is included. Study, Series and SOP Instance UIDs are pseudonymized independently.
- The secret key is supplied outside Git (for example through `ONCOPRECISION_IDENTITY_KEY`) and must contain at least 32 bytes. A key change intentionally changes internal pseudonyms.
- Manifests contain file hashes and pseudonymous internal references, never raw paths or original identifiers. Files are matched again by content hash when a run is reconstructed.
- Missing identifiers remain missing. A pseudonym is a linkage token, not proof of anonymity.

## DICOM and pixel privacy
Tag-presence reporting records only field names/counts, never values. Private tags are detected, not automatically removed. Burned-in text, overlays, presentation objects, structured reports and associated documents require separate inspection. DICOM tag filtering alone cannot certify pixel-level de-identification. Governance remains REVIEW_REQUIRED until an institutionally appropriate privacy review is complete.

## Licensing and use gates
Academic and commercial permissions are separate typed fields. Admission is ACCEPTED only when required rights and privacy evidence is explicit; an affirmative denial is REJECTED; missing or ambiguous evidence is REQUIRES_REVIEW. Consent and ethics must be approved or explicitly NOT_APPLICABLE, and de-identification must be verified for research or explicitly identify synthetic no-patient data. The software records declarations but does not authenticate the underlying documents or institutional approval. Do not train, publish, redistribute or commercialize dataset-derived artefacts until the exact license, provenance and institutional approvals have been checked.

## Logs and telemetry
Do not log patient identifiers, dates of birth, accession numbers, original DICOM UIDs, raw paths or pixel data. Use random run IDs and aggregate statistics. Exception summaries expose the exception type/code only. Central telemetry is opt-in and non-identifying by default.

## Incident response
If PHI/restricted data enters Git, CI or artifacts, stop publication, restrict access, preserve evidence and follow the institution's incident process. Deleting a Git file does not erase historical clones or caches.


## Dataset admission contract and study dossiers

The controlled-folder pipeline uses the explicit admission states ACCEPTED, REJECTED and REQUIRES_REVIEW. Only ACCEPTED datasets pass the AIME pixel-processing gate. A missing rights holder, scope, redistribution/research restriction, authorization date/reference, intake owner, consent/ethics decision or de-identification state is never interpreted as approval. Existing registry records that predate these fields are read with UNKNOWN defaults and therefore require review.

Each unique source SHA-256 receives a processing disposition and reason codes. Failed DICOM objects remain linked to their source hash and pseudonymous hierarchy; other images continue. Per-study dossiers group only on the HMAC patient/study pair; absent study linkage produces an individual unlinked dossier. Derived representations retain their own hashes and transform provenance.

Scanner class profiles do not establish unique physical device identity or physical QA. Technical QC rules are versioned and distinguish informational findings, warnings and hard failures. None of these outputs establishes diagnostic image quality, clinical validity or anonymization.
