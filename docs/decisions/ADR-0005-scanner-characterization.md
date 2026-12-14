# ADR-0005 — Evidence-bounded scanner characterization

- **Status:** Accepted for the Phase 3 engineering baseline
- **Date:** 2026-12-11
- **Scope:** Phase 3 — Physics-Aware & Scanner Intelligence
- **Related:** ADR-0004; \`docs/architecture/MASTER_PIPELINE_AND_PHASES.md\`; \`docs/STATE.md\`

## Context

AIME now preserves decoded pixels and a limited acquisition metadata subset. The next stage must characterize scanner/acquisition domains without claiming to infer physical properties that are not observed or measured. DICOM optional attributes may be absent; absence is not zero, nominal, or evidence of a malfunction.

## Evidence used

- DICOM PS3.3 2026d X-Ray Generation Module describes declared KVP, tube current, exposure time/current product, exposure-control mode/status, focal spot and anode target: [DICOM PS3.3 C.8.7.9](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_c.8.7.9.html).
- DICOM PS3.3 2026d X-Ray Filtration Module describes filter type/material/thickness attributes: [DICOM PS3.3 C.8.7.10](https://dicom.nema.org/MEDICAL/DICOM/current/output/chtml/part03/sect_C.8.7.10.html).
- DICOM PS3.3 Mammography Image Module defines acquisition/positioning fields such as Positioner Type, source-to-detector/patient distances, angles, laterality and mammography View Code Sequence: [DICOM PS3.3 C.8.11.7](https://dicom.nema.org/medical/dicom/2023c/output/chtml/part03/sect_C.8.11.7.html).
- DICOM PS3.3 DX Positioning Module defines compressed body-part thickness, compression force, compression pressure and contact area: [DICOM PS3.3 C.8.11.5](https://dicom.nema.org/medical/Dicom/current/output/chtml/part03/sect_C.8.11.5.html).
- DICOM PS3.3 2026c DX Detector Module specifies detector type/configuration, nominal-conditions flag, temperature, binning and detector vendor/model descriptors: [DICOM PS3.3 C.8.11.4](https://dicom.nema.org/medical/dicom/2026c/output/chtml/part03/sect_C.8.11.4.html).
- DICOM PS3.3 Exposure Index Macro defines Exposure Index, Target Exposure Index and Deviation Index for single-projection X-ray images: [DICOM PS3.3 10.19](https://dicom.nema.org/Medical/dicom/current/output/chtml/part03/sect_10.19.html).
- IAEA Human Health Series No. 47 describes mammography image-receptor uniformity using a full-field PMMA phantom, recorded acquisition parameters, ROI measurements and visual artifact inspection: [IAEA Handbook of Basic Quality Control Tests for Diagnostic Radiology](https://www-pub.iaea.org/MTCD/Publications/PDF/PUB2021_web.pdf).
- ACR provides a dedicated Digital Mammography QC Manual program, including responsibilities of radiologists, technologists and medical physicists, approved phantoms and manufacturer-specific requirements: [ACR Digital Mammography QC Manual resources](https://www.acr.org/Accreditation/Resources/Digital-Mammography-QC-Manual).

## Decisions

### 1. The profile identifies a scanner class, not a unique scanner

A deterministic profile signature is derived from manufacturer, model, software version and optional non-unique detector descriptors. Per-exposure fields such as kVp, exposure time, compression and view do not change the class signature. Device serial numbers, Detector ID, Generator ID and free-text equipment descriptions are excluded from the research output. The signature is explicitly marked as not a unique physical device identity.

### 2. Every acquisition fact preserves its DICOM source and unit

Scanner acquisition facts include source tag, keyword, value, unit and evidence type (\`DICOM_DECLARED\`). The implemented subset covers detector descriptions/conditions, source-to-detector and source-to-patient geometry, positioner angles, view codes/modifiers, laterality, pixel spacing, compressed body-part thickness, compression force/pressure/contact area, KVP, tube current, exposure time, mAs/µAs, exposure control mode/status, focal spots, anode target, filtration, exposure indices and detector temperature/binning where supplied.

No default values are imputed. Multi-valued attributes remain multi-valued; code sequences retain code value, coding scheme and code meaning.

### 3. Optional-field absence is not a failed acquisition

Many acquisition attributes are optional in DICOM. The output reports the number of observed facts, but does not convert absence into zero, assign a universal completeness percentage or infer a default technique. Missing scanner manufacturer/model prevents creation of a scanner-class signature and requires review.

### 4. Detector self-declaration is not independent QA

A DICOM Detector Conditions Nominal Flag of \`NO\` requires review. A declared \`YES\` is retained as a declared fact, not as proof of calibration or diagnostic quality. Temperature, binning and other detector descriptors are recorded as supplied.

### 5. Phantom/equipment QA is a separate evidence stream

No clinical image is treated as a phantom test. Per-image DICOM acquisition facts and image profiles are kept separate from equipment tests. An equipment QA record requires a named phantom/test protocol, acquisition conditions, source image/evidence, measurement result and device-class linkage; tolerances must come from the applicable manufacturer/qualified physicist-approved protocol rather than an arbitrary platform-wide threshold.

The current scanner characterization QC therefore keeps \`phantom_equipment_qa_evidence = REVIEW_REQUIRED\` until an independent record is linked.

### 6. No physical quantities are inferred from scanner labels

A manufacturer/model label, kVp tag, filter material tag or processed image does not by itself establish tube spectrum, half-value layer, patient dose, detector MTF/DQE, detector calibration or AEC accuracy. Those require dedicated measurements, traceable test equipment or qualified records. The engineering profile is descriptive and provenance-bearing, not a physics model.

## Alternatives considered

- **Use serial number as the profile key:** rejected for this baseline; it creates unnecessary device-level traceability and a false impression of validated unit identity. A privacy-reviewed institution-specific mapping may be added later.
- **Treat absent optional values as zero/default:** rejected because DICOM permits optional acquisition fields and absence has no such numeric meaning.
- **Infer detector technology from manufacturer/model:** rejected because model naming is not a physical measurement and vendor processing can differ.
- **Calculate a mammography QA score from clinical images:** rejected because phantom geometry, acquisition parameters, baseline comparisons and physicist-approved test protocols are required.
- **Apply generic global tolerances:** rejected because manufacturer-specific and protocol-specific QC requirements differ.

## Consequences and limitations

- The intake/AIME path now emits a reproducible scanner-class signature and per-image declared acquisition facts.
- Scanner-class signatures are not unique machine IDs and do not prove that all images with the same signature came from the same physical unit.
- Multi-vendor reference distributions and validated domain-shift models are not implemented.
- Physical Knowledge Engine, phantom/equipment self-testing, MTF/DQE, HVL, AEC accuracy and radiation-dose measurement remain out of scope for this code slice.
- This work does not certify image quality, clinical adequacy or diagnostic safety.

## Revisit triggers

Revisit this ADR when a consented/institutionally approved scanner inventory, manufacturer QC records, phantom acquisitions, detector calibration records or multi-vendor reference cohort become available.
