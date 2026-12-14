# 04 — Tissue & Quantitative Characterization

**Contract ID:** OP-TC04  
**Contract version:** 0.1.0  
**Status:** Design baseline — ready for implementation mapping  
**Date:** 2026-12-14  
**Branch:** \`contracts/04-tissue-quantitative-characterization\`  
**Scope:** Research MVP; non-clinical; mammography 2D

## 1. Purpose

The Tissue & Quantitative Characterization module provides a family of independently specified methods for describing mammographic composition, tissue patterns, quantitative image features, and two-dimensional measurements.

It MUST NOT collapse these methods into one classifier. Each task MUST declare its own:

1. scientific question and estimand;
2. eligible image population and dataset version;
3. reference standard (or explicit absence of one);
4. comparator/baseline;
5. preprocessing and split policy;
6. metrics, uncertainty, and acceptance criteria;
7. output type and provenance.

The module is an experimental consumer of validated image/data objects. It is not the owner of DICOM ingestion, image-quality adjudication, lesion detection, pathology confirmation, or experiment scheduling.

## 2. Architectural boundaries

### Upstream dependencies

- **01 — Data Intelligence & Dataset Foundation:** dataset catalogue, consent/access terms, identity reconciliation, annotation provenance, patient-level grouping, split manifests, image and annotation hashes.
- **02 — Image Intelligence & Validation:** decoded image, image-QC status, breast ROI, pectoral-muscle handling when relevant, orientation, pixel geometry, and preprocessing history.
- **03 — Detection Intelligence:** optional candidate/lesion references and their verification state. Module 04 MUST NOT reinterpret an unverified candidate as an expert mask.

### Downstream consumers

- **05 — Experiment Intelligence & Platform Integration:** immutable experiment manifests, task/method identifiers, code/configuration/model hashes, metrics, checkpoints, and artifact references.
- Research reporting: aggregate metrics and versioned feature/measurement tables. No patient-identifying fields are permitted in model-facing outputs.

### Out of scope

- Independent lesion detection or malignancy classification.
- Histopathologic inference from tissue texture.
- Clinical breast-density reporting or a clinical decision.
- Volumetric/3D anatomy reconstructed from 2D mammography.
- Treating image-intensity clusters as histologic or anatomical classes.
- Treating BI-RADS density labels as pixel-level masks.

## 3. Method/task registry

The following task identifiers are stable interfaces for the Experiment Registry. Method implementations may evolve, but a task identifier MUST NOT silently change its target or reference standard.

| Task ID | Method line | Scientific target | Reference required for supervised claims? |
|---|---|---|---|
| \`TC04-BCQE-001\` | BCQE | Quantitative composition and regional tissue-pattern descriptors | Yes, for accuracy claims; otherwise exploratory only |
| \`TC04-FCM-001\` | FCM B0 | Unsupervised intensity/pattern partitioning within an accepted breast ROI | No labels required to fit; independent reference required for anatomical interpretation |
| \`TC04-TSEG-001\` | TissueSeg | Pixel-level tissue segmentation using U-Net/nnU-Net | Yes: expert tissue masks |
| \`TC04-DENS-001\` | Density auxiliary | Ordinal breast-level D1–D4 reader concordance | Yes: source-attributed reader assessment |
| \`TC04-NVCE-001\` | NVCE | Numeric feature extraction, repeatability, and robustness | Reference/perturbation design required for stability claims |
| \`TC04-MLLE-001\` | MLLE | 2D geometric measurements on masks, ROIs, or verified candidates | Yes, for accuracy claims; geometry calibration required for physical units |

BCQE, NVCE, and MLLE are retained as project identifiers. Their long-form expansions are not defined by this contract; do not invent expansions in APIs, papers, or metadata.

## 4. Common input contract

Every method receives a versioned input manifest. Required fields:

- \`dataset_id\`, \`dataset_version\`, \`source_license_or_access_basis\`;
- pseudonymous \`subject_key\`, \`study_key\`, and \`image_key\`;
- \`image_sha256\` and immutable source-object reference;
- \`modality\`, \`view_position\` (CC/MLO/other/unknown), \`laterality\` (L/R/unknown);
- image rows/columns, decoded pixel dtype/bit depth, photometric interpretation, rescale/presentation transform history;
- \`image_qc_status\` and QC reason codes from Module 02;
- breast ROI reference, mask hash, and ROI provenance;
- pectoral-muscle exclusion status for MLO images where relevant;
- \`pixel_spacing_mm\` with source tag and validation status, or explicit null;
- preprocessing identifier, parameter hash, and source image type (raw/processed/unknown).

Optional fields include acquisition device, manufacturer/model, exposure metadata, reader references, candidate identifiers, and reference-mask references, subject to dataset permissions and de-identification controls.

### Input gates

Reject or quarantine an image for the affected task when any required gate fails:

- image decoding or image-QC is not accepted;
- breast ROI is missing, invalid, or not traceable;
- orientation/laterality is contradictory or unresolved for a view-dependent task;
- preprocessing provenance is unknown;
- image geometry is inconsistent with the mask/candidate geometry;
- a physical measurement is requested but validated pixel spacing is unavailable;
- the task requires expert masks but only a BI-RADS label or bounding box exists.

Raw and processed mammograms MUST be treated as distinct acquisition domains unless a prespecified experiment demonstrates comparability. Intensity normalization parameters MUST be fit on training data only and versioned. Do not apply undocumented histogram equalization, clipping, or spatial transformations.

## 5. Task contracts

### 5.1 BCQE — quantitative composition and tissue patterns

**Task:** \`TC04-BCQE-001\`

**Question:** What reproducible quantitative descriptors of image composition and spatial tissue patterns can be estimated within a validated breast ROI?

**Inputs:** accepted image, breast ROI, image-type metadata, preprocessing record, and optional expert tissue masks.

**Outputs:**
- continuous area fractions for explicitly named algorithmic compartments;
- unclassified/uncertain fraction and coverage;
- regional composition summaries/maps;
- descriptive intensity and spatial-pattern features;
- uncertainty and quality flags.

**Semantic rule:** without independent expert tissue masks or a defensible reader-derived quantitative reference, fractions are *algorithm-estimated candidates*, not validated anatomical composition. BI-RADS density categories MUST NOT be converted to a pixel-wise ground truth or treated as exact percent fibroglandular tissue.

**Comparators:** fixed/adaptive thresholding, Otsu or other declared histogram baselines, FCM, and supervised segmentation only where expert masks exist.

**Metrics:** when a continuous reference exists, MAE, RMSE, bias, limits of agreement (Bland–Altman), and ICC/CCC with confidence intervals. Correlation alone is insufficient to establish agreement. When no such reference exists, report coverage, uncertainty, perturbation stability, and descriptive distributions; do not report accuracy.

**Acceptance:** output fractions are bounded and internally consistent; uncertainty and unclassified pixels are retained; repeat runs are deterministic under a fixed seed/configuration; reference-based claims are evaluated on held-out patients with an independently generated reference.

### 5.2 FCM — exploratory B0 baseline

**Task:** \`TC04-FCM-001\`

**Question:** Can fuzzy clustering provide a stable exploratory partition of intensities/patterns within a validated breast ROI?

**Inputs:** accepted breast ROI, a declared intensity representation, normalization manifest, cluster count, fuzzifier, initialization seed, stopping tolerance, maximum iterations, and any smoothing parameters.

**Required output:** cluster IDs, per-pixel membership values, cluster centroids/statistics, convergence diagnostics, seed, parameter set, and a separate uncertainty/ambiguous-membership map.

**Non-negotiable semantic rule:** an FCM cluster ID is an arbitrary unsupervised partition. Cluster 0/1/2 MUST NOT be called adipose, fibroglandular, glandular, or an anatomical tissue class merely because of its intensity rank. Cluster-to-tissue mapping is permitted only as a separately versioned post-hoc analysis against an independent expert reference. The mapping must be learned on training/reference data and frozen before test evaluation.

**Comparators:** K-means, declared threshold/Otsu baseline, and Gaussian mixture model where computationally appropriate.

**Evaluation:**
- without expert labels: convergence, cluster-size degeneracy, sensitivity to initialization, perturbation stability, and internal cluster indices (e.g. silhouette/within-cluster dispersion); these do not prove anatomical validity;
- with expert masks: permutation-invariant matching of clusters to reference classes, then per-class Dice/IoU and confusion analysis on held-out patients.

**B0 release gate:** exploratory-only. It may produce maps and features for analysis, but MUST NOT publish anatomy-labelled masks or claim tissue-segmentation accuracy without a separate reference-backed evaluation.

### 5.3 Supervised tissue segmentation — U-Net / nnU-Net

**Task:** \`TC04-TSEG-001\`

**Question:** Can a model assign predefined tissue classes at pixel level using expert tissue annotations?

**Eligibility:** a dataset is eligible only after it supplies masks whose semantic classes, image alignment, authoring protocol, and adjudication status are documented. Lesion bounding boxes, lesion contours, whole-breast masks, and density labels are not interchangeable with tissue masks.

**Training prerequisites:**
- class ontology and mutually exclusive/overlap policy versioned;
- at least one expert mask per training image and reader identity pseudonymized;
- multi-reader subset and adjudication protocol where feasible;
- patient-grouped train/validation/test split;
- a mask-quality audit and inter-reader agreement report;
- class imbalance and missing-class policy declared.

**Comparators:** classical threshold/FCM baselines, a controlled U-Net baseline, and nnU-Net with dataset fingerprint/configuration preserved. nnU-Net is an option, not an automatic guarantee of suitability.

**Metrics:** Dice and IoU per class and macro average; sensitivity/recall and precision; HD95 and/or ASSD for boundary quality; class-wise prevalence and confusion. Report patient-level confidence intervals and failure cases. Avoid only reporting global pixel accuracy.

**Acceptance:** model output is aligned to the source geometry; test patients are unseen; the test reference was not used for tuning; performance and uncertainty are reported per class and subgroup; an external dataset is evaluated separately where compatible expert masks exist.

### 5.4 Breast density D1–D4 — auxiliary reader-concordance task

**Task:** \`TC04-DENS-001\`

**Question:** How well does an auxiliary ordinal model agree with the documented reader assessment of breast density?

This is a breast-/reader-level ordinal classification task, not a segmentation task. The canonical internal labels are \`D1\`, \`D2\`, \`D3\`, and \`D4\`. Every source dataset MUST have an explicit, reviewed crosswalk from its original label vocabulary. No implicit mapping of integers, letters, or legacy categories is allowed.

**Reference:** preserve individual reader labels, source report, adjudicated/consensus label, and reader disagreement where available. Do not discard disagreement by silently converting it into a single perfect ground truth.

**Comparators:** majority/consensus reader reference, ordinal logistic regression or another prespecified tabular/image baseline, and an image model. A multi-view model must declare how CC/MLO and left/right views are combined.

**Metrics:** quadratic or linearly weighted Cohen/Fleiss kappa as appropriate to the reader design; ordinal MAE; macro-F1; per-class sensitivity; confusion matrix; calibration and confidence intervals. Report inter-reader agreement as a reference property, not as model performance.

**Acceptance:** label crosswalk is versioned; output remains ordinal; all views/breasts/patients stay within the same data split; model agreement is reported against the declared reader reference. Density predictions MUST NOT be rendered as tissue masks or anatomical area fractions.

### 5.5 NVCE — numeric feature extraction and stability

**Task:** \`TC04-NVCE-001\`

**Question:** Which numeric descriptors are extractable and repeatable across controlled acquisition/preprocessing/segmentation perturbations?

**Feature families:** first-order intensity/statistical descriptors, morphology of the supplied mask, spatial distribution, texture descriptors, and explicitly declared project-specific features. Each feature requires a name, mathematical definition, dimensionality, units, discretization settings (if applicable), mask dependence, and implementation/version.

Use IBSI-defined feature definitions where they apply. Any deviation or custom feature MUST be tagged as custom and fully specified.

**Stability protocol:** use a prespecified perturbation design covering relevant variations such as small translations/rotations, mask boundary perturbations, resampling, intensity normalization, gray-level discretization, and repeated seeds. Do not mix perturbation-derived stability with true test–retest evidence; label each evidence type.

**Metrics:** ICC with model/type stated, 95% CI, coefficient of variation, concordance/correlation where suitable, feature retention/rank stability, and sensitivity to preprocessing. An ICC threshold (e.g. 0.90) is a protocol choice that must be preregistered and justified, not a universal biological law.

**Acceptance:** feature vectors carry schema/version/unit metadata; missing/undefined features are explicit; stable/unstable status is computed from a declared protocol; no feature selection is fit on held-out test data.

### 5.6 MLLE — 2D quantitative measurements

**Task:** \`TC04-MLLE-001\`

**Question:** What reproducible planar measurements can be derived from a supplied region, mask, or verified candidate?

**Possible measurements:** area, perimeter, equivalent diameter, major/minor axis length, aspect ratio, eccentricity, compactness/circularity, and bounding-box width/height. Each measurement must identify the geometry from which it was calculated.

**Permitted measurement source types:**
- expert or adjudicated pixel mask;
- reviewer-verified candidate mask;
- candidate bounding box (bounding-box measurements only);
- unverified model candidate (provisional measurements only; not an accuracy reference).

A bounding box MUST NOT be described as a lesion contour or used to claim lesion area. A connected-component mask MUST NOT be described as histology.

**Units:** always retain pixel-space measurements. Emit mm/mm² only when row/column spacing is present, correctly ordered, traceable, and accepted by Module 02. If spacing is unavailable or invalid, emit pixel units and \`physical_units_valid=false\`; do not infer scale from image dimensions. 2D measurements MUST NOT be labelled as volume or 3D size.

**Comparators and metrics:** compare with expert geometric measurements on the same reference mask or a calibrated phantom; report MAE, absolute/relative error, ICC/CCC, and Bland–Altman limits. Segmentation overlap is reported separately from measurement error.

**Acceptance:** measurement input provenance is preserved; physical units are blocked without validated geometry; bounding-box and mask measurements are different output types; synthetic phantom tests cover known shapes and anisotropic pixel spacing.

## 6. Dataset eligibility matrix

Eligibility is task-specific and must be rechecked against the exact dataset release, annotations, access terms, and image-QC results. The entries below are an initial planning assessment, not proof that a particular downloaded subset has passed audit.

| Dataset | Density auxiliary | FCM / BCQE exploratory | Supervised tissue masks | MLLE |
|---|---|---|---|---|
| **Mammo-MX** | Candidate: documented D1–D4 and reader BI-RADS metadata; audit original crosswalk | Candidate primary FFDM cohort after Module 02 QC | Not eligible until expert tissue masks are created and audited | Only on separately verified masks/candidates; density labels are not geometry |
| **VinDr-Mammo** | Candidate: breast-level density annotation and reader/arbitration design | Candidate FFDM external cohort after QC | Not eligible from the published breast-density labels or finding boxes alone | Bounding-box geometry only from finding annotations; lesion contour measurements require a valid mask |
| **CBIS-DDSM** | Conditional only if a usable source density label is verified | Separate scanned-film domain; do not pool raw intensities with FFDM without a declared domain experiment | Its lesion ROI masks are not whole-breast tissue masks | Conditional for mass ROI masks only after per-case annotation audit; do not assume calcification contours |
| **INbreast** | Candidate after verifying label vocabulary and annotation provenance | Candidate FFDM external cohort after QC | Not eligible unless a tissue-class mask ontology is supplied | Candidate for measurements on corresponding expert lesion contours only |

### Dataset-specific cautions

- **Mammo-MX:** the published dataset describes 13,659 mammograms from 3,368 patients, standard CC/MLO views, expert BI-RADS annotations, density D1–D4, and acquisition metadata. The current Colab prototype downloads B0 plus metadata for its pilot; B0-only results are not representative of all BI-RADS strata. The full patient grouping must be used for splits.
- **VinDr-Mammo:** provides 5,000 exams/four standard views, breast-level BI-RADS/density labels, and finding-level bounding boxes. The public paper describes double reading and arbitration. These annotations do not constitute pixel-level tissue masks.
- **CBIS-DDSM:** contains scanned-film mammograms, pathology information, and selected lesion ROI/bounding-box resources. The repository documentation warns that participant IDs can map to multiple pseudonymous patient IDs; grouping must follow participant-level identity reconciliation. Mass and calcification annotations are not interchangeable.
- **INbreast:** provides FFDM images and expert lesion annotations; published dataset work also describes density categories. A lesion contour is not a whole-breast tissue reference.

No dataset may be merged into a training cohort solely because it contains mammograms. Access/license terms and annotation semantics must be recorded by Module 01 before use.

## 7. Split, leakage, and external validation policy

- Split at the patient/participant level, never at image level.
- All images from both breasts, CC/MLO views, repeated acquisitions, and known longitudinal exams for one person MUST remain in one partition.
- Preserve a source dataset's official test split where supplied; document any deviation and do not overwrite original split provenance.
- Fit normalization, feature selection, cluster-to-reference mapping, calibration, and thresholds using training/validation data only.
- Use external datasets as external tests, not as silent additions to the training pool.
- If cross-dataset patient deduplication is impossible, state this as a limitation and do not claim the cohorts are globally patient-disjoint.
- Report domain-stratified performance (source, vendor/model where available, view, image type, and density class where labels permit).

## 8. Comparison protocol

Methods may only be compared when they solve the same task, use the same eligible cohort, share the same patient-level split, and are evaluated against the same reference definition.

The benchmark should include, where applicable:

1. classical: thresholding/Otsu, morphology, K-means, FCM;
2. statistical: ordinal/logistic models, Gaussian mixtures, and declared regression baselines;
3. neural: U-Net and nnU-Net for mask-based tasks; image models for the separate density auxiliary task.

No algorithm wins by being evaluated against a different reference, different population, or easier split. Provide paired patient-level confidence intervals or a prespecified paired comparison where feasible. Keep external validation results separate from internal validation.

## 9. Output contract

Every task execution emits one result envelope conforming to \`schemas/tissue-characterization-result.schema.json\`, plus immutable artifacts where relevant:

- \`result.json\`: task result and provenance;
- \`metrics.json\`: evaluation protocol, denominators, confidence intervals, and metric values;
- feature table (Parquet/CSV) with feature schema/version and units;
- probability/membership maps and segmentation masks with source geometry;
- measurement table with measurement source type and units;
- warnings/rejection reasons and environment record.

Pseudonymous keys only. No DICOM headers containing direct identifiers, names, dates of birth, or raw patient identifiers may enter model logs or public artifacts.

### Required output semantics

- FCM output: \`semantic_status = "UNSUPERVISED_CLUSTER_ONLY"\`.
- Supervised segmentation: include class ontology, mask source, reference version, and image/mask alignment checks.
- Density: \`D1\`–\`D4\` ordinal prediction with label-map version and reference source.
- MLLE: include \`measurement_source_type\`, units, spacing provenance, and \`physical_units_valid\`.
- Failed/rejected runs still emit a result envelope with status and machine-readable reason codes.

## 10. Reproducibility and versioning

Each experiment must be reproducible from:

- task ID and contract version;
- dataset release plus included/excluded subject manifest hash;
- split manifest hash and patient-grouping policy;
- source image, ROI, and reference-mask hashes;
- preprocessing and algorithm configuration hashes;
- code commit, dependency/environment lock, model checkpoint hash, random seeds;
- metrics implementation/version and evaluation script hash.

Changing target definition, class ontology, dataset eligibility, preprocessing semantics, reference standard, or metric implementation requires a new contract/task version or a separately versioned method configuration. Do not overwrite old experiment records.

## 11. Module-level acceptance checklist

- [ ] Six task IDs exist and are distinct in the Experiment Registry.
- [ ] Every task has its own eligible-dataset filter and reference-standard declaration.
- [ ] FCM outputs are labelled unsupervised and never presented as ground-truth anatomy.
- [ ] No U-Net/nnU-Net training starts without expert tissue masks and a frozen class ontology.
- [ ] D1–D4 is implemented as ordinal reader concordance, not segmentation.
- [ ] Feature definitions, units, discretization, and stability protocol are versioned.
- [ ] MLLE blocks mm/mm² when physical spacing is absent/invalid and separates boxes from masks.
- [ ] Patient-level, bilateral, multi-view, and longitudinal leakage checks pass.
- [ ] Every run emits a schema-valid result envelope and provenance hashes.
- [ ] Synthetic tests are reported as engineering tests, never as clinical validation.
- [ ] Research-only status and all limitations remain visible in downstream reports.

## 12. Current implementation mapping (observed baseline)

The existing \`oncoprecision_arp_aime_colab_v0_2.py\` on \`sprint/S0\` contains a BCQE prototype with automatic breast ROI, adaptive FCM tissue partitioning, composition quantification, numeric feature extraction, and an NVCE/MLLE smoke test. It also records synthetic phantom checks and a limited Mammo-MX B0 pilot.

This is a useful implementation baseline, but the existing synthetic checks do not establish anatomical correctness, reader agreement, external generalization, or clinical performance. The current B0 workflow is exploratory and must be labelled accordingly. The present notebook does not demonstrate a validated expert tissue-mask training cohort for U-Net/nnU-Net.

## 13. Scientific and dataset references

1. **Mammo-MX dataset:** Murillo-Ortiz et al., *Mammo-MX: an x-ray mammography dataset for computer-aided diagnosis of breast cancer*, Machine Learning: Science and Technology (2025), DOI: [10.1088/2632-2153/ae275c](https://doi.org/10.1088/2632-2153/ae275c). Dataset: [Zenodo 17740027](https://zenodo.org/records/17740027).
2. **VinDr-Mammo:** Nguyen et al., *VinDr-Mammo: A large-scale benchmark dataset for computer-aided diagnosis in full-field digital mammography*, Scientific Data (2023), [article](https://www.nature.com/articles/s41597-023-02100-7), [PhysioNet release](https://physionet.org/content/vindr-mammo/1.0.0/).
3. **CBIS-DDSM:** The Cancer Imaging Archive, [collection description and data-use policy](https://www.cancerimagingarchive.net/collection/cbis-ddsm/), DOI: 10.7937/K9/TCIA.2016.7O02S9CY.
4. **INbreast:** Moreira et al., *INbreast: Toward a Full-field Digital Mammographic Database*, [publication record](https://www.sciencedirect.com/science/article/pii/S107663321100451X).
5. **IBSI:** Zwanenburg et al., *The Image Biomarker Standardization Initiative*, Radiology (2020), DOI: [10.1148/radiol.2020191145](https://doi.org/10.1148/radiol.2020191145).
6. **nnU-Net:** Isensee et al., *nnU-Net: a self-configuring method for deep learning-based biomedical image segmentation*, Nature Methods (2021), DOI: [10.1038/s41592-020-01008-z](https://doi.org/10.1038/s41592-020-01008-z).
7. **Mammographic FCM:** *Adaptive Multi-cluster Fuzzy C-Means Segmentation of Breast Parenchymal Tissue in Digital Mammography*, [PubMed PMID 22003744](https://pubmed.ncbi.nlm.nih.gov/22003744/).
8. **Feature robustness:** *Assessing robustness of radiomic features by image perturbation*, Scientific Reports (2019), [article](https://www.nature.com/articles/s41598-018-36938-4).

---

**Safety boundary:** This module is a research software component. Its outputs are not a diagnosis, do not replace radiologist interpretation, and must not be represented as clinically validated without a separately governed validation program.
