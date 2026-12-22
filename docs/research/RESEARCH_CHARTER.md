# Scientific research charter

## Mission
Develop a robust mammography intelligence platform that localizes suspicious findings, studies malignancy classification under valid reference standards, and independently evaluates the integrity and reliability of each processing stage.

## Two engines
**Detection Intelligence**
- Finding detection/localization is the first task.
- Malignancy classification is separate and requires lesion-linked histopathology.
- Each candidate retains coordinates, view, scale, score semantics and model provenance.

**Validation & Assurance Intelligence**
- DICOM/pixel integrity.
- Acquisition/domain characterization.
- Anatomical ROI integrity.
- Segmentation/detection uncertainty.
- Domain-shift and out-of-distribution monitoring.
- Model/configuration traceability.
- Risk/coverage and abstention evaluation.

## Research questions
1. Does acquisition-aware profiling improve generalization across vendors, models, views and representations?
2. How accurately can models localize annotated findings in independent patients?
3. Under what data/reference conditions can malignancy classification be evaluated?
4. How often does ROI exclude anatomy or annotated findings?
5. Can QC identify unreliable cases without excessive review burden?
6. Does independent full-field analysis reduce silent dependence on ROI errors?

## Testable hypotheses
- Acquisition-aware profiles and validated preprocessing may improve cross-domain robustness.
- ROI integrity checks may identify failures before they propagate.
- Full-field candidate generation may reduce lesions excluded by a mistaken ROI.
- Uncertainty-aware abstention may reduce error among accepted cases at a measurable coverage/review trade-off.

These are hypotheses, not established capabilities.

## Scientific boundaries
- One 2D mammogram does not uniquely reveal all 3D anatomy or histology.
- FCM memberships are not probabilities, pathology or tissue ground truth.
- Domain adaptation can erase clinically meaningful signal if poorly designed.
- QC cannot prove absence of a lesion from model outputs alone.
- Synthetic tests support software correctness, not clinical efficacy.
