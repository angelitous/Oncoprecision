# ADR-0006 — Independent phantom and equipment QA evidence

- **Status:** Accepted for the Phase 3 research-engineering baseline
- **Date:** 2026-12-12
- **Scope:** Quantitative Self-Testing / equipment-level quality assurance
- **Related:** ADR-0005; \`src/oncoprecision/qa/equipment.py\`; \`docs/STATE.md\`

## Context

DICOM acquisition metadata can describe declared exposure and detector values, but does not establish detector calibration, image-receptor performance, artifact status or physical compliance. A clinical mammogram is not a phantom QA acquisition. Equipment QA therefore requires a distinct record and review workflow.

## External evidence and scope

- The ACR's 2018 Digital Mammography QC Manual is the program resource for digital mammography and DBT; the ACR page identifies responsibilities across radiologists, technologists and medical physicists, approved phantom resources, and medical-physicist forms updated on 25 November 2026: [ACR Digital Mammography QC Manual resources](https://www.acr.org/Accreditation/Resources/Digital-Mammography-QC-Manual).
- ACR phantom instructions distinguish 2D FFDM phantom images from DBT best-slice images, require recording technical factors, and describe the phantom setup/acquisition. ACR revised its phantom testing page on 17 August 2026: [ACR Phantom Testing: Mammography](https://accreditationsupport.acr.org/support/solutions/articles/11000065938-phantom-testing-mammography-revised-12-26-2023-).
- ACR states that manufacturer FFDM/DBT QC instructions, test frequencies and performance criteria can depend on the equipment model and software version: [ACR Quality Control: Mammography](https://accreditationsupport.acr.org/support/solutions/articles/11000056196-quality-control-mammography-revised-1-31-25-).
- Under the United States MQSA program, mammography facilities must receive an annual survey by or under direct supervision of a medical physicist. This is cited as an example of documented physicist oversight in the US jurisdiction, not as Mexican law: [FDA MQSA program](https://www.fda.gov/radiation-emitting-products/mammography-quality-standards-act-mqsa-and-mqsa-program).

The ACR/FDA sources inform the data model. They are not adopted as Mexican regulatory requirements or as universal performance thresholds.

## Decisions

### 1. Equipment QA is a separate, versioned evidence stream

A QA record links a scanner-class profile (not an individual device serial number) to a test protocol, phantom reference where required, acquisition conditions, measured results, authorized criteria, evidence artifacts and a qualified review decision. It does not alter the QC result of an individual patient mammogram.

### 2. Protocol identity and scope are mandatory

A protocol records authority, document reference, version, test code, equipment manufacturer/model and software applicability. Required conditions and measurement metrics are declared by that protocol. The platform does not impose a universal field-completeness score.

### 3. Every measurement carries a value, unit and method

A numerical result must have an explicit unit and method reference. Optional standard uncertainty is stored in the same unit. Acquisition conditions retain whether they were operator-recorded, DICOM-declared, instrument-measured or taken from phantom certification. DICOM tags may be retained as provenance, not treated as independent measurements.

### 4. Acceptance criteria are explicit and externally authorized

No default threshold, tolerance, frequency, baseline or pass/fail rule is embedded in the platform. Each criterion must identify the metric, comparison operator, bound(s), unit, protocol and version, authoritative reference/version/section, scanner model/software scope, approving medical physicist, credential reference, approval time and approval reference. A criterion without that complete traceability is not evaluable.

### 5. A PASS requires evidence and physicist sign-off

A QA result is ACCEPTED only when the protocol scope matches, all required conditions and metrics are present, phantom identity/evidence are present when required, each metric has a matching authorized criterion, all comparisons fall within those criteria, and a medical physicist records an acceptance decision and sign-off reference. Out-of-criterion results remain review-required even if a record contains an acceptance decision.

The software checks the structure and recorded decision. It does not authenticate credentials or cryptographically validate external signatures.

### 6. Evidence is content-addressed and no local path is serialized

Evidence artifacts are represented by an internal artifact reference, artifact kind, media type and SHA-256 digest. Original DICOM, PDF reports, certificates and local paths are not copied into the registry. Storage is local and append-only at the record-ID level for this single-writer JSON baseline.

## Consequences and limitations

- The initial implementation is a typed evidence registry and criteria evaluator, not an image-analysis algorithm for phantom scoring.
- It does not calculate MTF, DQE, HVL, AEC performance, average glandular dose, contrast-detail scores or uniformity directly from images.
- It does not prescribe frequencies or performance limits. Those must come from the applicable manufacturer/approved protocol and an institutionally authorized review.
- Medical-physicist identity/qualification and sign-off references are declarative and require external verification.
- The JSON registry is an engineering baseline for single-writer research use, not a validated multi-user medical quality-management system.
- No clinical image QC or regulatory compliance certification is produced.

## Revisit triggers

Revisit when phantom image-processing algorithms, a physicist-approved protocol catalogue, calibrated instrumentation records, electronic-signature verification, multi-user audit trails or jurisdiction-specific requirements are implemented.
