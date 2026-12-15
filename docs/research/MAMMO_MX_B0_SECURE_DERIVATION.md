# Mammo-MX B0 secure metadata derivation

**Status:** implementation under validation; the B0 output is a research-only derivative and is not cleared for external release or training.

## Scope

This pipeline is deliberately limited to the 20 locally acquired B0 mammography instances. It does not modify source DICOM, the source ZIP, or Metadata.csv. It creates a separate local output containing:

- pseudonymous DICOM filenames;
- DICOM instances with identified non-pixel metadata minimized;
- remapped study/series/instance UIDs with a dataset-local HMAC key;
- no private attributes;
- a reduced Metadata.deidentified.csv that preserves only image-level research labels and technical dimensions;
- an aggregate derivation report and a local derived-file integrity manifest.

The local HMAC key and derived DICOM are never committed. Only the aggregate report may be committed after the publisher verifies that exactly one JSON file is staged and the remote SHA matches the local commit.

## Transformation rules

1. Read only conventional single-frame digital mammography image storage SOP instances (MG).
2. Preserve source originals; write derived instances to a new directory that must not already exist.
3. Empty required Type 2 patient/study attributes; remove other Patient Module attributes.
4. Remove observed person/institution/device identifiers, descriptions, free-form comments, dates and times.
5. Remove all private attributes, including private creator reservations. No Safe Private option is claimed.
6. Remove the invalid optional InstanceCreatorUID (0008,0014); any other invalid UI value aborts derivation.
7. Remap instance, study, series and reference UIDs using HMAC-SHA-256 and the local 32-byte key, preserving DICOM class and transfer-syntax UIDs. The file-meta implementation UID is replaced with a new dataset-scoped UID.
8. Preserve the raw PixelData payload bytes. The payload is read to calculate an integrity hash, but pixels are not decoded or visually reviewed.
9. Emit a pseudonymous metadata CSV containing ImageID, StudyGroupID, Laterality, View, BIRADS, Breast Density, Rows and Columns. Patient age and original ImageID are excluded; density D and D0 normalize to UNKNOWN.
10. Never infer patient identity from filenames, study UIDs or nested PatientID values.

## Important status semantics

PatientIdentityRemoved is deliberately set to NO in the derived instances. This pipeline performs non-pixel metadata sanitization only. It does not claim conformance to the DICOM PS3.15 Basic Application Level Confidentiality Profile, nor does it claim complete de-identification.

BurnedInAnnotation=NO from the source remains an unverified source declaration. The derived images require independent visual review for burned-in text and recognizable visual features. No automated masking is performed because masking without a reviewed region could remove clinically relevant breast tissue.

Patient-level splitting remains blocked. The eight study groups in the B0 pilot do not prove that no patient has multiple studies. The nested PatientID locations must be understood and cross-study consistency independently established before a patient key is accepted.

The output is not training-eligible and not approved for clinical use. Dataset rights, privacy/legal basis, consent/ethics review and institutional authorization are separate admission gates that cannot be resolved by a code transformation.

## Operator command

Run from PowerShell in the local repository:

    & .\scripts\windows\Run-MammoMxSecureDerivation.ps1

The runner validates the repository and GitHub identity, preserves dirty working trees, creates or reuses a per-dataset HMAC key under %LOCALAPPDATA% with a user-only ACL, runs tests, derives the B0 copy, verifies the JSON safety flags, and publishes only the aggregate JSON. It verifies the remote branch head SHA before reporting success.

## Technical acceptance evidence

- 20 source DICOM files must match 20 metadata image IDs.
- 20 derived DICOM files must parse.
- all private attributes must be absent from derived files;
- Type 2 identifiers must be empty and identified optional attributes absent;
- all retained/remapped UIDs must be syntactically valid;
- file-meta SOP class and instance UIDs must match the data set;
- each derived PixelData payload SHA-256 must equal its source payload hash;
- metadata CSV must have 20 rows and no Patient Age or raw ImageID;
- source file hashes must remain unchanged;
- the aggregate report must state training_eligible=false, patient_linkage=UNRESOLVED_NOT_INFERRED, and pixel_visual_review=REQUIRED_NOT_PERFORMED.

Even if every technical acceptance check passes, pixel privacy, patient linkage, governance and research authorization remain independent release gates.
