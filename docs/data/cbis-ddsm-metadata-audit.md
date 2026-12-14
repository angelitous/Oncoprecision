# CBIS-DDSM metadata-only audit

**Status:** implemented and synthetic-tested as a source metadata audit. It is not a DICOM, ROI-mask, contour or pathology importer, and it does not make CBIS-DDSM eligible for model training.

## Purpose

The source exposes four case-description CSVs: mass training, mass test, calcification training and calcification test. The current adapter verifies their declared columns, patient_id token semantics, laterality/view consistency for training rows, source-relative path safety, exact CSV byte hashes and participant overlap across the source-provided train/test tables.

CBIS-DDSM is a digitized screen-film dataset converted to DICOM; it is not native FFDM. TCIA's participant-level records must be used as the split unit rather than the multiple DICOM PatientID values. General ROI locations and the mass-specific ROI refinement are not universal, adjudicated lesion contours. Case-level pathology values are not histopathology evidence for each finding unless exact lesion, image, participant and specimen correspondence is separately demonstrated.

## Inputs

- A local AIME DatasetRecord for dataset ID cbis-ddsm, version TCIA_COLLECTION_V1_2017-09-14, accepted and bound to the source's recorded CC BY 3.0 terms after independent local review.
- External data root containing the four source CSVs.
- External local identity-key file containing at least 32 cryptographically random bytes. The key never enters Git or the audit report.
- External empty output directory.

The source CSV patient_id column contains a participant token such as P_00038. The adapter derives a keyed HMAC from that token. For training rows only, it separately parses the case prefix from image file path (for example Mass-Training_P_00038_LEFT_CC) and checks that the source kind, split, participant token, side and view agree with the table and columns. Test annotation/path fields remain uninterpreted; only the P_##### token is read to check participant leakage. Raw source participant tokens and unhashed identifiers are never written to the report. The token-to-DICOM PatientID crosswalk remains an independent, unresolved gate.

## Run on Windows PowerShell

Create an identity key once and store it outside the repository and source data:

~~~powershell
$keyPath = "D:\OncoPrecisionSecrets\cbis-ddsm-identity.key"
New-Item -ItemType Directory -Force (Split-Path $keyPath) | Out-Null
$key = [byte[]]::new(32)
[Security.Cryptography.RandomNumberGenerator]::Fill($key)
[IO.File]::WriteAllBytes($keyPath, $key)
~~~

Run the four-table audit:

~~~powershell
py -3 scripts/cbis_ddsm.py --data-root "D:\OncoPrecisionData\CBIS-DDSM" --dataset-record "D:\OncoPrecisionData\governance\cbis-ddsm.dataset-record.json" --mass-train-csv "D:\OncoPrecisionData\CBIS-DDSM\mass_case_description_train_set.csv" --mass-test-csv "D:\OncoPrecisionData\CBIS-DDSM\mass_case_description_test_set.csv" --calc-train-csv "D:\OncoPrecisionData\CBIS-DDSM\calc_case_description_train_set.csv" --calc-test-csv "D:\OncoPrecisionData\CBIS-DDSM\calc_case_description_test_set.csv" --identity-key-file $keyPath --output-dir "D:\OncoPrecisionResults\CBIS-DDSM-metadata-audit"
~~~

The output is cbis_ddsm_metadata_audit.json. Preserve the source release, acquisition manifest, AIME evidence and audit report together in the access-controlled research workspace. Do not upload the key or source cohort to Git.

## What is audited and what is not

| Area | Current behavior |
|---|---|
| Four description files | Required; exact file SHA-256 and row counts recorded. |
| Training participant token | Parsed, checked against mass/calc and training split identity, then converted to keyed HMAC. |
| Training laterality/view | Compared with the side/view embedded in the source patient token. |
| Training image/crop/ROI paths | Checked for absolute paths and traversal; not opened. |
| Source train/test participant overlap | Checked across mass and calc description files by HMAC participant group. |
| Test annotations/pathology/paths | Not interpreted; only the participant token is read for leakage checking. |
| DICOM PatientID crosswalk and image bytes | Not checked. |
| ROI mask geometry, rasterization and annotation truth | Not checked. |
| Lesion/specimen/pathology linkage | Not checked. |
| Native FFDM equivalence | Not claimed; the source is digitized film. |

The adapter returns training_eligible=false deliberately. Even if the source train/test participant tokens are disjoint, the source DICOM PatientID crosswalk, DICOM integrity and image mapping must still be verified before any patient-level split or model training. ROI/localization references, pixel masks and pathology labels remain separate task-specific reference standards.

## Next admission gates

1. Reconstruct and verify the participant-to-DICOM PatientID crosswalk from the authoritative TCIA manifest/metadata.
2. Hash and inspect source DICOM files, image geometry, pixel integrity and exact description-to-DICOM mapping.
3. Verify ROI/mask coordinate origin, orientation, contour/ROI semantics and class-specific reference quality on a sample reviewed by qualified readers.
4. Determine which findings have exact lesion-image-participant-specimen pathology linkage; do not spread a case pathology label to every finding.
5. Freeze an independent CBIS-DDSM protocol and patient partition; report digitized-film domain results separately from native FFDM.

The generic detector and U-Net engines cannot bypass these source-specific gates.
