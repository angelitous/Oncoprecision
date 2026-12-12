# Five scientific pathways — rationale, reference standards and gates

## Shared design decision

The pathways do not share one definition of truth. Each output is a distinct measurand or task and requires a task-appropriate reference standard. CLAIM 2024 adopts “reference standard” in preference to “ground truth”, discourages ambiguous “validation” language, and emphasizes patient/image partition level and acquisition protocol. The 2026 CLAIM elaboration expands the 44 checklist items. STARD-AI is additionally relevant to diagnostic-accuracy studies.

These records are design/protocol artifacts; their existence does not mean datasets have been admitted, annotations obtained or endpoints measured.

## ROI — anatomy and segmentation

Whole-breast and MLO pectoral masks represent different anatomical boundaries and must be annotated/evaluated separately. A published mammography study compares automated boundary/pectoral segmentation with manual masks; this is method precedent, not a mask cohort OncoPrecision can automatically reuse.

Use dual-reader masks, prespecified instructions and adjudication. Report Dice/IoU alongside boundary/surface distance only in millimetres when spacing is trusted. Add posterior/peripheral coverage and false tissue exclusion. CC/MLO strata remain separate. Preserve full-field lesion candidates outside ROI; ROI is never a hard detector gate.

**Gate:** no reference-based performance claim until authorized adjudicated masks and patient-level splits exist.

## BCQE — three different composition claims

1. Ordinal BI-RADS density category: reader assessment; supports reader-category agreement only.
2. 2D tissue segmentation/area fraction: requires pixel-level adipose/fibroglandular reference masks.
3. Volumetric breast density: requires physical calibration and independent phantom and/or CT/MRI reference.

Mammo-MX carries reader density labels, not pixel masks or calibrated volumetric reference. Current FCM remains exploratory; normalized entropy denotes cluster ambiguity, not tissue probability.

**Gate:** initial Mammo-MX-supported endpoint is ordinal density agreement only. 2D segmentation and VBD require their own references.

## Detection — full-field localization

Detection is not breast-level BI-RADS classification and not pathology. VinDr-Mammo has radiologist double-read/arbitrated findings and bounding boxes. Its publication states a credentialed PhysioNet DUA and absence of pathology reference. It annotates suspicious/non-benign findings, so unmarked pixels/images are not automatically verified negatives.

Freeze patient-disjoint partitions before tiling/cropping. Train/select on train/validation only; threshold choice is frozen before test. Report lesion-level FROC, sensitivity per patient/lesion and false positives per image with patient-clustered uncertainty. Full-field inference remains independent of ROI.

**Gate:** DUA acceptance, patient-split audit, annotation class audit and negative-case evidence are required. Reader localization is not pathology diagnostic accuracy.

## Malignancy — lesion-linked histopathology

Binary malignancy requires verified image→lesion→patient→specimen correspondence and final histopathology. Patient-only linkage is insufficient where it does not establish that the imaged lesion is the biopsied lesion.

The Mammo-MX 2026 evaluation paper reports biopsy evidence for only a subset of high-risk cases (177 of 257; 124 positive, 53 benign); non-biopsied lower-risk cases cannot be called pathology-negative. VinDr-Mammo explicitly lacks pathology-confirmed labels.

**Gate:** pathway remains BLOCKED until a rights-approved lesion-linked pathology cohort and qualified mapping review exist. Until then, return NOT_AVAILABLE, not a negative probability/class.

## Physics / QA — physical measurands

MTF/NPS/DQE/air kerma/repeatability are physical measurands requiring acquisition geometry, phantom, calibration source, units, uncertainty model and external reference.

IAEA HHS No. 47 gives advisory mammography projection-imaging procedures. Its scope must not be generalized to DBT or contrast-enhanced mammography. IEC 62220-1-2 describes DQE as a function of air kerma and spatial frequency for mammography detectors; current code cannot be called IEC-conformant without normative clause comparison and independent physical measurements.

BIPM's current JCGM catalog lists JCGM 100:2008/Amd.1:2026 on nonlinearity, JCGM 101:2008 Monte Carlo propagation and JCGM 102:2011 multiple outputs. The system must assess nonlinearity and output covariance rather than defaulting to independent first-order RSS.

**Gate:** no equipment PASS/FAIL without approved applicable criteria, traceable calibration, independent calculation and medical-physicist sign-off.
