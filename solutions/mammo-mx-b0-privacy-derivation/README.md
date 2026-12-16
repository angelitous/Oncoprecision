# Mammo-MX B0 — secure derivation and pixel-privacy pilot

- **Status:** engineering derivation and local self-attested visual screen recorded; independent governance and admission remain pending.
- **Dataset source:** Zenodo record 17740027, DOI 10.5281/zenodo.17740027, version 1.0.0.
- **Pilot scope:** 20 acquired B0 DICOM instances; this is not the full 13,659-row metadata cohort and is not a detector training cohort.

## Published evidence

- Secure derivation aggregate report: ../../reports/research/mammo_mx/b0/aime_b0_derivation-20261215-210101.json
- Pixel privacy validation aggregate: ../../reports/research/mammo_mx/b0/aime_b0_pixel_privacy_validation-20261215-213026.json
- Reviewer clarification/submission summary: ../../reports/research/mammo_mx/b0/aime_b0_pixel_privacy_submission-summary-20261216-032442.json
- Derivation fix PR #33: https://github.com/angelitous/Oncoprecision/pull/33
- Derivation implementation commit: https://github.com/angelitous/Oncoprecision/commit/6a7491e0ce9e1f67317f6df98153737a2ec15f0f

## Recorded engineering results

- 25 relevant tests passed in the operator-reported full B0 privacy/derivation/pixel-review suite.
- 20 source files / 20 derived files.
- 20/20 PixelData payloads byte-identical.
- 772 private elements removed.
- 20 InstanceCreatorUID elements removed; two invalid UID values additionally counted.
- Pixel review: 20 images; all four structured criteria recorded NO for all 20 images.
- The review validator compared the 20 reviewed image IDs with the local derivation manifest and produced VISUAL_SCREEN_CLEAR_PENDING_GOVERNANCE.
- Derived DICOM, metadata, preview images and HMAC key remained outside Git.

## Interpretation and blockers

This is a pilot-scoped engineering/privacy record, not a cohort admission decision. Patient longitudinal linkage remains unresolved/not inferred. The visual screen is self-attested and does not independently establish de-identification or remove the need for governance review. Source rights, local/institutional authorization and task-specific annotation compatibility remain distinct gates. Training eligibility is false.

## Reproduction and lineage

- Audit branch: audit/aime-b0-evidence-20261215-160647
- Derivation evidence commit: 6a7491e0ce9e1f67317f6df98153737a2ec15f0f
- Pixel review validation artifact: reports/research/mammo_mx/b0/aime_b0_pixel_privacy_validation-20261215-213026.json
- Complete local run commands and source files are in repository scripts and docs/STATE.md entries E0.43–E0.50. The local DICOM/manifest/HMAC material is not copied into this solution folder.

## Next gate

Complete the independent governance/rights review, establish valid patient/exam linkage, and determine which Mammo-MX task labels/references are admissible. Only then may a task-specific protocol/split be frozen. Do not reuse this 20-image pilot as a detector training cohort.
