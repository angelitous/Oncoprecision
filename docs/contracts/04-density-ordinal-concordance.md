# TC04 Density Auxiliary — D1-D4 ordinal reader concordance

**Task:** TC04-DENS-001  
**Baseline:** cumulative-link proportional-odds logistic regression  
**Unit of analysis:** breast, not image/view  
**Training status:** implementation available; no real cohort trained

## Input construction

Image feature rows must be grouped by pseudonymous subject and laterality. Available CC/MLO features are averaged into one breast-level row. Source reader labels must agree across views or be escalated to adjudication; the code does not silently average conflicting D1-D4 labels.

The raw source label and its explicit crosswalk to D1-D4 remain part of the audit record. Reader labels are not model features. Features whose names indicate BI-RADS, reader label, density label, target, or outcome are rejected to reduce direct leakage.

## Training and evaluation

- Use the full eligible density cohort, not the BI-RADS B0-only exploratory pilot as a stand-alone training population.
- Split by patient/participant before feature fitting. Both breasts and every standard view from one subject stay in one partition.
- Fit feature scaling and ordinal coefficients only on the training partition.
- Preserve each reader's label and the adjudicated/consensus reference where available.
- Report quadratic weighted kappa, ordinal MAE, macro-F1, per-class sensitivity, confusion matrix, denominators and patient-level confidence intervals.
- Report inter-reader quadratic weighted kappa separately as a property of the reference labels.

The ordinal model predicts concordance with reader-assigned density categories. It does not segment pixels, estimate histologic composition, or generate a clinical density report.

## Current limitation

The code is implemented and covered by synthetic tests. The real Mammo-MX feature matrix, audited crosswalk and patient-disjoint train/validation/test manifests have not been ingested in this step. No model weights are claimed.