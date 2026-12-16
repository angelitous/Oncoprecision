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


## Local pixel privacy review

After the metadata derivative is created, `scripts/windows/Run-MammoMxSecureDerivation.ps1` ensures the optional `python-gdcm>=3.2.6,<3.3` decoder is installed if necessary and runs `scripts/create_mammo_mx_pixel_privacy_review.py gallery` against the derived copies. This is required because the source B0 images use JPEG Lossless SV1. The tool decodes only the derived PixelData for local viewing, creates two display mappings per image, and opens through `pixel_privacy_review/index.html`. The PNG and HTML directory remains under LocalAppData and outside Git.

The reviewer must open every image at full resolution and record burned-in text, direct identifiers, other identifying information, and whether any proposed redaction would risk breast tissue or clinical content. Exported review JSON must be saved locally. Validate and publish only the aggregate summary with:

    & .\\scripts\\windows\\Publish-MammoMxPixelReview.ps1 -ReviewJson "C:\\path\\to\\aime_b0_pixel_privacy_review.local.json" -DerivedRoot "C:\\Users\\<user>\\AppData\\Local\\OncoPrecision\\forensics\\mammo_mx\\17740027-b0\\derived\\<exact-derived-folder>"

The publisher checks the reviewer attestation and exact image set against the local `derivation_manifest.local.json`. It commits only the aggregate counts. Reviewer identity, authorization reference, notes, per-image pseudonyms, PNGs, HTML and DICOM remain local.

A complete visual screen does not automatically set `PatientIdentityRemoved=YES`, does not prove full DICOM PS3.15 Clean Pixel Data conformance, and does not establish consent, ethics, source rights, patient linkage or institutional authorization. Any `YES` or `UNCERTAIN` response must remain blocked until a separate, clinically safe redaction/second-review protocol is applied. No automatic masking is performed.


## Additional fail-closed checks

The source DICOM basename set must equal the complete B0 ImageID set in Metadata.csv, not merely be a subset. The operation rejects extra or missing B0 rows, duplicates, non-B0 labels, unsupported SOPs, inconsistent dimensions, and available DICOM laterality/view fields that disagree with the CSV. The derivative is written to a sibling staging directory and promoted atomically only after all 20 images, the reduced CSV, hashes, manifest and aggregate report have passed checks.

Standard terminology UIDs (`CodingSchemeUID`, `ContextUID`, `MappingResourceUID`) are preserved so coded terminology references are not broken. `ContextGroupExtensionCreatorUID` is removed because it can identify a creator. Only `PatientIdentityRemoved=NO` and the fixed `DeidentificationMethod` string are retained from group 0012; other clinical-trial metadata is removed. The report separately counts all removed `InstanceCreatorUID` elements and the subset with invalid values.

The derivative explicitly makes no full DICOM IOD or PS3.15 conformance claim. The `technical_derivation=PASS` marker means only that the scripted transformation and its declared checks completed; it is not an admission, release, training or clinical authorization.


## Canonical Windows storage paths

The runner uses the acquisition adapter's canonical source root `%LOCALAPPDATA%\OncoPrecision\datasets\mammo_mx\17740027`, with the exact B0 files under `dicom\B0` and source `Metadata.csv` at the dataset root. It writes the per-dataset HMAC key, derived copies, local manifests, PNG previews and reviewer artifacts under the separate `%LOCALAPPDATA%\OncoPrecision\forensics\mammo_mx\17740027-b0` tree. `-SourceDataRoot`, `-ForensicsRoot` and `-MetadataCsv` can be explicitly supplied when the acquisition adapter used a custom data root.



## Acquisition context preservation

The Digital Mammography X-Ray Image IOD includes the Acquisition Context module as mandatory. The derivative therefore preserves `AcquisitionContextSequence (0040,0555)` and non-identifying numeric/coded content within it. It preserves `CodeValue (0008,0100)`, `CodingSchemeDesignator (0008,0102)` and their standard terminology UID references; free-text `CodeMeaning` is removed by the generic text minimization rule. Known administrative/person-identifying procedural sequences and attributes are removed specifically, while other acquisition context values are not discarded wholesale. This is a deliberate preservation rule, not a full IOD validator or conformance claim.


## Automatic verified B0 source acquisition

The canonical Windows runner first checks whether `Metadata.csv` exists and whether the B0 extraction contains exactly 20 files. If either is missing/incomplete, it calls the existing `scripts/acquire_mammo_mx.py --data-root <SourceDataRoot> --cohorts B0` adapter. That adapter verifies the Zenodo record metadata and file checksums, reuses already valid downloads, resumes safe partial downloads, CRC-checks the ZIP and safely extracts the B0 archive. The runner never requests B1–B6. If an explicit `-MetadataCsv` path is supplied and missing, the runner stops rather than silently substituting another file. Extra files are not deleted; the derivation fails closed unless the extracted B0 file set matches the exact 20 metadata ImageIDs.


## Controlled terminology safeguard

The derivation validates only coded contexts that remain in the derivative. The allowlist is (`DCM`, `SRT`, `SCT`, `LN`, `UCUM`, `NCI`, `SNM3`, `FMA`, `CPT`, `ICD10CM`, `RXNORM`, `RFC5646`). Unknown or missing designators in retained `AcquisitionContextSequence` content still fail with `UNRECOGNIZED_CODING_SCHEME_REQUIRES_REVIEW`; unrecognized schemes are not approved or reinterpreted. Preserved terminology UIDs are still syntax-validated. Optional workflow/procedure coded sequences are removed as a whole when not required by the B0 research labels.


Historical `99SDM` is not globally allowlisted. Earlier DICOM editions used it provisionally for the SNOMED DICOM Microglossary, while current PS3.16 states that it is no longer specified as a general Coding Scheme Designator. A path-specific historical exception requires its own IOD/context-group evidence and test; no blanket exception is made here.


## Coded Acquisition Context diagnostic

If source preflight stops with `UNRECOGNIZED_CODING_SCHEME_REQUIRES_REVIEW`, do not expand the allowlist by guessing. Run `scripts/windows/Run-MammoMxCodedContextAudit.ps1`. It reads DICOM headers only (`stop_before_pixels=True`) and publishes an aggregate report containing coding-scheme designators, standard sequence tag paths and counts. Code values, code meanings, UIDs, patient identifiers, filenames, source paths and PixelData are never exported. Review the designator and path against DICOM PS3.16 or the vendor codebook before changing the derivation allowlist. Missing or private designators remain blocked until independently resolved.


## Retained-versus-removed coded sequence policy

The coded-context preflight follows the same retention policy as the scrubber: it validates only sequences that survive into the derivative. It does not preflight content inside sequences already removed by the de-identification policy. In particular, the optional `ProcedureCodeSequence (0008,1032)` and workflow `RequestAttributesSequence (0040,0275)` are removed; `ReferringPhysicianIdentificationSequence (0008,0096)` is removed as a person-identification sequence. The latter identifies the patient's referring physician in DICOM PS3.3 C.3.4. The Procedure Code Sequence is Type 3 in the Common Study IE, and the Requested Procedure Code Sequence is Type 3 in the Requested Procedure module. The source audit identified unrecognized `AGFA` values only under those optional workflow/procedure paths and `SYSTEM` under the referring-physician identification path. These strings are not added to the allowlist. Regression tests confirm those subtrees are removed while mandatory Acquisition Context content remains and unknown schemes there still fail closed.
