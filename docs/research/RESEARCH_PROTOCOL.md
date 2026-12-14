# Research protocol v0.1

**Status:** protocol scaffold; cohort, endpoints and acceptance criteria must be frozen before training or test access.  
**Scope:** retrospective computational research only.

## Study structure
1. Radiological finding detection/localization.
2. Malignancy classification in a subset with verified lesion-linked pathology.
3. Anatomical segmentation and ROI integrity.
4. Acquisition-domain generalization.
5. QC, uncertainty and abstention.

## Reference standards

| Reference | Supports | Does not automatically support |
|---|---|---|
| Expert finding boxes/contours | Detection/localization | Histological malignancy |
| BI-RADS assessment | Radiological assessment task | Pathology-confirmed diagnosis |
| Linked histopathology | Benign/malignant classification | Whole-image labels without linkage |
| Breast/pectoral masks | Anatomical segmentation | Lesion detection |
| Phantom/QC measurements | Equipment/image quality | Patient-level diagnostic truth |

Potential sources: Mammo-MX for Mexican-domain characterization after acquisition/schema validation; VinDr-Mammo for spatial findings; CBIS-DDSM and INbreast for complementary annotated cohorts subject to license/domain caveats; institutional Mexican cohorts only under approved agreements.

## Patient-level splitting
Patient is the grouping unit. All views, laterality, examinations and linked lesions remain in one partition. If a reliable patient key cannot be verified, do not claim patient-independent evaluation. Partition before patch extraction/augmentation. Freeze and hash the external test set; never use it for model or threshold selection.

## Endpoints
**Detection:** lesion-level sensitivity at preregistered false positives per image; FROC; sensitivity by patient, finding type, view and domain.

**Malignancy:** only on verified pathology-linked cases. AUROC, AUPRC where warranted, sensitivity/specificity at prespecified operating points, calibration and confidence intervals. BI-RADS is a separate endpoint.

**ROI:** Dice, IoU, HD95/boundary metrics, pixel sensitivity/precision, posterior/peripheral coverage and lesion-within-ROI coverage. High global Dice does not guarantee every lesion is retained.

**Assurance:** known technical fault detection, QC false alerts, OOD detection, calibration, disagreement, risk-versus-coverage and review/abstention rate.

## Statistical plan
- Patient-clustered bootstrap where appropriate.
- Report denominators, missingness and confidence intervals.
- Compare models on identical held-out patients.
- Report subgroup sizes; do not overinterpret small strata.
- Record dataset/version/hash, split hash, commit, model/configuration, seed and environment.
- Preregister endpoints, thresholds, exclusions and analysis before external test access.

## Stop conditions
Stop if patient overlap, PHI leakage, data corruption, reference inconsistency or test contamination is detected. Missing annotations are unknown, not negative.

## Claims
Internal engineering tests are not clinical validation. Clinical use requires expert oversight, independent evidence, risk management, cybersecurity, a quality system and applicable regulatory authorization.
