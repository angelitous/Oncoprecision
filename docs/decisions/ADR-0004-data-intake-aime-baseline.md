# ADR-0004 — Data Intake, identity governance and AIME pixel semantics

- **Status:** Accepted for the reconstruction baseline
- **Date:** 2026-12-11
- **Scope:** P1 Data Intake & Governance and P2 AIME
- **Related:** ADR-0003; `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`; `docs/governance/DATA_GOVERNANCE.md`

## Context

The research pipeline needs reproducible cohort intake and a reliable distinction between source DICOM objects, decoded pixel arrays and display/algorithmic derivatives. An image that can be decoded is not automatically a supported 2D mammogram, a licensed research asset, de-identified, or suitable for downstream analysis.

The first supported acquisition path is conventional 2D digital mammography. DBT, multiframe, presentation-state and derived objects must be classified rather than silently coerced into the 2D path.

## Evidence used

- DICOM PS3.4, Table B.5, identifies separate Digital Mammography X-Ray Image Storage SOP Classes for Presentation (`1.2.840.10008.5.1.4.1.1.1.2`) and For Processing (`1.2.840.10008.5.1.4.1.1.1.2.1`); the standard separately identifies Breast Tomosynthesis Image Storage (`1.2.840.10008.5.1.4.1.1.13.1.3`): [DICOM PS3.4 — Standard SOP Classes](https://dicom.nema.org/medical/dicom/current/output/chtml/part04/sect_b.5.html).
- The Digital Mammography IOD defines presentation-intent semantics for the two mammography SOP Classes: [DICOM PS3.3 — Digital Mammography X-Ray Image IOD](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_A.27.html).
- DICOM PS3.3 A.74 describes Breast Projection X-Ray Image as an image set and explicitly identifies Digital Mammography X-Ray Image as the preferred IOD for traditional digital mammography: [DICOM PS3.3 — Breast Projection X-Ray Image IOD](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_A.74.html).
- DICOM PS3.10 Table 7.1-1 requires Media Storage SOP Class UID, Media Storage SOP Instance UID and Transfer Syntax UID in File Meta Information; each file contains one SOP Instance: [DICOM PS3.10 — File Format](https://dicom.nema.org/medical/dicom/current/output/chtml/part10/sect_7.1.html).
- DICOM PS3.5 specifies Implicit VR Little Endian as the default transfer syntax and describes Deflated Explicit VR Little Endian as compression of the entire data set (Pixel Data remains native, non-encapsulated data within that stream); Explicit VR Big Endian is retired: [DICOM PS3.5 — Transfer Syntaxes](https://dicom.nema.org/medical/dicom/2026c/output/chtml/part05/chapter_A.html).
- pydicom 3.0.2 documents native decoder support for Implicit VR Little Endian, Explicit VR Little Endian and Deflated Explicit VR Little Endian; compressed Pixel Data support depends on specific decoder plugins/codecs: [pydicom 3.0.2 decoder support](https://pydicom.github.io/pydicom/stable/reference/generated/pydicom.pixels.get_decoder.html) and [pixel data handlers](https://pydicom.github.io/pydicom/stable/guides/user/image_data_handlers.html).
- pydicom 3.0.2 provides explicit Modality LUT/Rescale, VOI LUT and windowing operations: [pydicom pixel processing API](https://pydicom.github.io/pydicom/stable/reference/pixels.processing.html).

## Decisions

### 1. Dataset rights default to unknown

The registry stores source, version, license reference, modality, cohort/annotation documentation and validation state. Academic and commercial permissions are independent fields. Missing or unverified values remain `UNKNOWN`; only a validated record with a known license and explicit academic permission may pass the current research-use gate. A commercial-use permission is never inferred from academic access.

### 2. Research image processing fails closed on dataset rights

The dataset may be registered and its P1 intake/governance manifest produced for review, but AIME pixel decoding and downstream research analysis are blocked unless all of the following are true:
- `validation_status = VALIDATED`;
- `license_id` is known (not `UNKNOWN`);
- a non-empty `license_reference` is recorded;
- `academic_use = ALLOWED`.

Unknown, incomplete or requires-permission cases yield an ABSTAIN before AIME. `academic_use = PROHIBITED` or `validation_status = BLOCKED` yields a BLOCKED rights gate and ABSTAIN. Commercial-use permission is kept independent and is never inferred from academic access. The CLI persists the P1 manifest/governance/validation outputs even when AIME is blocked, but emits no decoded images.

### 3. File identity is content-based, research linkage is keyed

Each source file is SHA-256 hashed. Exact duplicate content is grouped and counted, and the manifest records content hashes rather than using a filename as identity. PatientID and Study/Series/SOP Instance UIDs are converted into namespace-separated HMAC-SHA256 pseudonyms using an externally supplied key. Original identifiers and file paths are not serialized into manifests or structured research outputs.

This is pseudonymization for controlled linkage, not anonymization. A key holder can reproduce linkage; the underlying DICOM, private tags, pixels, overlays and associated objects can still contain identifying information.

### 4. AIME is gated by SOP Class, modality and frame structure

The initial path accepts the two standard Digital Mammography X-Ray Image Storage SOP Classes only when Modality is `MG` and the object is single-frame. It also requires the Part 10 File Meta Media Storage SOP Class UID, Media Storage SOP Instance UID and Transfer Syntax UID, and verifies that both Media Storage SOP Class/Instance UIDs match the corresponding dataset SOPClassUID/SOPInstanceUID. Missing mandatory identity attributes are incomplete; mismatches are rejected as `DICOM_UID_MISMATCH`. DBT, Breast Projection X-Ray Image SOP Classes, multiframe, presentation-state, derived and unknown SOP Classes receive explicit unsupported states. Breast Projection is not silently coerced into the traditional single-image path because its IOD describes an image set; a dedicated model and acceptance policy are required before support is added. The reader does not infer a mammography IOD from `Modality=MG` alone and never drops frames to make an object appear 2D.

### 5. Decoded source pixels are immutable

The pydicom-decoded matrix is the preserved source pixel representation for downstream processing. It is read-only in memory. A complete source-file SHA-256 links that matrix back to the original DICOM object. Pixel decoding must validate dimensions, bit allocation/storage, HighBit, signedness, sample count and photometric interpretation.

The initial baseline is limited to 8- and 16-bit, single-sample grayscale MONOCHROME1/2. Synthetic 16-bit decoder fixtures cover Implicit VR Little Endian, Explicit VR Little Endian and Deflated Explicit VR Little Endian. In the latter, the complete data set is deflated; Pixel Data is not encapsulated/compressed as an image frame. JPEG/JPEG-LS/JPEG 2000/RLE and other compressed Pixel Data syntax/plugin combinations remain unverified. Retired Explicit VR Big Endian is excluded from the current non-retired baseline.

The accepted reader treats `NumberOfFrames` as 1 only when the element is absent. When present it must parse as a positive integer; zero, negative and malformed values are rejected, and intake marks them incomplete rather than coercing the object into a conventional 2D image.

### 6. Modality and VOI transforms are explicit derivatives

Modality LUT or Rescale is applied to a copy and recorded as a separate representation. VOI LUT/windowing is optional and applied only when the DICOM object declares the relevant VOI information, against a modality-domain input. The transform records input representation, parameters, software version and output hash.

No automatic MONOCHROME1 inversion, windowing, normalization or clipping is applied to source pixels. Compressed transfer syntax is not automatically labelled lossy: whether the encoded source was lossy is left unknown unless established separately.

### 7. Governance and QC remain conservative

Private-tag presence, BurnedInAnnotation and identifiable-tag presence are reported without copying sensitive values into logs. A missing or inconclusive BurnedInAnnotation value requires review. The system does not certify de-identification from header filtering. QC uses the existing PASS/WARNING/REVIEW_REQUIRED/ABSTAIN vocabulary; unsupported, incomplete or privacy-unverified content cannot be represented as an unquestioned PASS.

## Alternatives considered

- **Accept every `Modality=MG` object:** rejected because modality alone does not identify the mammography SOP Class or its presentation/processing intent.
- **Trust the dataset SOP Instance UID without checking the Part 10 Media Storage SOP Instance UID:** rejected because the file-meta identity and the contained SOP Instance must be consistent.
- **Treat Breast Projection X-Ray Image as traditional single-image mammography:** deferred because the standard defines a distinct image-set IOD; dedicated image-set semantics and fixtures are required.
- **Use filenames or raw DICOM UIDs as dataset identity:** rejected because filenames are unstable and original identifiers must not be propagated into research manifests.
- **Delete all patient linkage:** rejected because patient-grouped splitting and longitudinal/examination linkage require controlled linkage tokens.
- **Process AIME images while dataset rights are unknown or prohibited:** rejected; retain P1 governance artifacts but abstain before pixel decoding until academic-use evidence is verified.
- **Treat a pseudonymized header as de-identified:** rejected because pixel-burned text, private tags, overlays and companion objects remain potential sources of identifiers.
- **Mutate or normalize the decoded image in place:** rejected because it destroys the ability to compare source and transformed representations.
- **Automatically apply VOI or invert MONOCHROME1:** rejected because these are interpretation/display operations and must remain explicit, parameterized derivatives.
- **Treat a missing/zero/malformed NumberOfFrames as single-frame:** rejected; the default of one applies only when the attribute is absent, and a present value must be a positive integer.
- **Treat whole-data-set Deflated Explicit VR Little Endian as a JPEG/RLE Pixel Data codec:** rejected; the deflate transfer syntax compresses the data set stream and does not establish support for encapsulated compressed image frames.

## Consequences and limitations

- P1 provides a reproducible software manifest and controlled identifiers, with an executable academic-rights gate before AIME. Dataset-specific licensing, annotation semantics, patient/examination/lesion linkage and institutional privacy review remain incomplete.
- AIME is a strict 2D mammography baseline, not a general-purpose DICOM implementation. The tested native/data-set-level transfer syntaxes are Implicit VR Little Endian, Explicit VR Little Endian and Deflated Explicit VR Little Endian; compressed Pixel Data codec availability remains a separately validated capability. Implicit VR Little Endian and Explicit VR Little Endian have synthetic decoder fixtures; compressed transfer syntax/codec availability remains environment-dependent and unverified as a complete matrix. DBT, Breast Projection image-set objects and multiframe are identified but not decoded by this path.
- A successful pixel decode does not prove image quality, detector physics, absence of artifacts, clinical adequacy or diagnostic suitability.
- P3 must not infer tube spectrum, detector calibration or physical acquisition parameters from metadata that do not identify them. Phantom/equipment QA and per-image QC remain separate.
- Future ROI, BCQE, NVCE, MLLE and full-field lesion detection must preserve source and derived representation identities; lesion detection must not rely exclusively on ROI.

## Revisit triggers

Revisit this ADR when the codec matrix, additional mammography SOP Classes, enhanced multiframe/DBT ingestion, dataset-specific de-identification workflow, institutional data agreements or physics-calibrated acquisition metadata are added.
