# Data governance

## Git boundary
Git stores source, documentation, synthetic unit-test fixtures and non-identifying manifests only. Never commit DICOM, patient CSVs, patient keys, study/series/instance UIDs, identifiable screenshots, restricted weights or absolute data paths.

## Dataset intake
1. Verify source, version, DOI/record and license.
2. Read data dictionary and annotation definitions.
3. Verify patient/exam/image linkage.
4. Record aggregate counts and missingness without logging identifiers.
5. Inspect DICOM tags and PixelData decoding on a controlled sample.
6. Identify duplicates, multiframe and unsupported transfer syntaxes.
7. Create a manifest with hashes, provenance and aggregate counts.
8. Store data outside Git with access controls and backup.

## Privacy and access
Use data with an appropriate research/legal basis and required approvals. De-identification does not eliminate re-identification risk. Apply least privilege, encryption, access logs, retention/deletion and incident response. Pseudonymized data remain sensitive if relinking is possible.

## Licensing
Track dataset, code, dependencies and pretrained-weight licenses separately. A dataset license does not automatically authorize commercial use, redistribution or clinical deployment of derived weights.

## Logs and telemetry
Do not log patient identifiers, dates of birth, accession numbers, DICOM UIDs, raw paths or pixel data. Use random run IDs and aggregate statistics. Central telemetry is opt-in and non-identifying by default.

## Incident response
If PHI/restricted data enters Git, CI or artifacts, stop publication, restrict access, preserve evidence and follow the institution's incident process. Deleting a Git file does not erase historical clones or caches.
