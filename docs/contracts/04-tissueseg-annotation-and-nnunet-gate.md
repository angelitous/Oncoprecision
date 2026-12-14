# TC04 TissueSeg — expert annotation and model-training gate

**Task:** TC04-TSEG-001  
**Current state:** BLOCKED_PENDING_EXPERT_TISSUE_MASKS

## Annotation ontology

No tissue classes are hard-coded in the software. A breast-radiologist or multidisciplinary adjudication panel must approve:

- ontology ID and version;
- stable integer label IDs (0 is background);
- exact class names and operational definitions;
- boundary policy for mixed/ambiguous pixels;
- reader instructions, annotation tools, and adjudication workflow;
- handling of pectoral muscle, skin, nipple, implants, artifacts and non-breast regions.

Do not reuse BI-RADS D1–D4 as segmentation classes. Do not treat lesion contours, lesion boxes, whole-breast ROI, or FCM partitions as tissue masks.

## Required annotation record

Each image mask must be 2D, pixel-aligned to the source image matrix, integer-coded against the frozen ontology, and carry:

- pseudonymous annotator key;
- annotation protocol ID and source type (EXPERT_TISSUE_MASK or ADJUDICATED_TISSUE_MASK);
- adjudication status;
- image shape, mask SHA-256, ontology SHA-256 and class pixel counts.

The software validator rejects density labels, boxes, model-only predictions, unknown class IDs, floating-point masks and shape mismatches.

## Inter-reader validation

Before model training, obtain an independently annotated multi-reader subset. Report per-class Dice/IoU, reader-pair agreement, class prevalence and ambiguity. Agreement does not prove that a tissue ontology is biologically correct.

## nnU-Net eligibility gate

nnunet_eligibility_gate fails closed unless:

1. every included record is an expert/adjudicated pixel mask under the same ontology;
2. all ontology classes appear in the annotation set;
3. annotation records align with their patient group keys;
4. train, validation and test each contain patients;
5. the patient group sets match the split manifest exactly and are disjoint.

The current Mammo-MX, VinDr-Mammo, CBIS-DDSM and INbreast dataset annotations described in the project contracts do not provide the required whole-breast tissue-class masks. Therefore no TissueSeg training job is eligible yet. When a mask cohort passes the gate, create an nnU-Net dataset export from validated image/mask pairs and freeze the dataset fingerprint before training.