# OncoPrecision MVP 0.1 — Product and Engineering Specification

**Target branch:** \`rebuild/research-platform-20261211\`  
**Intended use:** retrospective computational research only.  
**Product:** Detection Intelligence + Validation & Assurance Intelligence.  
**Market:** Mexico-first validation, globally extensible.  
**Deployment:** local/hybrid; no patient image or PHI export by default.

## 1. MVP definition

Given an authorized and de-identified conventional 2D full-field digital mammography (FFDM) case, OncoPrecision must generate a reproducible research dossier containing:
1. data rights/governance decision and pseudonymous case linkage;
2. DICOM/AIME decode and image-representation provenance;
3. scanner/acquisition profile;
4. image-level QC;
5. whole-breast/pectoral ROI with reference-based integrity status;
6. BCQE composition/FCM results, with uncertainty and limitations;
7. NVCE feature record and MLLE 2D measurements;
8. full-field suspicious-finding candidates/localization;
9. pathology-linked malignancy result only when valid histopathology linkage exists;
10. uncertainty and per-stage QC decisions;
11. experiment, dataset, split, model and code hashes;
12. local visual inspection and exportable research report.

This is one integrated platform, not separate algorithms connected at the end. Every stage has a versioned contract, provenance, QC state, tests and evidence.

**Research prototype — not a medical device — not for clinical use.** No diagnosis, screening decision, clinical claim or absence-of-cancer guarantee is permitted.

## 2. Scope boundaries

### In MVP 0.1
- Conventional 2D FFDM using the currently supported Digital Mammography X-Ray Image Storage SOP classes and audited pixel encodings.
- Dataset folder intake with license/academic-use gate.
- DICOM metadata and derived-representation provenance.
- Scanner-class characterization and separate equipment/phantom QA records.
- Image technical QC.
- ROI/anatomy and BCQE baseline.
- NVCE and MLLE baseline feature/measurement records.
- Full-field detection/localization, using spatially annotated classes actually supported by the selected dataset.
- Separate pathology-linked malignancy classifier when its data gate passes.
- Uncertainty, QC Orchestrator, evaluation and local viewer.
- Local inference and a later optional central management plane.

### Not in MVP 0.1
- DBT, multiframe or 3D reconstruction.
- CT-specific HU or CT reconstruction physics.
- Autonomous clinical triage, diagnosis or treatment recommendations.
- Automatic scanner acceptance based only on DICOM/patient images.
- Unvalidated universal thresholds for image quality or tissue intensity.
- Continuous self-retraining or production threshold updates.
- Cloud upload of patient images/PHI.
- PACS/DICOMweb production integration; define adapters but begin with controlled local intake.
- Claiming full IEC 62220-1-2 conformity or complete DQE(u,v) from the current 14 axial IEC curves.

### Detection target
After auditing dataset class counts and annotation quality, freeze one primary lesion-localization endpoint. The first candidate is mass localization; calcifications and other finding classes can be secondary or added when spatial annotations, image resolution and reader consensus support them. Do not decide class scope from convenience alone.

Malignancy is separate from radiological detection. BI-RADS is not histopathology. Missing boxes are unknown, not negative.

## 3. Two connected data paths

### Patient-image path
\`Dataset Registry → AIME → Scanner/Acquisition Profile → Image QC → [ROI/Anatomy → BCQE → NVCE → MLLE] + [Full-field Detection → Lesion Candidates → Pathology-linked Malignancy] → Uncertainty → QC → Evaluation → Research Report\`

### Equipment/physics path
\`Phantom Protocol → For-Processing phantom images + traceable measurements → Uniformity / Response-Noise / MTF / NPS / DQE → Uncertainty → Equipment QA Record → Qualified physicist review\`

These paths are connected by scanner-class/profile and QA-record references, not by pretending a phantom result is a patient-image result. Per-image QC and equipment QA remain distinct.

### Multi-dataset / multi-task rule

MVP 0.1 is not trained from one all-purpose cohort or one model. Every pathway selects only datasets whose annotations support its target and reference standard. Mammo-MX supports reader-density agreement after admission; VinDr-Mammo supports reader-localization research under DUA; CBIS-DDSM is a conditional lesion/pathology candidate with a digitized-film domain; INbreast is a spatial-annotation candidate pending audit; an institutionally approved expert-mask cohort is required for whole-breast/pectoral and tissue-component segmentation; phantom acquisitions support the physical QA path. The task/dataset mapping and required gates are maintained in `docs/research/registry/task_dataset_compatibility.json`.

A dataset may be eligible for one pathway and explicitly blocked for another. BI-RADS density is not a tissue mask; reader boxes are not histopathology; lesion ROI masks are not whole-breast masks; unbiopsied cases are not benign controls. Train and evaluate each task separately first. Cross-dataset pooling or domain adaptation requires a separate preregistered harmonization plan, patient grouping and held-out-source evaluation. See `docs/research/MULTI_DATASET_MULTI_PATHWAY_TRAINING_ARCHITECTURE.md`.

**Full-field preservation invariant:** the detection path processes the complete image or a validated multiscale tiling. ROI provides context but cannot be the exclusive hard exclusion boundary. A candidate outside ROI must create a QC discordance event, not be discarded silently.

## 4. Mammography-specific physics boundary

The uploaded physics-informed proposal motivates three knowledge layers: physical process, instrument response and anatomical interpretation. Its CT examples are not transferred to mammography. FFDM is a projection acquisition; DBT is a separate multiframe/tomosynthesis pathway deferred from MVP 0.1.

In MVP, Physics-Aware Intelligence is an evidence-bounded registry and analysis layer:
- **Physical Knowledge:** documented anode/filter, kVp, compression, geometry, detector response, exposure/air-kerma and image-formation assumptions where actually known.
- **Scanner Characterization:** manufacturer/model/software/detector-class signature plus DICOM-declared facts with tag/unit provenance. A class signature is not unique device identity.
- **Quantitative Self-Testing:** phantom measurements and equipment QA under versioned protocols, with traceable evidence and medical-physicist review.
- **Adaptive Image Characterization:** per-image distributions, clipping, contrast/noise proxies and domain profile; select only validated/versioned processing paths.

Do not infer spectrum, q0, SNR-in-squared, detector-plane K_AD, detector calibration or physical dose from kVp/mAs or vendor labels alone. Phantom/equipment measurements require appropriate phantom, acquisition conditions, traceable instruments and qualified review.

## 5. Existing engineering to preserve

The active branch already contains substantial implementation. Do not recreate it:

- **P1 intake/governance:** typed registry, unknown-by-default permissions, atomic persistence, SHA-256 manifests, duplicate grouping, HMAC pseudonymous hierarchy, privacy/validation reports and fail-closed academic-use gate.
- **AIME:** strict mammography SOP-class gate; Part 10 media-storage/SOP identity consistency; selected native/deflated transfer syntax fixtures; 8/16-bit single-sample MONOCHROME1/2; signedness and pixel metadata checks; explicit unsupported DBT/multiframe/derived/presentation states; preserved decoded pixels; versioned modality/VOI representations.
- **Scanner characterization:** manufacturer/model/software/detector-class signature and per-image acquisition facts with DICOM tags/units.
- **Equipment QA:** immutable/versioned records, evidence hashes, scoped criteria, reviewer decision and medical-physicist sign-off.
- **Phantom analysis:** IAEA HHS No. 47 §4.2.10 uniformity; §4.2.9 DR/CR response-noise; repeatability/temporal precision; §4.2.11 directional slanted-edge MTF; NPS/NNPS and seven-level NPS.
- **DQE/metrology:** separate NNPS-based research DQE and IEC W_in/W_out route; IEC route currently produces fourteen 1D axial curves, not full DQE(u,v). Empirical Type A repeat-block tools, Type B inventory, GUM/JCGM 101 support, pilot kit and sample-size planning exist. Real physical repeat blocks and complete Type B/physical validation remain pending.
- **Image QC:** basic encoding, spacing, constant-image and clipping checks.
- **ROI/BCQE:** structural ROI candidate and classic FCM primitive.
- **Evaluation:** box IoU/matching/FROC, binary classification metrics and patient split checks.
- **QC:** event aggregation and stage checks.

The equipment and DQE code is engineering-implemented but not automatically physically validated. The output state remains CALCULATED/REVIEW_REQUIRED/PILOT_ONLY as defined by the module until physical evidence and reviewer criteria permit more.

## 6. Release tiers

- **MVP-0A — Data/acquisition:** governance → AIME → scanner profile → image QC → dossier.
- **MVP-0B — Anatomy/composition:** add ROI, BCQE, NVCE and MLLE with appropriate references.
- **MVP-0C — Detection:** add full-field detector, FROC and ROI-discordance analysis.
- **MVP-0D — Integrated research MVP 0.1:** add eligible malignancy task, uncertainty/QC, evaluation runner, local viewer and reproducible report.
- **MVP-0E — Physical assurance evidence:** authorized phantom/repeatability acquisition plus physicist review and validated uncertainty. This is separate from passing software CI.

A release may show a stage as BLOCKED/NOT_AVAILABLE/ABSTAIN if its reference-data gate has not passed. It may not silently fabricate a result.

## 7. Shared software contract

Every stage must emit:
- random internal case/run ID (not patient ID or original DICOM UID);
- stage ID/version and configuration hash;
- source/derived artifact references and SHA-256;
- representation ID and transform lineage;
- coordinate/view/laterality convention;
- output and score semantics;
- evidence/reference links;
- QC state, checks, warnings, reason and abstention;
- code commit, environment and UTC timestamp.

Keep raw DICOM, patient tables, HMAC secret, restricted weights and clinical artifacts outside Git. No patient identifiers, original UIDs, paths or pixels in normal logs, manifests or central telemetry.

## 8. Cross-stage Definition of Done

MVP 0.1 is accepted only when:
1. selected cohort passes license, patient-linkage and annotation-semantic checks;
2. DICOM input is decoded or explicitly rejected, with immutable source and traceable derivatives;
3. scanner facts have tag/unit provenance and missing values remain unknown;
4. image QC is task-specific and traceable;
5. ROI is reference-evaluated; the full-field detector is not hard-gated by ROI;
6. BCQE reports membership ambiguity and does not call FCM membership a probability;
7. NVCE/MLLE outputs are reproducible and unit-safe;
8. detector has patient-independent FROC results on a locked test set;
9. malignancy is evaluated only on valid lesion/patient-linked histopathology; otherwise it is explicitly blocked;
10. phantom/QC metrics remain distinct from acceptance and have evidence/sign-off;
11. uncertainty and QC are aggregated across every implemented stage;
12. one command regenerates the evaluation report from frozen manifests;
13. local viewer presents source, overlays, warnings, abstentions and provenance;
14. CI passes and privacy/licensing boundaries are checked.

## 9. Governing documentation

- \`docs/product/MVP_PHASE_INSTRUCTIONS_P0_P5.md\`
- \`docs/product/MVP_PHASE_INSTRUCTIONS_P6_P10.md\`
- \`docs/product/MVP_PHASE_INSTRUCTIONS_P11_P15.md\`
- \`docs/product/MVP_EXECUTION_BACKLOG.md\`
- \`docs/architecture/MASTER_PIPELINE_AND_PHASES.md\`
- \`docs/governance/INTEGRATED_DEVELOPMENT_FRAMEWORK.md\`
- \`docs/governance/DATA_GOVERNANCE.md\`
- \`docs/STATE.md\`

Every phase PR must update source, tests, the validation matrix, master pipeline status and \`docs/STATE.md\` together. Documentation alone does not make a module implemented.
