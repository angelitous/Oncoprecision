# Equipment QA record workflow

This contract represents equipment/phantom quality assurance independently from image-level QC.

## Required evidence chain

\`scanner-class\` → \`protocol + version + equipment/software scope\` → \`phantom\` (when required) → \`acquisition conditions\` → \`measurements + units + method\` → \`authorized criteria\` → \`hashed evidence\` → \`medical physicist decision\`.

A clinically acquired mammogram cannot stand in for a phantom test. DICOM values are marked as declared metadata, not independent metrology.

## Acceptance rules

- No platform-wide thresholds, default pass/fail values or assumed periodicity are defined.
- Every required measurement must have a criterion matching its metric, unit, protocol ID/version, manufacturer/model and software scope.
- The criterion must cite a reference document/version/section and be approved by a medical physicist with credential and approval references.
- A phantom protocol requires phantom identity and at least one hashed phantom-image artifact.
- Evidence records content hashes and internal IDs only; it does not serialize absolute file paths, DICOM patient IDs, device serial numbers or detector IDs.
- The final \`ACCEPTED\` state requires all measurements within the authorized criteria plus a medical-physicist acceptance sign-off.
- An out-of-criterion measurement cannot be overridden by a recorded acceptance decision.

## Data model

| Contract | Purpose |
|---|---|
| \`QAProtocol\` | Authority, reference/version, test and equipment/software applicability |
| \`PhantomReference\` | Phantom type, manufacturer, model and local internal reference |
| \`QACondition\` | Value, unit and whether it was operator-, DICOM-, instrument- or certificate-derived |
| \`QAMeasurement\` | Measured metric, value, unit, method, optional standard uncertainty |
| \`QAAcceptanceCriterion\` | Explicit comparison rule, bounds, source, scope and medical-physicist approval |
| \`QAEvidenceArtifact\` | Artifact ID, media type, kind and SHA-256 |
| \`QAReviewer\` | Reviewer role, credential reference, decision and sign-off reference |
| \`EquipmentQARecord\` | Immutable record linking the chain to a scanner-class profile |

## Current technical boundary

The evaluator validates completeness and compares explicitly authorized numeric criteria. It is not a phantom image scorer, physics model, dose estimator or regulatory certification engine. The local JSON registry is single-writer. Credential and signature references are not cryptographically verified.

For source context, see [ADR-0006](../decisions/ADR-0006-equipment-qa-evidence.md), ACR's [Digital Mammography QC Manual resources](https://www.acr.org/Accreditation/Resources/Digital-Mammography-QC-Manual) and [Phantom Testing: Mammography](https://accreditationsupport.acr.org/support/solutions/articles/11000065938-phantom-testing-mammography-revised-12-26-2023-).
