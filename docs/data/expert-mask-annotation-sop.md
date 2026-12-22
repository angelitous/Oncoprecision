# Expert mask annotation and adjudication SOP

**Status:** research-data acquisition procedure; it does not authorize access to any dataset or patient record.  
**Applies to:** ROI anatomy, BCQE tissue components and lesion contours.  
**Output:** the canonical adjudicated-mask manifest in \`docs/schemas/canonical-mask-manifest.schema.json\`.

## 1. Non-negotiable principles

1. Two qualified readers annotate each in-scope image-target independently. They must not see each other's mask, adjudication result, model prediction or training split.
2. Each original reader mask is immutable, separately stored and separately SHA-256 hashed. Never replace the original reader files with a consensus mask.
3. Disagreement is recorded and adjudicated under a frozen, target-specific protocol. Consensus is not a majority vote inferred by software.
4. Every mask remains on the exact original DICOM pixel grid. No resize, crop, rotate, flip, registration or display-window coordinate is allowed in the submitted artifact.
5. The annotation target is defined before annotation. Density grades, BI-RADS, ROI proposals, detection boxes, FCM memberships and model predictions cannot be relabelled as pixel ground truth.
6. UNKNOWN and NOT_APPLICABLE are explicit states. They are never encoded as empty/background masks.
7. Reader identities are pseudonymized in the research manifest. The re-identification key and credential records remain in a restricted institutional location and are not committed to Git.

## 2. Governance and cohort setup

Before any image is opened for annotation, the data custodian must retain:

- accepted AIME DatasetRecord for the exact dataset ID/version;
- license, DUA and source-specific permitted-use evidence;
- institutional/local authorization, ethics/privacy determination and de-identification review where applicable;
- source archive inventory and full-cohort integrity audit;
- verified longitudinal patient linkage evidence;
- source DICOM pixel-coordinate convention and orientation/view semantics;
- named reader qualifications, delegated responsibilities and a conflict-of-interest declaration;
- a frozen target-specific annotation protocol and adjudication plan.

The evidence registry must identify the owner, version, review date, scope and SHA-256 of each evidence artifact. A hash is not approval by itself.

Partitioning is performed at the patient level before any patches, tiles or augmentation are generated. Annotation readers must not receive training/validation/test assignment information during reference creation.

## 3. Reader qualification and calibration

Use at least two readers with documented experience relevant to the target. The protocol must record role and qualification level without storing names in the public manifest.

Before the main cohort:
1. Select a calibration subset spanning the relevant views, laterality, acquisition variants and expected difficult cases.
2. Train both readers on the target ontology and boundary convention.
3. Annotate the calibration subset independently.
4. Review disagreement examples and update the annotation manual before main-cohort annotation.
5. Freeze the annotation manual, class map, view applicability, uncertainty rules, adjudication method and any agreement acceptance criteria.

Do not select agreement thresholds after examining the final cohort. A calibration-set threshold may be proposed, but its rationale and version must be recorded before confirmatory annotation.

## 4. Target-specific annotation rules

### 4.1 Whole-breast anatomy

- Target ID: \`whole_breast\`; class map: \`BREAST=1\`.
- Applicable views: CC and MLO.
- The target-specific protocol must define the intended breast boundary, skin-line handling, nipple/edge conventions, inclusion of visible superficial tissue, treatment of cut-off anatomy and how non-breast structures are excluded.
- Do not infer missing boundaries outside the acquired field. Unresolvable regions are UNKNOWN according to the protocol, not background.
- Whole-breast masks are required references; a negative empty mask is not a meaningful whole-breast annotation.

### 4.2 Pectoral muscle

- Target ID: \`pectoral_muscle\`; class map: \`PECTORAL=1\`.
- Applicable view: MLO only. A CC record must be \`NOT_APPLICABLE\`.
- The protocol must define the superior/posterior boundary, muscle-to-breast interface, expected handling of partial visualization and any acquisition-specific exclusions.
- Do not infer a pectoral mask from an Otsu ROI, breast crop, density grade or model output.
- An in-scope MLO image without an adequately reviewed pectoral boundary remains UNKNOWN. A KNOWN_NEGATIVE is allowed only under an explicit, source-backed rule in the frozen protocol.

### 4.3 Tissue components

- Target ID: \`tissue_components\`; fixed class map: \`ADIPOSE=1\`, \`FIBROGLANDULAR=2\`, \`OTHER=3\`, \`UNCERTAIN=4\`.
- Applicable views: CC and MLO.
- The protocol must define the visual/histologic interpretation expected for each image-space class, including how overlapping structures, vessels, skin, ducts, artifacts and ambiguous parenchyma are handled.
- \`UNCERTAIN\` is used only for a reviewed region that cannot be assigned confidently to another declared class. It is not a substitute for missing annotation, low-quality images or unreviewed pixels.
- The classes are mutually exclusive in the current class-index representation. A multi-label pixel policy requires a separate schema/model decision.
- D1-D4 and BI-RADS density categories are not tissue-component masks. FCM cluster labels are not references.

### 4.4 Lesion contours

- Target ID: \`lesion_contours\`; the class map must match the frozen contour taxonomy.
- Applicable views: CC and MLO where the lesion is actually assessable.
- Define the contour inclusion boundary and lesion taxonomy before annotation. A reader localization rectangle is not a lesion contour.
- Preserve lesion identity in a separate lesion-to-patient/view linkage record if the study requires cross-view lesion matching; a semantic U-Net mask alone does not establish lesion instance identity.
- Histopathology is a separate reference relation. A contour is not a pathology diagnosis.
- Known-negative status requires the frozen source-specific endpoint and negative policy. Unannotated BI-RADS categories must not be converted to negative examples.

## 5. Independent reader workflow

For each image-target pair:

1. Resolve the approved source DICOM through the governed viewer and confirm image UID, patient linkage, laterality and view position.
2. Annotate on the source pixel grid using the frozen display/coordinate procedure. The viewer must preserve the transform back to original pixel indices.
3. Save the original annotation as a 2D class-index mask. Each reader receives a distinct pseudonymous HMAC identifier.
4. Export a single \`uint8\` NPY array with exact \`(height, width)\`. Value 0 is background; nonzero IDs match the target class map. Do not encode uncertainty by an undeclared class value.
5. Record the reader file's relative path, exact SHA-256, encoding and reader HMAC in \`reader_inputs\`.
6. Do not share or copy annotations between readers. If the annotation platform permits, enforce blinded assignment and audit access history.

The final consensus mask is a separate file with its own SHA-256, pixel counts and class IDs. Original reader files are retained unchanged.

## 6. Adjudication

Use the adjudication method frozen for the target:
- blinded independent review followed by documented consensus;
- third-reader adjudication; or
- a multidisciplinary expert panel.

The adjudication record must contain:
- adjudicator HMAC;
- method and outcome;
- evidence-file SHA-256;
- date/time and protocol version in the restricted evidence record;
- disagreements and the disposition of each material disagreement;
- confirmation that the final consensus mask was generated on the original source grid.

The manifest stores the adjudication HMAC, method, outcome and evidence hash. The restricted evidence file retains the full narrative, reader roles, screenshots/overlays if authorized, and the final decision log. Do not write free-text patient identifiers or reader names into the manifest.

An adjudicated mask cannot be created by simply averaging masks, taking a union/intersection or running a model. Any algorithm-assisted reconciliation must be explicitly authorized by the frozen protocol and reviewed by the adjudicator.

## 7. Agreement and quality control

Run the independent-reader integrity and agreement audit before final admission:

~~~powershell
py -3 scripts/mask_dataset.py audit-readers --manifest "D:/OncoPrecisionData/ExpertMasks/mask-manifest.json" --data-root "D:/OncoPrecisionData/ExpertMasks" --output "D:/OncoPrecisionData/ExpertMasks/analysis-control/reader-agreement.json"
~~~

The audit verifies the adjudicated consensus mask and every original reader-mask file hash, safe path, dtype, shape and allowed class values. It reports pairwise reader class-wise Dice/IoU and exact pixel agreement, and compares each reader separately with the final adjudicated mask. It omits reader identifiers from the report and does not open source DICOM images.

Interpretation requirements:
- Report agreement by target, view and class; do not pool whole-breast, pectoral, tissue and lesion contours.
- Preserve the number of reader pairs and the class-specific denominators. A class absent for both readers has undefined Dice/IoU, not an automatic perfect score.
- Pairwise Dice/IoU are overlap statistics, not measures of diagnostic truth or clinical correctness.
- For boundary-sensitive targets, the frozen protocol may add surface-distance metrics only when pixel spacing is verified and units are explicit.
- Review disagreement maps and extreme outliers. Record how each was resolved; do not silently discard low-agreement cases.
- No universal numeric acceptance threshold is imposed by this software. The threshold and its rationale must be preregistered before confirmatory cohort review.

The final artifact loader also rechecks the adjudicated mask hash and pixel counts. It then independently loads and validates every reader input, so a valid consensus file cannot hide missing or altered source annotations.

## 8. Technical export checks

For each final and reader input:
- exact original image shape and source pixel grid;
- \`uint8\`, 2D, one NPY array, \`allow_pickle=False\`;
- values limited to background 0 plus the declared class IDs;
- unique source/reader paths, no traversal, absolute paths or symlink escape;
- SHA-256 calculated after final write and never reused after modification;
- class pixel counts recomputed from bytes;
- final mask carries the declared reader count and adjudication record;
- every image-target pair has one state record.

Any post-adjudication edit creates a new mask file hash and requires a new adjudication record/version. Never overwrite the original reader file or a previously frozen artifact in place.

## 9. Freeze and dataset admission

Only after annotation and adjudication are complete:
1. Run the manifest validator and reader audit.
2. Resolve every discrepancy and retain the adjudication evidence.
3. Freeze the target protocol through Research OS.
4. Bind the exact protocol ID/status/hash to the target in the manifest.
5. Bind AIME, rights, source inventory, patient linkage and annotation manifest hashes.
6. Validate the manifest and then create patient-level train/validation/sealed-test splits.
7. Keep all source, reader and consensus masks outside Git.

A successful manifest validator confirms software-contract consistency, not expert qualification, institutional permission or reference truth. A target-specific protocol remains blocked until all independent governance and reference gates have passed.
