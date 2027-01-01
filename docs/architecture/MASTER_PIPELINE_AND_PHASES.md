# OncoPrecision — Master Pipeline & Phase Map

**Canonical target architecture | v1.0 | 11 December 2026**

**Purpose:** restore the complete phased pipeline discussed for OncoPrecision. This is the target architecture, not a claim that all modules have already been implemented. The exact current status is maintained in docs/STATE.md.

## 1. System concept
OncoPrecision has two connected engines sharing acquisition, anatomy, uncertainty, quality, evaluation and deployment infrastructure:

1. **Detection Intelligence:** detect and localize suspicious mammographic findings; classify malignancy as a separate task only where valid lesion/patient-linked histopathology exists.
2. **Validation & Assurance Intelligence:** characterize acquisition, assess physical and image-level quality, verify anatomy/ROI integrity, monitor uncertainty and domain shift, audit model outputs and preserve a traceable evidence chain.

The full pipeline is not a collection of isolated algorithms. Each stage consumes a defined output from the previous stages, records provenance, emits quality evidence, and remains independently testable.

## 2. Integrated pipeline

    RESEARCH OPERATING SYSTEM
      Evidence/literature → research question → pathway → protocol → experiment registry
                                      |
                                      v
    DATA INTAKE & GOVERNANCE
      source/license → patient/exam/image/lesion linkage → annotations → manifest/hash
                                      |
                                      v
    AIME — DICOM / IMAGE ACQUISITION
      parse → PixelData decode → representation semantics → metadata/provenance
                                      |
                                      v
    PHYSICS-AWARE & SCANNER INTELLIGENCE
      Physical Knowledge Engine
      Scanner Characterization Engine
      Quantitative Self-Testing Engine (phantom/equipment QA)
      Adaptive Image Characterization / processing profile
                                      |
                                      v
    IMAGE-LEVEL QC
      dimensions / bit depth / spacing / photometric interpretation / clipping / artifacts
                                      |
                   +------------------+------------------+
                   |                                     |
                   v                                     v
    ANATOMY & COMPOSITION PATH                  FULL-FIELD LESION PATH
      valid-pixel mask                             original/full-field image
      whole-breast ROI                             multiscale tiles/candidates
      pectoral handling for MLO                    detection and localization
      ROI integrity                                candidate refinement
           |                                             |
           v                                             v
    BCQE — BREAST COMPOSITION                       LESION CANDIDATE SET
      FCM baseline / adaptive FCM                    coordinates / view / scale
      supervised segmentation                       score + model version
      adipose / fibroglandular / uncertain maps             |
           |                                                 v
           v                                        MALIGNANCY CLASSIFICATION
    NVCE — FEATURES & CALIBRATION                    pathology-linked cohort only
           |                                        benign/malignant reference
           v
    MLLE — 2D COMPONENT MEASUREMENT
      area / dimensions / shape / texture
      physical units only when spacing is valid
                   |                                     |
                   +------------------+------------------+
                                      |
                                      v
                      UNCERTAINTY & INTEGRITY ENGINE
                      aleatoric / epistemic / reference ambiguity
                      FCM membership ambiguity (not probability)
                      calibration / ensemble disagreement / OOD
                      lesion preservation and ROI discordance
                                      |
                                      v
                           QC ORCHESTRATOR
                      contracts and versioned rules at every stage
                      PASS / WARNING / REVIEW_REQUIRED / ABSTAIN
                      bounded, event-driven recovery and audit trail
                                      |
                                      v
                       EVALUATION & VALIDATION ENGINE
                      segmentation / detection / classification
                      external domains / subgroups / calibration
                      risk-coverage / confidence intervals / registry
                                      |
                                      v
                        RESEARCH & DEPLOYMENT INTERFACE
                      overlays / findings / measurements / QC report
                      local institutional inference
                      optional central model/configuration management

The anatomy/composition path and lesion-detection path are parallel after AIME and acquisition characterization. ROI provides context but cannot be the only hard exclusion boundary for the lesion path.

## 3. Historical module identities retained
The names AIME, BCQE, NVCE, MLLE, ROI and QC are retained from the earlier phased work. Where the exact historical expansion of an acronym is not present in the current project record, this document preserves the acronym and known functional responsibility instead of inventing an expansion.

### Phase 0 — Research Operating System
Literature/evidence registry; question and hypothesis definition; pathway comparison; technical feasibility; dataset/reference-standard mapping; preregistered protocol, endpoint and statistical plan; ADRs and experiment manifests.

**Output:** falsifiable, approved research specification linked to concrete data, code and acceptance criteria.

**Implemented control-plane increment (MVP-0B.2):** the experiment lifecycle is evidence-bound from admission through completion. A verified bundle is revalidated immediately before a unique run starts; the run receipt binds manifest/bundle hashes, code/runtime/seed context and start time. The strict result report contains the exact frozen endpoint inventory, reference-standard IDs, values/statuses, sample sizes, methods, uncertainty and limitations. Every result artifact is re-hashed under a symlink-safe run root. Only the validated path can append result artifacts, RESULTS_RECORDED and successful RUN_COMPLETED in one registry transaction. A separate verify-results operation reopens the report and files to detect post-registration drift.

**Executable adapter increment (MVP-0B.3):** the first reference runner is an allowlisted, deterministic synthetic software-contract adapter for dataset-intake/governance. Its hash-bound config declares a fixed set of assertions for bundle/manifest linkage, config/seeds, split-audit reconciliation, endpoint-contract binding and intake/source verification. The integrated experiment run-pathway command preflights, starts the verified run, executes the adapter, writes runner-summary.json and result-report.json, registers the result and re-verifies the files. The runner cannot dynamically import or execute arbitrary configured code. Its endpoint values are fractions of software assertions, not biomedical performance metrics.

**Scope boundary:** the implemented runner is a software integration reference, not an image-analysis model or scientific endpoint implementation. No ROI/BCQE/Detection/Malignancy model runner, reader study, real-cohort runner or physical-acquisition runner is included. The current tests use synthetic fixtures; real cohort, expert-reader, pathology and physical reference validation remain outstanding. Source inputs are revalidated but not locked as an immutable snapshot for the full process. See docs/research/EXPERIMENT_EXECUTION_CONTRACT.md, docs/research/PATHWAY_EXECUTION_ADAPTER_CONTRACT.md, ADR-0026 and ADR-0027.

### Phase 1 — Data Intake & Governance
Verify dataset identity, version, license and use rights; patient/exam/image/lesion linkage; view/laterality/manufacturer/representation; annotation semantics; duplicates and missingness; privacy/access/retention; non-identifying manifests and hashes.

**Current implementation:** typed registry with unknown-by-default usage permissions; SHA-256 manifests; duplicate grouping; keyed HMAC patient/Study/Series/Instance references; privacy and validation reports. The research-use gate requires a VALIDATED record, identified license plus evidence reference, and explicit academic-use permission before AIME pixel processing; unknown/incomplete/prohibited rights retain P1 governance outputs but ABSTAIN before AIME. Full institutional de-identification, external dataset licensing/annotation review and examination/lesion/reference-standard adapters are not complete.

**Output:** cohort whose provenance, labels and patient grouping are sufficiently understood to support valid evaluation.

**E0.29 — On-demand dataset references and bounded image cache:** the data plane may retain a persistent catalog of dataset/version/study/image keys, source paths, source hashes, split/annotation metadata and processing provenance without retaining DICOM PixelData in the catalog. An authorized source connector retrieves only the exact image requested by a processing run. A local content-addressed cache deduplicates by SHA-256, enforces a hard byte budget, uses LRU eviction and protects active processing through leases. A per-image processor must call a durable run-scoped artifact writer and receive a non-empty artifact reference before the streaming registry appends provenance or permits cache eviction. The final experiment result report still binds all derived artifacts through the existing Experiment Registry verification lifecycle; the streaming registry is not a second experiment/run registry.

**Current software boundary:** `oncoprecision-streaming` retains a persistent SQLite pointer catalog, VinDr annotation indexing, exact one-file PhysioNet retrieval, SHA-256 content-addressed cache, expiring processing leases and provenance records. The new `streamed_bcqe.py` adapter connects retrieved DICOM bytes to the existing AIME reader and the B0/B1 exploratory FCM primitives; it writes run-scoped artifacts through the existing Experiment Registry context. `autonomous.py` adds a resumable SQLite queue, deterministic image-job IDs, atomic worker leases, retry/recovery and a disk guardian that evicts only unleased cache objects. The `StreamingBCQEDataLoader` yields bounded feature mini-batches for software/pipeline validation.

This streamed worker is per-image exploratory processing, **not cohort model training**. The production cohort FCM trainer remains the separate Mammo-MX patient-grouped pathway in `src/oncoprecision/training/bcqe_fcm.py`. VinDr's study/exam key is not a verified longitudinal patient key, so patient-level model training and sealed evaluation remain blocked. CI tests use synthetic DICOM fixtures and a fake retrieval provider only; no real image retrieval is claimed. No R2/cloud storage or paid services are required. The Windows Task Scheduler installer is `scripts/windows/Install-OncoPrecisionAutonomousWorker.ps1`; the worker still requires one-time local configuration, accepted governance/DUA evidence, an active verified experiment run and the user's authenticated PhysioNet CLI session. See `docs/research/STREAMING_ASSET_LIFECYCLE.md` and `docs/STATE.md`.

**E0.31 — Registry-backed cohort pathway:** the existing Mammo-MX \`run_bcqe_fcm\` now accepts the exact patient-level split manifest, audit and frozen protocol snapshot from an active Experiment Bundle. It maps SHA-256 patient-group keys to AIME's internal pseudonyms, checks exact patient coverage and uses that frozen TRAIN/VALIDATION/TEST assignment without randomizing again. Only TRAIN pixels are fitted and VALIDATION uses fixed-center inference; this runner never opens TEST DICOM pixels. The local \`training_orchestrator.py\` verifies the active \`BUNDLE_VERIFIED\` receipt, split/audit/data/protocol hashes, frozen \`bcqe_fcm\` configuration, seeds, runtime and clean Git commit/tree before running. Outputs live in a task subdirectory under the verified Registry run root and are registered by the existing \`TrainingResultAdapter\`; only the existing Registry result-verification lifecycle can complete the run. The cohort's `MammoMXCohortFeatureDataLoader` now yields patient-balanced image mini-batches; each source DICOM is copied into the shared SHA-256 bounded cache under a lease, transformed by AIME, sampled into B0/B1 feature arrays and evicted from the temporary cache after use. TRAIN feature sampling and VALIDATION fixed-center inference use this same cache/lease path. The disk-budget guard may additionally evict only eligible unleased cache objects before/after a registered cohort run.

This is still an unsupervised exploratory B0/B1 FCM analysis, not supervised tissue segmentation, a density CNN or clinical validation. The bundle must already declare endpoint IDs/statements, reference standard and metric/sample-size bindings; the orchestrator will reject missing or altered bindings instead of inventing post-hoc endpoints. Real data use still requires the existing AIME/source/rights/privacy approvals and a real authorized local run. See \`docs/research/EXPERIMENT_TRAINING_RESULT_ADAPTER.md\` and \`docs/STATE.md\`.

### Phase 2 — AIME: Acquisition / Image Metadata & Ingestion
One authoritative DICOM path: parse; validate required Part 10 Media Storage SOP Class UID, Media Storage SOP Instance UID and Transfer Syntax UID; require Media Storage and dataset SOP Class/Instance UIDs to agree; decode supported transfer syntaxes through pydicom; validate BitsAllocated/BitsStored/HighBit, PixelRepresentation and samples; preserve decoded source array; extract PixelSpacing/ImagerPixelSpacing, orientation, laterality, view, manufacturer/model/software; classify 2D, multiframe, DBT, Breast Projection image-set IOD and non-image/derived objects; record LUT/rescale/window availability, file checksum and derivation history.

**Current implementation:** strict Digital Mammography X-Ray Image Storage for Presentation/Processing SOP Class gate; required Part 10 Media Storage SOP Class/Instance and Transfer Syntax fields, with SOP identity consistency checks; tested Implicit VR Little Endian, Explicit VR Little Endian and Deflated Explicit VR Little Endian (whole-data-set deflation) paths; baseline 8/16-bit single-sample MONOCHROME1/2, single-frame only. Non-positive/malformed NumberOfFrames is rejected rather than defaulted to single-frame. Encapsulated compressed Pixel Data transfer syntax/codec coverage remains a separate, unverified matrix. DBT, Breast Projection image-set, multiframe, presentation-state, derived and unknown SOP classes are explicit unsupported states. Transfer syntax decoding is delegated to pydicom and installed handlers; not every compressed syntax/codec has been validated. Modality LUT/rescale output and optional VOI are explicit, versioned derivatives. MONOCHROME1 is not automatically inverted; VOI is not automatically applied.

**Integrated CLI route:** `oncoprecision intake` persists the registry record and emits separate dataset manifest, governance report, validation report and structured AIME research output. CLI tests exercise the complete parser-driven path and prove the rights gate prevents AIME decoding when academic rights are not verified. Stdout emits artifact names rather than absolute filesystem paths; tests check input and output paths are absent from serialized output. Manifest content hashes are stable across repeated intake runs despite a new creation timestamp.

**MVP-0A.1 — persisted run integrity:** after the existing pipeline has produced per-file dispositions, dossiers, scanner/QC records and pixel representations, the CLI writes a `run_integrity_manifest.json` covering persisted JSON and NPY artifacts. JSON hashes use canonical content with timestamp-only fields normalized; NPY records bind exact file bytes, while pixel arrays are also reopened with `allow_pickle=False` and checked by dtype, shape and the producer's pixel digest. The sidecar separately anchors the canonical final-report base and hashes the remaining `research_output.json` payload while preserving its legacy embedded `intake_report` verbatim. The final `intake_report.json` references the sidecar hash and is written last. `oncoprecision intake verify-run` reopens the bundle, checks source/dossier/pixel lineage and pseudonymous identity, verifies one processing disposition per unique source hash, reconciles report processing/image/scanner/duplicate/QC counters, rejects unsafe paths and never reruns DICOM processing. Supplying `--source-dir` additionally checks the current source inventory and duplicate multiplicities. Without it, source correspondence is explicitly `NOT_REQUESTED`. The sidecar detects inconsistent content but is unsigned, so it does not provide authenticity against a fully privileged rewrite.

**Invariant:** keep source decoded pixel values immutable. Every transformed/normalized representation is derived and traceable. Missing metadata remains unknown, never guessed.

### Phase 3 — Physics-Aware & Scanner Intelligence
Five connected responsibilities:
1. **Physical Knowledge Engine:** mammography-specific X-ray spectrum, filtration, attenuation, scatter, compressed-breast geometry, detector conversion/response and image formation. Apply constraints only where parameters and assumptions are known.
2. **Scanner Characterization Engine:** manufacturer, device model, acquisition fields, detector/image signatures and processing representations.
3. **Quantitative Self-Testing Engine:** phantom/equipment QA such as uniformity, noise, resolution, contrast/detail detectability and artifacts, under physicist-defined protocols and periodicity.
4. **Adaptive Image Characterization:** image distributions, clipping, noise proxies, contrast, texture and domain; selects only versioned and experimentally validated preprocessing profiles.
5. **Physics-informed constraints/augmentation:** validated simulations or physically plausible perturbations, never arbitrary changes presented as physical truth.

**Current implementation:** a deterministic manufacturer/model/software/detector-class signature and per-image acquisition facts are extracted from DICOM with source tags and units. Device serials are excluded; this is not unique device identity. A separate equipment-QA module records versioned test protocols, phantom identity, acquisition conditions, measurements, explicit acceptance criteria, hashed evidence and medical-physicist sign-off. Phantom image analysis implements IAEA HHS No. 47 §4.2.10 continuous uniformity measurements (ROI MPV, local LU and conditional global GU) and §4.2.9 multiexposure response/noise analysis (MPV response regression, Eq. (9) per-exposure indices, SD² noise regression and R²). The response/noise path separates DR and CR semantics, requires CR normalization/manufacturer references and keeps exposure/kerma/image hashes. Both methods transfer continuous values to equipment-QA records; they do not issue equipment PASS/FAIL. A balanced one-way random-effects precision engine estimates within-session repeatability and temporal, within-facility intermediate precision from independent acquisitions with per-observation measurement/image/environment provenance. It keeps facility, scanner, operator and protocol fixed; inter-operator, inter-scanner and inter-laboratory reproducibility remain separate validation work. A slanted-edge MTF engine follows IAEA HHS No. 47 §4.2.11: it accepts only conventional 2D Digital Mammography For Processing SOP objects (not For Presentation or DERIVED images), requires an operator-reviewed ROI and external detector-response linearization, then performs physical edge fitting, oversampled ESF, LSF and normalized FFT with MTF50/20 and fixed-frequency summaries. It reports one directional curve only; full IEC 62220-1-2 compliance, baseline/acceptance comparison and physical phantom validation are not claimed. A mammography NPS engine computes 2D NPS/NNPS at one fixed exposure level from repeated For Processing flat-fields, using a reviewed 50 mm analysis region, overlapping 256×256 sub-ROIs, optional quadratic detrending and 14-bin axis profiles. A separate seven-level orchestrator checks measured incident-air-kerma ratios at 1/8 through 8× reference, acquisition invariants and detector-calibration continuity with a traceable offset-only exception. A direction-specific seven-level DQE research engine consumes matching horizontal/vertical NNPS and presampling MTF, external spectrum-specific q0, detector-plane KAD with calibrated-dosimeter/geometry references, and source-referenced uncertainty inputs. It follows Marshall et al. (2011) Eq. (2), the NNPS-based formulation, and explicitly does not claim to implement the exact IEC W_in/W_out equation described by Dobrzyńska et al. (2022). KAD records are bound to the exact NPS exposure-level and acquisition-setting IDs; q0 provenance includes beam-quality and first-HVL references; the MTF pair must share an exposure-setting reference and unity DC normalization. DQE outputs are labeled CALCULATED. Physical STP/SNR_in²/K_AD validation, full two-dimensional DQE(u,v), complete IEC 62220-1-2 conformity assessment, complete GUM covariance treatment and regulatory conformity remain pending. A separate IEC W_in/W_out pathway is now implemented: raw For Processing flat-fields and orthogonal edge images are transformed by the same calibrated inverse STP; seven output-NPS levels are combined with SNR_in² × detector-plane K_AD and presampling MTF. It emits fourteen one-dimensional horizontal/vertical DQE axial cuts (seven levels × two directions), using absolute NPS_out rather than NNPS, with per-frequency uncertainty propagation under a referenced independence attestation. This does not produce a full two-dimensional DQE(u,v) surface and does not claim complete IEC 62220-1-2 conformity or physical validation. The IEC DQE uncertainty engine now supports either explicitly independence-attested RSS or first-order GUM covariance propagation from externally sourced per-frequency 4×4 correlation matrices (MTF, SNR_in², K_AD, NPS_out), one matrix per exposure level, direction and NPS frequency bin. It validates matrix symmetry, unit diagonal, coefficient bounds and positive semidefiniteness, and retains marginal components/matrices and covariance contribution in each curve. A separate empirical repeat-block engine now estimates Type A covariance and runs paired complete-block Monte Carlo over the nonlinear W_in/W_out DQE equation; a precision-based sample-size planner, strict hashed manifest and acquisition protocol/CLI support the prospective study. Real repeated acquisition blocks have not yet been supplied. Fixed Type B probability models, effective degrees of freedom/coverage, a complete GUM/JCGM 101 evaluation and physical DQE validation remain pending. The result remains fourteen 1D axial curves, not DQE(u,v).

**Boundary:** processed DICOM alone cannot fully disclose tube spectrum, detector calibration/defects or every processing operation. Equipment QA needs phantom measurements, equipment records and qualified physics procedures. Equipment-level QA and per-image QC are separate.

### Phase 4 — Image-Level Quality Gate
Check decodability, dimensions, bit depth, photometric interpretation, PixelSpacing, blank/constant/saturated/clipped regions, noise/contrast indicators, artifacts/truncation and view/laterality/metadata discrepancies. Passing technical checks does not certify diagnostic quality or absence of lesions.

**Current implementation:** basic dimensions/bit-depth/signedness/photometric/spacing validation, constant-image and stored-code clipping profile, and event-style QC integration. Artifact, positioning, noise and diagnostic quality assessment remain unimplemented.

### Phase 5 — ROI & Anatomical Intelligence
Maintain distinct masks:
- M0 valid-pixel mask;
- M1 whole-breast ROI;
- M1b pectoral-region mask for MLO when appropriate;
- M2 tissue-component maps;
- M3 lesion/candidate masks from the independent lesion path.

Compare classical thresholding/morphology/components, FCM/feature clustering, supervised U-Net/nnU-Net and hybrid methods. Check geometry, area, components, holes, contour, border contact, posterior/peripheral coverage, pectoral handling, model disagreement and reference-mask overlap.

Structural validity is not anatomical correctness. A high global Dice does not prove posterior, peripheral or small lesion-bearing regions were retained.

### Phase 6 — BCQE: Breast Composition Quantification Engine
Compare conventional FCM, normalized/adaptive FCM, multidimensional features, optional spatial regularization and supervised tissue segmentation. Map clusters to tissue classes only against appropriate references. Derive adipose, fibroglandular and uncertain/other maps, area fractions and reproducibility.

FCM memberships are fuzzy memberships, not calibrated probabilities or histological truth. Cluster IDs may permute. Do not assume universal raw intensity thresholds across scanners. Any density/composition claim must state representation, ROI, physical scale and reference method.

### Phase 7 — NVCE: Feature / Calibration Experiments
Preserve the historical responsibility: feature experiments and calibration. Do not invent the formal expansion of the acronym.

Study first-order intensity, texture, heterogeneity, morphology, shape, gradients, multiscale features, acquisition/domain descriptors and learned representations. Evaluate feature stability, inter-device/inter-view variation, patient-level nested feature selection, probability calibration, calibration drift and leakage. Correlation does not make a feature a biomarker.

**PR #27 source implementation:** `src/oncoprecision/features/nvce.py` adds a versioned, hash-addressed feature catalog and deterministic descriptive feature extraction over a supplied 2D signal, ROI mask and optional FCM partition. The catalog includes first-order intensity statistics, local texture/gradients and intensity-ranked FCM occupancy descriptors. It also provides controlled perturbation and agreement utilities. These are descriptors, not tissue labels, pathology, calibrated uncertainty or a test-retest study; stability output retains its single-image perturbation evidence boundary. The synthetic unit tests validate deterministic software behavior only.

### Phase 8 — MLLE: 2D Component Measurement
Preserve the historical responsibility: measurement of 2D components. Do not invent the formal expansion of the acronym.

Measure pixel area, physical area when valid spacing exists, dimensions, diameter, perimeter, aspect ratio, compactness, eccentricity, shape, texture and spatial relationships. Preserve coordinate conventions, units, mask/model versions and measurement uncertainty. Do not infer 3D anatomy from 2D projections.

**PR #27 source implementation:** `src/oncoprecision/measurements/mlle.py` adds 2D connected-component and bounding-box geometry utilities with explicit pixel-grid conventions and synthetic geometric fixtures. Physical units are withheld unless pixel spacing is explicitly validated and the processing scale is supplied. Bounding-box area is not represented as lesion-contour area; no 3D tumor volume is inferred. Synthetic geometry tests are software checks, not physical phantom metrology.

### Phase 9 — Detection Intelligence
Detect and localize full-field findings through candidate generation, multiscale detection, refinement and laterality/view-aware aggregation. Potential finding classes include masses, calcifications, asymmetries and architectural distortion where valid annotations support them. Four-view reasoning and comparison with prior studies require reliable examination/patient linkage and are later extensions.

Reference: expert boxes/contours or adjudicated findings. BI-RADS remains a separate radiological endpoint. Primary evaluation includes lesion sensitivity at prespecified false positives per image (FROC), positive-image and patient-level sensitivity, localization overlap and subgroup performance. Thresholds and checkpoints are selected on validation, never test.

**E0.22 paired benchmark:** three randomly initialized detector candidates are trained with the same frozen protocol, patient split, preprocessing and optimizer budget. Each candidate freezes its checkpoint, thresholds and confidence calibration using validation only. One shared receipt binds all candidate checkpoints before test DICOM paths are resolved. The benchmark freeze also binds exact spatial-manifest, split-manifest and AIME DatasetRecord hashes. Test comparisons are descriptive only; candidate choice is fixed by validation.

**Training workflow:** freeze the dataset-specific protocol, freeze the benchmark candidate set against the exact source manifest, split and AIME record, commit both freeze records, run preflight, then train the paired benchmark. Preflight verifies governance and train/validation sources without resolving test DICOM paths. Candidate resumes require hash-valid manifests/checkpoints from the same code commit/tree. A consumed test receipt is never reset.

**Current limits:** bounding-box references only. Point localization, lesion masks, an independent lesion-characterization classifier, epistemic/aleatoric uncertainty, ensemble disagreement, OOD/domain shift and external validation remain separate work. No real source currently passes every admission gate, so no real checkpoint or FROC result is claimed. See ADR-0037 and BENCHMARK_WORKFLOW.md.

**Invariant:** the lesion path examines the full image or a validated tiling strategy. ROI can add context but cannot silently delete out-of-ROI candidates.

### Phase 10 — Malignancy Intelligence
Estimate benign/malignant status only for cases with verified lesion/patient-linked histopathology. Record lesion correspondence, pathology date, multiple lesions/outcomes and inclusion rules. BI-RADS suspicion is not histopathological truth. This phase is blocked until a valid cohort exists; detection/localization can progress independently.

### Phase 11 — Uncertainty & Integrity Engine
Separate data/aleatoric uncertainty, model/epistemic uncertainty, reference/reader ambiguity, FCM membership entropy, segmentation/boundary uncertainty, calibration, ensemble disagreement, OOD/domain shift and stability under justified transformations. Add selective prediction and risk/coverage analysis. A low uncertainty score does not prove absence of cancer.

### Phase 12 — QC Orchestrator (cross-cutting)
QC supervises every stage through contracts and events, not uncontrolled retry loops. Each stage emits input/output references, provenance, software/model version, parameters, metrics, uncertainty, warnings, failures and timestamps.

QC layers: ingestion, acquisition/domain, phantom/equipment, image, ROI/anatomy, composition/features/measurement, detection/classification and deployment monitoring.

States: PASS, WARNING, REVIEW_REQUIRED, ABSTAIN. Dynamic rules are versioned, domain/task-scoped and validated against references. Rule updates cannot silently rewrite historical results. Recovery is bounded and auditable. QC cannot certify the absence of cancer.

### Phase 13 — Evaluation, Benchmark & Evidence Engine
Segmentation: Dice, IoU, pixel sensitivity/precision, HD95/boundary error, posterior/peripheral and lesion coverage.
Detection: FROC, lesion sensitivity, false positives/image, per-patient and localization measures.
Classification: AUROC, AUPRC when warranted, sensitivity/specificity at prespecified operating points, PPV/NPV with prevalence context, Brier/reliability and confidence intervals.
Assurance: fault detection, false alerts, OOD, calibration, risk-coverage and review rate.

Split by patient before patches/augmentation. Hold out centers/manufacturers when sample size allows. Freeze test and analysis. Report denominators, missingness, annotation policy and limitations. Preserve dataset/split/model/code/environment lineage.

### Phase 14 — Research Interface & Reporting
Display source image/metadata, each derived representation and transformation, ROI/tissue maps, lesion candidates, 2D measures, feature/calibration results, uncertainty, QC, provenance, benchmark metrics, warnings and abstentions. The research interface is not a diagnostic report.

### Phase 15 — Hybrid Deployment & Product Infrastructure
Target local DICOM/PACS integration and local inference, institution-controlled image/artifact storage, RBAC, audit logging, optional central management for signed versions/configuration, opt-in aggregate telemetry and no PHI/image export by default. Production DB, object storage, GPU provider, DICOMweb/PACS integration and regulatory pathway follow requirements, security/residency and institutional/privacy assessment.

## 4. Cross-cutting invariants
1. Preserve source DICOM and every derived representation.
2. Missing fields/annotations are unknown, not negative.
3. Patient, exam, image, breast and lesion are separate entities.
4. Split by patient before patches/views cross partitions.
5. Detection labels, BI-RADS and histopathology are different reference types.
6. ROI is never the sole gate for lesion analysis.
7. QC supervises every stage but does not create unbounded retries.
8. Every module has contract, tests, version and evidence.
9. Every substantive change and research result is committed to GitHub.
10. No clinical use or claims from the research prototype.

## 5. Honest implementation-status registry
| Module | Current active-branch status | Existing code/evidence | Remaining work |
|---|---|---|---|
| Research Operating System | PARTIAL | Charter, protocol, ADRs and development framework | Literature registry, pathway decisions, preregistration |
| Data Intake/Governance | PARTIAL | Registry, hashes, duplicate detection, HMAC linkage, privacy reports and synthetic E2E tests | Dataset-specific adapters, legal/privacy review, annotation/exam/lesion linkage |
| AIME | PARTIAL | Strict 2D mammography SOP gate, 8/16-bit decode, metadata, modality/VOI representations and provenance tests | Full codec matrix, advanced LUT and IOD edge tests, external dataset validation |
| Physics-Aware | SPECIFIED | Research direction only | Physical model, validated constraints and experiments |
| Scanner Characterization | PARTIAL | Deterministic vendor/model/software/detector-class signature; DICOM geometry, exposure, compression, filtration and detector facts with tag/unit provenance | Multi-vendor cohort validation, institutionally approved physical-unit linkage, manufacturer profile mapping and domain validation |
| Quantitative Self-Testing | PARTIAL | Typed immutable QA evidence records/evaluator; IAEA §4.2.10 PMMA uniformity; IAEA §4.2.9 DR/CR response/noise; balanced temporal precision; IAEA §4.2.11 directional slanted-edge MTF; single-/seven-level 2D NPS/NNPS; separate NNPS-based DQE research engine; IEC W_in/W_out path with inverse STP, seven-level absolute NPS_out, orthogonal MTF, traceable K_AD links and 14 directional axial DQE curves | Physical phantom/physicist concordance, dosimeter/edge-tool traceability, physical STP/SNR_in²/spectrum/HVL/K_AD validation, full 2D DQE(u,v), full GUM covariance treatment, broader reproducibility, manufacturer CR normalization, ACR scoring, complete IEC 62220-1-2 validation, HVL/dose/AEC metrology and signature verification |
| Image-level QC | PARTIAL | Pixel integrity, encoding, spacing, clipping profile and event integration | Artifacts, positioning, noise and validated rules |
| ROI | PROTOTYPE | Otsu/largest-component candidate, structural checks | Expert masks, anatomy model, pectoral/posterior/peripheral evaluation |
| BCQE | PARTIAL | Classic FCM primitive | Adaptive/spatial FCM, tissue mapping and quantitative validation |
| NVCE | NOT IMPLEMENTED | Scope recorded here | Feature extraction, stability and calibration experiments |
| MLLE | NOT IMPLEMENTED | Scope recorded here | Validated 2D measurements, units and uncertainty |
| Detection Intelligence | PARTIAL | Three-family paired benchmark, exact dataset/split/AIME bindings, validation-frozen checkpoints/thresholds, one shared test receipt, FROC and patient-clustered endpoints | Real source admission/training; point/mask localization; separate characterization; OOD/epistemic uncertainty and external validation |
| Malignancy Intelligence | BLOCKED | Classification metric primitives only | Valid pathology-linked cohort, classifier and validation |
| Uncertainty | PARTIAL | FCM normalized membership entropy | Ensembles, calibration, OOD and segmentation uncertainty |
| QC Orchestrator | PARTIAL | Basic QC and stage-event aggregation | Full contracts, versioned rules and reference-based validation |
| Evaluation Engine | PARTIAL | Metrics and patient split checks | Dataset runners, CIs, subgroup and external benchmarks |
| Research Interface | NOT IMPLEMENTED | CLI JSON output | Viewer, overlays and experiment/report UI |
| Hybrid Deployment | SPECIFIED | Target architecture/governance only | Local inference service, PACS, security and release engineering |

Documentation of a module is not implementation. This table must be updated as code and tests are delivered.

## 6. Ordered implementation phases
- **P0 — Research control:** evidence registry, research questions, pathway, protocol and module contracts.
- **P1 — Data & AIME:** licensing, patient linkage, DICOM semantics, decoding and provenance.
- **P2 — Physics/scanner/image QC:** acquisition profiles, image QC and separate phantom/equipment QA protocol.
- **P3 — ROI/anatomy:** expert masks, classical/FCM/U-Net comparisons, anatomical integrity.
- **P4 — BCQE:** FCM variants, supervised tissue mapping, composition validation.
- **P5 — NVCE + MLLE:** feature/calibration experiments and 2D component measurements.
- **P6 — Detection:** spatial labels, patient-grouped data, full-field detector and FROC.
- **P7 — Malignancy:** pathology-linked cohort and separate classifier.
- **P8 — Uncertainty + complete QC:** calibration, ensembles, OOD, ROI/lesion discordance and versioned rules.
- **P9 — Integrated research demo:** intermediate outputs, provenance, warnings, abstentions and reproducible metrics.
- **P10 — Mexican institutional pilot / global expansion:** independent validation, regulatory review and hybrid deployment.

## 7. Module acceptance
A module is complete only when it has a reference-backed specification, input/output contract, source code, unit/integration tests, failure/abstention behavior, version/provenance and measured acceptance criteria. A placeholder or importable class is not implementation.

Every module change updates source, tests, master map and docs/STATE.md in the same pull request.


## Phase 3 uncertainty addendum — empirical IEC DQE

The IEC DQE path now has an experimental shared-uncertainty engine in `src/oncoprecision/phantom/iec_empirical_uncertainty.py`. It consumes complete repeated blocks: one unique STP calibration shared within each block by both directional MTF acquisitions and all seven NPS levels, with paired detector-plane K_AD values and source-image provenance. The block is the Monte Carlo resampling unit, and a single sampled block index is reused across all fourteen curves and frequency bins so measured cross-component/cross-output dependencies are retained.

The engine estimates per-frequency relative covariance for MTF, SNR_in², K_AD and NPS_out. It also reports diagnostic Pearson correlations between each block's STP slope/intercept and those four components. These diagnostics are not added as extra DQE sensitivity terms because the MTF/NPS outputs already include the shared calibration transformation. Undefined Pearson coefficients are omitted where either variable has zero variance (notably normalized MTF at DC). It compares first-order log-sensitivity propagation against the empirical nonlinear W_in/W_out Monte Carlo distribution. The comparison is classified only when a study-specific tolerance is declared.

This is an implemented software method, not an empirical detector result: no real repeated acquisition blocks have yet been supplied. Shared Type B sources held fixed across blocks, including dosimeter certificate uncertainty and common detector/processing references, remain outside the empirical estimate and need a separate probabilistic model. The empirical discrete resampling output is not a complete JCGM 101/GUM evaluation and its 2.5th/97.5th percentiles are not GUM coverage limits. The output remains fourteen 1D axial curves; no full 2D DQE surface is constructed.


### Phase 3 addendum — IEC DQE empirical repeat-study operations

A complete-block repeat-study workflow is now implemented:
- `IECDQEExperimentalBlock` binds a unique STP calibration to both directional MTF acquisitions and seven NPS/K_AD levels within one independent session.
- Each block requires at least three distinct STP source acquisitions with SHA-256, measured first-HVL evidence within a study-declared reference/tolerance, and unique gap-free acquisition indices 1–9 across two MTF and seven NPS/K_AD acquisitions. The protocol may randomize/counterbalance NPS exposure order; actual sequence indices are preserved.
- A Fisher-z confidence-interval precision planner estimates independent block count for prespecified Pearson correlation precision and optional Bonferroni family-wise adjustment. Five is only the algebraic full-rank floor. Worked examples for a 0.20 absolute half-width at 95% family-wise confidence are 173 blocks for one primary condition × six component pairs, and 514 blocks for 14 curves × 128 bins × six pairs.
- Schema version 1 and strict loader reject duplicate JSON keys, unknown fields and unsupported schema versions; exact input manifest SHA-256 is included in the analysis artifact.
- CLI commands expose prospective planning and empirical analysis. The protocol defines authorized acquisition, provenance, randomized sequencing, stop/abstention conditions and statistical interpretation.

**Implementation references:** `docs/decisions/ADR-0015-iec-dqe-repeat-study-design.md`; `docs/qa/IEC_DQE_REPEATABILITY_PROTOCOL.md`; `schemas/iec-dqe-repeat-study.schema.json`.

**Boundary:** this is software/protocol readiness, not physical evidence. No real independent mammography repeat blocks have yet been analyzed. Type B input PDFs, common calibration-source uncertainty, effective degrees of freedom/coverage and a complete GUM/JCGM 101 evaluation remain pending. No equipment/clinical acceptance or full DQE(u,v) result is generated.


## 10. MVP 0.1 implementation authority

The complete build specification and exact development tasks for every phase are now maintained in:
- `docs/product/MVP_0_1_BUILD_SPEC.md`;
- `docs/product/MVP_PHASE_INSTRUCTIONS_P0_P5.md`;
- `docs/product/MVP_PHASE_INSTRUCTIONS_P6_P10.md`;
- `docs/product/MVP_PHASE_INSTRUCTIONS_P11_P15.md`;
- `docs/product/MVP_EXECUTION_BACKLOG.md`.

The MVP documents distinguish already implemented code from required integration, new engineering, physical evidence and research evaluation. They do not change the current status table above. A documented task is not a completed module.


## 11. MVP 0.1 staged release and assurance authority

The P0–P15 module identity remains unchanged. MVP 0.1 release packaging is staged as MVP-0A through MVP-0E in docs/validation/master_validation_matrix.json. The stages are cumulative; conditional malignancy is permitted only as explicit NOT_AVAILABLE when pathology linkage is absent. Remote dataset-recovery connectors are outside MVP 0.1 because controlled local-folder intake is the first boundary.

Current code status and the exact phase-to-MVP crosswalk are documented in docs/product/MVP_0_1_INTEGRATION_ASSESSMENT.md. The development execution and dependency ordering are governed by docs/development/MVP_INTEGRATED_DEVELOPMENT_SYSTEM.md.

Every source change must include relevant tests and update this phase map, docs/STATE.md and the machine-readable validation matrix. The complete diff must be independently reviewed. GitHub Actions performs automatic static/type/security, regression, package and dependency checks; CI does not establish scientific, physical or clinical validity.


### Continuous-assurance regression slice — 2026-12-12

The first Ruff bug-pattern pass led to narrow fixes in FCM iteration diagnostics, IEC DQE loop bindings, repeated-block grid checks and adjacent-level/session iteration. The master-validation-matrix loader now rejects malformed tier, conditional-policy and out-of-scope records without uncaught attribute/key errors. Regression tests are registered in the validation matrix. Import-order-only baseline issues are not mass-reformatted under this change.

## 15. MVP-0A local acquisition integration contract

The current controlled-folder implementation reuses the existing intake engine, governance registry, AIME reader and pixel-representation layer. It does not introduce a second ingestion service.

1. Admission before decode: a dataset record is ACCEPTED only when the license/use evidence, authorization reference/date, responsible party, consent/ethics disposition and privacy state are explicit. A denied record is REJECTED; any missing/ambiguous evidence is REQUIRES_REVIEW. Only ACCEPTED records may enter AIME pixel processing.
2. Content identity: the source file SHA-256 is the identity of a binary object. Exact-content duplicates are counted once with duplicate_count; different files are not collapsed merely because they share a patient or study. The patient/study/series/instance hierarchy uses keyed HMAC pseudonyms.
3. Per-file outcome: each manifest entry has one processing decision (NOT_ATTEMPTED, QUARANTINED, ABSTAINED, PROCESSED, or PROCESSED_WITH_REVIEW) and stable reason codes. A decode failure is linked to that file hash and does not suppress the result for another file.
4. AIME boundary: the reader continues to accept only the tested 2D single-frame digital mammography baseline. Native syntaxes and exact decoder behavior are bounded by tests; unsupported or failed decoding abstains. Stored pixels remain immutable and all derived representations carry algorithm/parameter/hash lineage.
5. Scanner registry: facts are DICOM-declared and preserve source-tag/unit provenance. The signature denotes a manufacturer/model/software/detector class, not a unique scanner or a physical calibration.
6. Technical QC: ruleset 1.1.0 serializes rule IDs, rule versions and severity (INFORMATIONAL, WARNING, HARD_FAILURE). It checks shape/encoding/frame/grayscale integrity, finite values, spacing, intensity summaries and code-value boundary occupancy. Boundary occupancy is a warning only; no clinical artifact, positioning or diagnostic-adequacy label is inferred.
7. Dossiers and reports: one versioned machine-readable dossier is produced per pseudonymized patient/study pair. Missing study linkage yields a per-instance dossier rather than an inferred group. Dossiers reference source and derived hashes, image processing, scanner profile, QC and software versions. The CLI emits a dataset-level intake_report.json last as the run-completion marker.

MVP-0A evidence boundary: synthetic fixtures verify software behavior. Real cohort admission, external rights evidence, institutional de-identification review, pixel-burned PHI assessment, independent DICOM/decoder comparison and scanner/physics benchmarks remain separate evidence requirements. These integration contracts do not establish diagnostic quality, physical calibration, clinical validity or regulatory readiness.

## Phase 0 — executable Research Operating System control

The first implementation slice is documented in docs/research/RESEARCH_OPERATING_SYSTEM_P0.md. The controlled-intake pathway is linked to its evidence registry, DRAFT synthetic software protocol, regression tests and dataset-intake-governance matrix row.

The command oncoprecision research validate-workspace checks evidence IDs and source provenance, safe repository paths, pathway-to-evidence/matrix traceability, protocol-to-pathway consistency, patient-grouped research splits and protocol-lock integrity.

P0 is PARTIAL / UNIT_AND_SYNTHETIC_TESTED. Only the dataset-intake/governance pathway is seeded. Other endpoint pathways, external source audit, signed preregistration and immutable experiment/run registry remain open. Passing the validator is not scientific or clinical validation.


## P0 — research pathways, source audit and experiment registry

The six-pathway catalog defines separate reference standards for intake/governance, ROI anatomy, BCQE composition, full-field localization, histopathology-linked malignancy and physics/equipment QA. It deliberately separates BI-RADS reader categories from pixel masks and VBD, reader localization from pathology, and patient-image QC from equipment QA. Malignancy remains BLOCKED pending lesion-to-specimen linkage.

The source ledger records primary URLs/DOIs, versions/dates, review depth, rights/DUA and limitations. Browser-reviewed seed sources have null raw-body hashes. Metadata retrieval is allowlisted, bounded and does not download clinical data. The experiment registry binds frozen protocol, dataset/split audit, preprocessing/config, code commit/tree, environment/seeds/endpoints/reference/statistical plan and append-only run events. Details are in docs/research/RESEARCH_PATHWAY_METHODS.md, SOURCE_AUDIT_AND_RETRIEVAL.md and EXPERIMENT_REGISTRY.md.


## E0.16 — immutable run input snapshot

The execution control path captures exact input bytes into a local, content-addressed store before `RUN_STARTED`. The capture boundary includes the experiment manifest and all bundle-referenced repository files, the complete intake-run directory and the complete source directory. A canonical path-minimized manifest binds each opaque input ID to its scope, SHA-256 and byte size; deduplicated blobs are copied into an isolated workspace for repository, intake and source inputs.

The integrated `run-pathway` command independently reconciles the captured inventory with the still-live inputs before bundle admission/start. The adapter is rebound to the snapshot workspace and never reads the original source directories during its execution. The snapshot hash is included in the `RUN_STARTED` execution-context digest and the result report; result registration and later `verify-results` reopen and re-hash the manifest, blobs, workspace files and inventory.

Capture rejects symlinks/special files and observed per-file copy drift, enforces a configurable byte limit (2 GiB default), and leaves original path strings out of the snapshot manifest and registry. The local workspace retains relative filenames to preserve validator semantics.

**Boundary:** this is a stable per-file capture, not a filesystem-wide atomic instant. Local SHA-256 receipts and read-only permissions are not a signature, trusted timestamp, WORM or privileged-user security boundary. The snapshot is a software provenance control tested with synthetic fixtures; it does not establish scientific or clinical validity and does not implement a scientific pathway runner.


## E0.17 — signed execution provenance

The integrated run-pathway CLI adds Ed25519 execution provenance to the E0.16 input-snapshot lifecycle. An administrator enrolls an external public key under an explicit executor ID and exact runner allowlist. The private key remains outside all captured repository/source/intake/run-root trees; run-pathway refuses configurations that would capture the private key or trust-store file.

`RUN_STARTED` binds executor ID, key fingerprint, the exact trust-store digest and a random nonce into the execution-context hash. The runner emits a detached `execution-attestation.json` that signs the canonical experiment/bundle/snapshot/start-event identity, runner/version, declared runtime/seeds, report payload and output-artifact set. The run stores the exact public trust policy used at start and records both it and the attestation as hashed report artifacts.

Result registration and independent verify-results require the current administrator-managed trust store and validate the signature against the captured execution-time policy and current revocation state. An administrator can revoke a key; future verification then rejects attestations signed by that key. The trust store is supplied separately by the verifier and must be provisioned/protected independently of the local registry and run files. It must be outside the run root and, on POSIX, not group/world writable.

**Threat boundary:** executor IDs are operator-declared and key-possession-based, not hardware/host attestation. Timestamps are local wall-clock values, not TSA-backed trusted time. This increment adds no HSM/TPM/KMS, OS keystore, remote transparency log, external witness or WORM store. A local privileged actor remains capable of rewriting local trust/registry/run data. The Ed25519 signature establishes integrity/authenticity of the attested statement under the supplied trust anchor, not scientific truth, clinical validity, data rights or physical measurement accuracy. The synthetic governance adapter remains the only enabled runner.



## E0.18 — multi-run replication and bounded recovery

The first multi-run implementation preserves the E0.17 one-run-per-registry contract. A campaign ledger is bound to one immutable manifest and verified bundle; each repetition attempt receives a new run ID, run root and isolated E0.17 registry database. This avoids reinterpreting historical event sequences or permitting additional RUN_STARTED events after a terminal state. The parent ledger cross-links the per-attempt start-event digest, executor/key/trust-store identity, input-snapshot digest, result-report digest and terminal completion/failure event.

Replicate count and attempts per replicate have explicit bounds. The deterministic idempotency key and unique run-ID inventory prevent replaying a prior attempt. A retry requires an explicit event with failure reason and authorizing role; each retry retains the prior failed evidence and uses a new registry and run root. Recovery reconciles durable event evidence; it does not resume an interrupted Python process. If RUN_STARTED is present without a terminal event, closure is blocked until an operator confirms the executor process is stopped. A signed completed attempt is reconciled only after verification with the current external trust store.

The present policy is intentionally narrow: only the synthetic deterministic intake/governance adapter is allowed, and every attempt keeps the immutable manifest seed set because the adapter declares `randomness_used=false`. Passing the campaign proves repeatability of this software-contract pathway and integrity of the local campaign-to-run links, not statistical independence, model performance or clinical/physical validity. Both campaign and per-attempt registries are local append-only/tamper-evident SQLite files, not WORM or externally anchored evidence.



## 12. Replication analysis and statistical aggregation (E0.19)

E0.19 sits above the E0.18 campaign and E0.17 per-run evidence registries. It does not alter either event chain. The analyzer first requires current-trust-store verification of every completed attempt's signed result evidence, then selects one final completed outcome for each logical replicate slot; retry attempts never increase N.

There are two different outputs:

- **Operational repeatability:** for the only currently enabled deterministic synthetic governance runner, E0.19 compares endpoint assertion outputs across verified runs and returns `DESCRIPTIVE_ONLY`. No inferential statistics are calculated because the current runner declares `randomness_used=false`.
- **Scientific aggregation interface:** future research/phantom runners must bind a frozen statistical analysis plan, preregister every independent unit, emit signed unit-assignment and unit-evidence artifacts, and complete every fixed-N slot. The initial continuous primary-endpoint estimator computes the unweighted mean and a two-sided Student-t confidence interval from the between-replicate standard deviation, with (N-1) degrees of freedom. It does not use within-run image/lesion/pixel counts or report sample_size as independent N.

Schema 1.0 supports disjoint patient-cohort replicates for `RESEARCH_COHORT` and independent acquisition blocks for `PHANTOM_MEASUREMENTS`. Fixed-N stopping, a minimum of three replicate slots, fail-closed missingness, a single primary endpoint, identical endpoint units/methods and a unique unit hash per slot are mandatory. Pooled-patient estimands, binary endpoints, hierarchical models, bootstrapping, repeated-measures designs, secondary-endpoint inference and multiplicity control require separate preregistered analysis modules.

**Implementation boundary:** E0.18 currently admits only the synthetic governance adapter; therefore the live E0.19 CLI currently produces descriptive-only summaries. The inferential interface is not a claim that patient-level mammography or physical QA runs are implemented or validated. Signed assignment artifacts show which unit/evidence was declared and recorded; they do not by themselves prove scientific independence or reference-standard validity.

See `docs/research/REPLICATION_ANALYSIS_CONTRACT.md` and ADR-0031 for the complete statistical, evidence and limitation contract. Current implemented status is recorded in `docs/STATE.md`.


## 13. E0.20 — multi-dataset, multi-pathway training and benchmark architecture

E0.20 is the shared training/analysis integration layer for the full MVP 0.1, not a single BCQE density classifier. OncoPrecision must support task-specific workflows across ROI/anatomy, BCQE, NVCE, MLLE, full-field lesion detection, conditional pathology-linked malignancy, uncertainty/QC, and separate physical/equipment QA. The patient-image and equipment/physics paths share provenance and scanner/QA references but do not share labels or endpoints.

The canonical architecture and source/task rules are recorded in:
- `docs/research/MULTI_DATASET_MULTI_PATHWAY_TRAINING_ARCHITECTURE.md`;
- `docs/research/registry/task_dataset_compatibility.json`;
- ADR-0032 and the MVP 0.1 build specification/backlog.

### Task-specific methods

- ROI/anatomy: existing Otsu/largest-component baseline; supervised U-Net/nnU-Net only with dual-reader whole-breast and MLO pectoral masks.
- BCQE: B0 intensity FCM; B1 normalized multi-feature FCM; B2 spatial FCM only if justified; B3 supervised tissue segmentation only with pixel-level tissue masks. FCM membership remains ambiguity, not calibrated tissue probability.
- BCQE reader-density agreement: separate ordinal image-label adapter using Mammo-MX D1-D4. This is not the supervised tissue segmentation task.
- NVCE: versioned intensity/texture/morphology/acquisition feature panel with nested patient-grouped feature selection, repeatability and calibration experiments.
- MLLE: deterministic unit-safe 2D area/shape/length measurements over verified masks/boxes, not another classifier.
- Detection: full-field or coordinate-safe tiled detector (Faster R-CNN + FPN or ADR-selected equivalent) over source-specific spatial annotations; FROC/lesion sensitivity/FP-image, with all images grouped by patient before patching.
- Lesion segmentation: separate contour/mask task with Dice/IoU/HD95 only where pixel-level reference contours exist.
- Malignancy: separate lesion crop/context classifier only after image-lesion-patient-specimen-histopathology correspondence is audited; otherwise BLOCKED/NOT_AVAILABLE.
- Physics/equipment QA: physical metrology, not an ML classifier; requires independent acquisition blocks, traceable instruments and qualified physicist review.
- Uncertainty/OOD: separate FCM, segmentation, detector, calibration, reference ambiguity and metrological uncertainty; validation-only thresholds.

### Dataset-task separation

- Mammo-MX: reader-density agreement and Mexican-domain characterization; D1-D4 are not tissue masks and unbiopsied cases are not pathology-negative.
- VinDr-Mammo: full-field reader localization boxes under credentialed DUA; not histopathology.
- CBIS-DDSM: candidate lesion localization/ROI and eligible pathology-linked subset after case-level audit; digitized-film domain remains separate from native FFDM.
- INbreast: candidate spatial localization/lesion contours pending source, rights, patient-linkage and annotation audit.
- Institutionally authorized expert-mask cohort: whole-breast/pectoral and tissue-component supervised segmentation.
- Phantom/repeat-block acquisitions: physical QA/metrology only.

A dataset can be valid for one task and blocked for another. The registry's POTENTIAL_AFTER_AUDIT state does not grant legal permission or establish reference validity. Required gates for rights, local authorization, privacy, patient linkage, annotation semantics, known negatives, pathology and patient-grouped split must be met for that exact task/dataset pair. Cross-dataset pooling requires a separate preregistered harmonization/domain experiment; it is never the default.

### Current E0.20 code

The E0.20 branch contains a first Mammo-MX BCQE reader-density adapter: source acquisition/audit, patient-grouped splits, a non-pretrained CNN baseline, ordinal metrics and run provenance. This is one task implementation only.

The branch now also defines the multi-pathway task catalog, dataset-compatibility registry, fail-closed eligibility evaluator, CLI and synthetic tests. It does not yet contain trained ROI, supervised tissue, full-field detection, lesion-segmentation or pathology-linked malignancy engines, nor complete NVCE/MLLE integration. Those remain explicit backlog tasks with their own reference gates.

No full dataset acquisition, local governance approval, real model training, external validation, physical acquisition validation or clinical validation is claimed. GitHub Actions must allocate runners and execute its tests before software validation can be claimed. See ADR-0032 and `docs/research/MULTI_DATASET_MULTI_PATHWAY_TRAINING_ARCHITECTURE.md`.



## 14. Data Intelligence & Dataset Foundation

The source-discovery and admission stage is a common gate for every research pathway. It composes the source-audit registry, dataset-source profiles, task/dataset compatibility, source-adapter state and AIME governance record. Its decision is specific to a dataset release and task—not a global `dataset_ready` flag.

### Admission contract

`source profile → source-audit references → task compatibility → source adapter availability → AIME DatasetRecord admission → source/task evidence → patient-level split → task adapter`

A candidate source is not an import authorization. Every external profile must resolve to reviewed source-audit records, and its primary URL/identifier must match the reviewed source. A browser-reviewed record without retained raw bytes remains explicitly unhashed. Unknown rights, missing access evidence, unpinned releases and unavailable adapters fail closed.

The unified CLI is `oncoprecision-data catalog` for discovery and `oncoprecision-data eligibility --task <task-id> --dataset <dataset-id>` for one task/source decision. It does not download data, authenticate external DUA documents or create participant mappings.

### Dataset-specific constraints

- **Mammo-MX:** use D1-D4 only for reader-density agreement; B0-B6 is separate. No pixel tissue masks or pathology-negative cohort is inferred.
- **VinDr-Mammo:** PhysioNet v1.0.0 is restricted to registered users with the signed dataset DUA. A study/exam identifier is not a longitudinal patient key; source annotation audit is distinct from detector training readiness.
- **CBIS-DDSM:** keep digitized film separate from native FFDM. TCIA reports 1,566 participants represented by 6,671 DICOM PatientIDs; participant crosswalk precedes HMAC grouping and splits. General ROI localization, bounding boxes, mass-refined ROIs and expert lesion contours are not interchangeable.
- **INbreast:** DICOM/XML mapping and polygon semantics require source-specific import validation. No formal license is inferred from public availability; written reuse terms must be reviewed.
- **Local masks:** whole-breast, pectoral, tissue-component and lesion targets remain separate, dual-reader adjudicated products.
- **Phantom acquisitions:** use independent acquisition blocks and physical traceability; never route them into patient-image ML tasks.

Patient partitions are frozen before any crop, ROI extraction, tile, patch, resampling cache or augmentation. Derived artifacts preserve the source image hash, patient-group HMAC, transform version/parameters and invertible coordinate mapping. Cross-dataset pooling remains prohibited until source ontology, reference semantics, patient linkage and acquisition domains are independently harmonized and preregistered.

### Implementation boundary

The unified catalog and fail-closed eligibility API are implemented alongside existing AIME, Mammo-MX, VinDr-Mammo, spatial and mask systems. CBIS-DDSM and INbreast source-specific import/annotation adapters remain NOT_IMPLEMENTED; the catalog reports this instead of silently routing them through a generic DICOM reader. This foundation is software infrastructure, not evidence of external rights, patient privacy, annotation validity, model performance or clinical authorization.


### E0.22 — paired detector benchmark
The executable workflow and failure semantics are documented in docs/research/pathways/full-field-detection/BENCHMARK_WORKFLOW.md. BENCHMARK.json remains a DRAFT template until bound to a dataset-specific FROZEN Research OS protocol, accepted source record, exact spatial manifest and patient split.


## E0.26 — Platform integration registry and storage ports

The executable module map is `docs/integration/platform_module_registry.json`. It identifies module purpose/owner/state, source paths, typed input/output ports, hard scientific limits and dataflow connections. `python scripts/validate_platform_integration.py` checks path existence, module uniqueness, port type equality, DAG acyclicity, control-plane links and storage adapter declarations. The graph describes intended handoffs; it does not claim all connections have runtime adapters or real data.

The storage boundary is defined by `oncoprecision.storage.ports`: ObjectStore, MetadataRepository, IdentityVault, DicomArchive and AuditEventSink. `LocalContentAddressedObjectStore` is the first local reference adapter, keyed by SHA-256 and verifying bytes on read. Other ports remain interfaces. Do not create remote services until workloads, security/residency, access, retention, concurrency, backup/restore and cost have been reviewed. Existing SQLite experiment lifecycle remains authoritative; do not build a second experiment registry.

Detection and Tissue/Quantitative remain sibling scientific pathways after common image admission. ROI is context and cannot hard-exclude full-field detector search. Malignancy remains blocked until lesion-specific specimen/histopathology linkage passes. The platform remains research-only.


### Cross-platform cleanup of failed immutable input snapshots

The E0.16 input snapshot implementation now treats read-only cleanup as a parent-directory permission problem on POSIX as well as a read-only file-attribute problem on Windows. When `shutil.rmtree` reports a failed operation, cleanup clears write/execute restrictions on the target and its parent (without following symlinks) before retrying the same operation. This applies only to incomplete/failed snapshot cleanup; verified active-run snapshots remain immutable. The regression fixture makes both files and nested parent directories read-only.


## 17. Foundation interoperability contracts v1

The cross-block contract envelope defines versioned Dataset, Image, Task, Experiment and Result objects. Normative specifications live under `docs/contracts/`; Draft 2020-12 JSON Schemas live under `schemas/contracts/v1/` and are packaged byte-identically under `src/oncoprecision/contract_schemas/v1/`.

The installed CLI exposes `oncoprecision validate-contract` through `src/oncoprecision/contract_validation.py`. It rejects duplicate JSON keys, non-finite numbers, invalid schema structures and selected cross-field inconsistencies. The clean wheel must include the packaged schema resources so validation does not depend on the source checkout.

This common layer complements existing detailed owners:
- Dataset rights/admission and exact source/task eligibility remain with DatasetRecord, AIME and the canonical DataCatalog.
- Patient linkage, annotation semantics, coordinate conventions and frozen splits remain source/task-specific.
- Experiment lifecycle, immutable bundles, snapshots, execution provenance, Registry events and result evidence remain with the canonical Experiment Registry.
- Pathway-specific protocols, reference standards, endpoints and metrics remain separate.

The contract validator is structural interoperability assurance only. It does not grant source rights, verify a patient crosswalk, certify annotations, run a pathway, or establish scientific/physical/clinical validity. The optional AIME `intake --emit-contracts` bridge is not yet ported into the current E0.31 CLI/pipeline; it must be adapted and tested as a separate increment rather than replacing the newer intake/worker code.


## 18. AIME → Dataset/Image/Task interoperability bridge

The canonical AIME intake now optionally emits Foundation Contract v1 artifacts using the already processed `DatasetResearchOutput` and the canonical DataCatalog. Enable with `oncoprecision intake ... --emit-contracts`; the optional evidence input supplies only literal-boolean audit decisions and non-identifying SHA-256 evidence references. The non-secret identity-key version label is provenance metadata, never the secret itself.

The bridge emits one Dataset contract, one Image contract for each image that actually passed through AIME processing, and the canonical Task contracts with source/task eligibility decisions. It does not create annotations, labels, patient identities, permissions or new splits. An image rejected by the DatasetRecord/AIME gate is not emitted as an IMAGE contract. Missing or incomplete source evidence remains UNDER_REVIEW/BLOCKED/POTENTIAL_AFTER_AUDIT.

The contract documents, validation report and bundle manifest are included in the same intake artifact inventory before `run_integrity_manifest.json` is generated. The existing `intake verify-run` verifier therefore checks their exact persisted bytes and references alongside the other AIME artifacts. A failed bridge produces an explicit failure receipt and non-zero CLI exit status; the original governance/intake outputs remain available for audit.

**Runtime boundary:** this is an AIME-owned, optional contract-output adapter. It does not create a second DICOM reader, dataset catalog or experiment registry. It does not, by itself, prove all E0.27 platform runtime connections are wired. The platform module registry's runtime-edge states remain unchanged until producer/consumer conformance tests execute through the canonical runtime.



## 16. Canonical consolidation chain and continuity (ADR-0040, E0.36)

The current integration continuation is `integration/aime-contract-bridge-20261215` (PR #26), stacked on PR #25 Foundation Contracts v1 and PR #24 E0.20 + E0.31 runtime consolidation. The original PR #23 was closed unmerged as a mergeability probe and is superseded by PR #24. See `docs/integration/MASTER_CONSOLIDATION_PLAN.md` and ADR-0040 for the exact branch/PR history, current CI evidence and no-rebuild policy.

The latest PR #26 tree was checked for the E0.20-only CBIS-DDSM/INbreast audit files, source modules/scripts/tests, ADR-0038 reader-agreement decision and Experiment Registry pathway-integration contract; those assets are present alongside the newer source-adapter APIs and AIME contract bridge. Their public API ownership remains a migration task, not a reason to recreate them.

This is one platform with parallel scientific pathways: ROI→BCQE→NVCE→MLLE; independent full-field Detection; conditional pathology-linked Malignancy; separate physical/phantom QA; all sharing governed Data/AIME, Experiment Intelligence, storage, uncertainty/QC, evaluation and reporting. The current PR #28 integration branch has 30/33 non-malignancy edges runtime-conformance verified and three Malignancy edges blocked by policy. Structural integration and synthetic CI do not equal real-data execution or external scientific validation.


### Authoritative DatasetRecord binding for contract eligibility

The optional AIME contract bridge receives the exact `--dataset-record` file used by the intake command. Before task eligibility is evaluated, the bridge reopens that file through the canonical DataCatalog's `dataset_record_path` interface and compares the persisted record with the in-memory DatasetRecord that AIME used for admission. A missing/invalid file or any record drift fails closed. The bridge does not pass an in-memory record through a parallel admission API and does not replace the DataCatalog.


## 19. Executable non-malignancy pathway integration — PR #28

The canonical runtime has typed adapters for the active non-malignancy paths. The 33-edge graph remains intact: 30 non-malignancy edges are runtime-conformance verified through producer and consumer adapters, while the three edges touching Malignancy are explicitly BLOCKED_BY_POLICY.

Data Intelligence produces annotation_set and patient_split from the canonical SPATIAL_MANIFEST nested in the governed SourceInventoryRequest. It reuses the existing spatial-manifest validator and patient-grouped split generator; invalid or insufficient source evidence blocks those outputs. The annotation payload excludes filesystem paths and keeps UNKNOWN images out of supervised references. Pixel access remains separately gated per admitted asset.

The active chain reuses existing AIME/DICOM admission, image-level QC, ROI candidate generation, BCQE composition, NVCE feature extraction, MLLE 2D measurement, scanner characterization, uncertainty, QC aggregation, Evaluation, Experiment Registry receipt boundary and research dossier. It does not duplicate the Dataset Catalog or Experiment Registry. Runtime adapters never create or complete Experiment Registry events.

Scientific boundaries remain explicit: ROI is a candidate, FCM is unsupervised membership, NVCE is descriptive, MLLE is 2D pixel geometry without validated physical units, Detection is full-field and abstains without a frozen model, and Evaluation is NOT_AVAILABLE without an adjudicated reference and sealed test evidence. Malignancy is not executable.

The research-space infrastructure module is SPECIFIED_ONLY, has no dataflow ports and does not alter the 33-edge graph. It defines secure compute, data custody, electrical/HVAC/network/backup prerequisites, functional zones and a separately licensed phantom/physics QA environment. No physical facility installation or commissioning is claimed.

The conformance suite uses synthetic fixtures only. A successful software handoff does not establish real-cohort training, external benchmark performance, metrological validity, institutional approval or clinical readiness.


## 20. DatasetRecord immutability regression fixture

The AIME contract-bridge mismatch regression test constructs a divergent persisted record with `dataclasses.replace`; it does not mutate `DatasetRecord.version`, because DatasetRecord is intentionally frozen. This preserves the negative `DATASET_RECORD_PATH_MISMATCH` test without weakening the admission or contract checks. The correction is test-fixture-only and does not upgrade any platform runtime edge or dataset-readiness status.


## 21. Local workflow supervisor — controlled-folder intake to verified run

The local workflow supervisor is an orchestration command over existing canonical owners, not a parallel platform subsystem.

\`\`\`text
Operator-managed local source folder + DatasetRecord + local identity-key environment variable
        |
        v
PRE-FLIGHT (no pixel decode, no output writes)
  - validate DatasetRecord and fail-closed academic-use gate
  - check key availability and minimum length
  - reject source symlinks, empty source, path collisions and output inside repository/source
        |
        v
CANONICAL CLI: intake
  - DatasetRegistryStore / DatasetRecord
  - ingest_directory: source inventory, SHA-256 and pseudonymous linkage
  - rights/admission decision before AIME
  - supported 2D DICOM decode and stored/modality representations
  - image profile, scanner characterization and technical QC
  - per-study dossiers, pixel artifacts, manifests and final intake report
        |
        v
CANONICAL CLI: intake verify-run
  - independently reopens persisted run
  - checks manifests/dossiers/pixel artifact hashes and optional source-folder correspondence
        |
        v
LOCAL WORKFLOW SUMMARY (outside integrity-sealed run)
  VERIFIED | VERIFIED_WITH_REVIEW | VERIFIED_WITH_WARNINGS
  VERIFIED_GOVERNANCE_BLOCKED | FAILED
\`\`\`

Implementation: \`src/oncoprecision/local_workflow.py\`; CLI: \`oncoprecision local-run\`; tests: \`tests/test_local_workflow.py\`; operator procedure and ZIP crosswalk: \`docs/integration/LOCAL_AUTOMATED_WORKFLOW.md\`.

The supervisor uses the canonical \`DatasetRecord\`, intake pipeline, \`persist_pixel_representations\`, run-integrity manifest and \`verify_run\`. It does not download source data or use cloud storage. The operator supplies a stable high-entropy identity key through a local secret manager/environment; the key is never a command-line argument or report field. Run artifacts stay outside the source tree and software repository.

A successful state means that the admitted local intake artifacts were independently verified according to the current software contract. It is not a clinical validation, external DICOM-decoder comparison, privacy certification or institutional authorization.

The command currently ends at local intake and integrity verification. It deliberately does not auto-run ROI/BCQE/NVCE/MLLE/detection or pathology. Model execution must be invoked through the canonical pathway contracts, compatibility gates, immutable experiment bundle, frozen protocol, patient-level split audit, approved reference standard and append-only Experiment Registry. The three Malignancy edges remain blocked by policy.


## 22. Local autonomous research-training and calibration control plane

The supervisor is an outer local control plane around the canonical pathway trainers. It never implements a second DICOM reader or model trainer.

~~~text
LOCAL DATA + ACCEPTED DatasetRecord + protected identity-key environment
                 |
                 v
      EXTERNAL GOVERNANCE PRE-FLIGHT
      rights/license, local authorization,
      privacy/de-identification, label semantics
                 |
        missing/false -> BLOCKED (no pixel audit)
                 |
                 v
      CANONICAL MAMMO-MX SOURCE AUDIT
      full B0-B6 coverage, metadata/acquisition
      hashes, DICOM integrity and HMAC linkage
                 |
                 v
      PATIENT-GROUPED PARTITIONS
      TRAIN | VALIDATION | SEALED TEST
                 |
                 +--> VALIDATION_MODEL_SELECTION_SUBSET
                 |
                 +--> VALIDATION_CALIBRATION_HOLDOUT
                        patient-disjoint from selection
                 |
                 v
      EXISTING BCQECNN D1-D4 TRAINER
      checkpoint/early stopping from selection subset
                 |
                 v
      VALIDATION-ONLY TEMPERATURE SCALING
      calibrator frozen and provenance-bound
                 |
                 v
      SINGLE SEALED-TEST ACCESS
      one final evaluation; no fitting or tuning
                 |
                 v
      LOCAL RUN ARTIFACTS + CAMPAIGN LEDGER
      checkpoint, calibration, metrics, manifests,
      retries, leases/renewals and hash-chained events
                 |
                 v
      RESEARCH CANDIDATE PENDING EXPERIMENT
      REGISTRY VERIFICATION AND INDEPENDENT REVIEW
      clinical deployment remains BLOCKED
~~~

Implementation: src/oncoprecision/training/supervisor.py; calibration: src/oncoprecision/training/calibration.py; density trainer: src/oncoprecision/training/density.py; synthetic cycle: scripts/synthetic_density_cycle.py; CLI: oncoprecision-supervisor; operator procedure: docs/integration/LOCAL_AUTONOMOUS_TRAINING_AND_CALIBRATION.md.

The campaign ledger is not a parallel Experiment Registry. It is a small local scheduler ledger used for task fingerprints, leases, retries and process recovery. Final pathway evidence remains under the canonical Experiment Registry and task-specific signed bundle/result gates.

Calibration is restricted to a patient-disjoint holdout carved from the frozen validation partition. Checkpoint selection and temperature optimization therefore do not use the same validation patients. The sealed test remains unopened until both model and calibrator are frozen. Inadequate calibration support causes an identity transform and a non-promotable result.

Synthetic CI exercises the complete code path using generated DICOMs and a clearly synthetic target. It is software-integration evidence only, not cohort or clinical performance. The current automatically configured profile is Mammo-MX D1-D4; FCM remains exploratory, spatial/segmentation tasks require their own reference contracts, and pathology/malignancy remains blocked.


### E0.56 validation evidence

PR #38 exact head \`1c09b655bfe2b9bdad78a1ae8e38bd9c93dad415\` passed Linux/Python 3.12 (977 passed, 9 skipped), Windows/Python 3.14 (976 passed, 10 skipped), static/security/build/clean-wheel CLI smoke and dependency/traceability checks. CPU smoke run \`51140830978\` passed the detector/U-Net suite (11 tests) and the complete 200-patient / 400-synthetic-DICOM D1-D4 density training, disjoint calibration-holdout, sealed-test receipt, and artifact-integrity workflow. The run is software evidence only and does not validate patients, scanners, clinical performance or the real Mammo-MX cohort.


### Read-only local preflight

\`oncoprecision-supervisor preflight --config <local-config.json>\` validates the local DatasetRecord, external operator attestations, identity-key availability, Mammo-MX metadata/acquisition inventory, full B0-B6 archive hashes/scope and the frozen density-protocol receipt. It never creates the campaign ledger, calls AIME, reads DICOM pixels, creates manifests/splits or starts training. \`PREFLIGHT_PASS\` means only “ready for the canonical AIME source audit”; it is not a training-ready or clinical-ready state. A missing human gate prevents source inventory/archive inspection and returns an explicit blocker report.

## Local first-run implementation increment (2026-12-22)

The local research-training supervisor has a Windows bootstrap and operator runbook for the Mammo-MX D1-D4 reader-density research task. The bootstrap writes configuration and governance templates only to a local workspace outside Git, creates a local HMAC identity key, and points at the existing full-cohort acquisition and training supervisor. It does not bypass DatasetRecord admission, documentary rights/ethics/privacy review, PI protocol freeze, AIME source audit, patient-grouped split validation, task compatibility or adapter-state checks. B0-only acquisition is insufficient for the full-cohort density campaign. Academic and commercial permissions remain independent; clinical deployment and pathology-linked malignancy remain blocked. See `docs/research/LOCAL_FIRST_RUN.md`.


## Dataset-size-independent Mammo-MX source path — status correction (2026-12-22)

The target architecture is remote source references plus per-image ZIP member retrieval into the canonical bounded cache; it is not a full local source mirror. The staged OncoPrecision Lab integration package supplies dataset-contract/compatibility proposals, and PR #29 supplies a stronger cache/artifact lifecycle, but neither alone implements Mammo-MX remote retrieval. PR #29 remains stacked on PR #28 outside `main`; its remote provider targets VinDr, while Mammo-MX currently reads local `source_paths`. The Mammo-MX audit still expects `data_root/dicom`.

A Mammo-MX provider must verify exact Zenodo release metadata and per-file archive identity, probe HTTP byte-range behavior, index ZIP central directories, retrieve only the requested DICOM member, validate member size/CRC and bind a computed SHA-256, then process it under a cache lease. AIME audit and density cohort loading must accept streamed assets rather than require a complete local DICOM tree. See ADR-0042 and `docs/integration/ONCOPRECISION_LAB_STREAMING_RECONCILIATION.md`. Until those handoffs and tests pass, the 74.6 GB no-mirror workflow is not implemented; do not run the full archive acquisition utility for this purpose.


## E0.67 — Direct-main remote Mammo-MX execution and recovery

The remote runtime is being integrated onto `main` through PR #53 without merging old stacked branch history. Its execution graph:

```text
Zenodo metadata + 13 ZIP descriptors
              |
              v
HTTP 206 Range provider + remote member index
              |
              v
HMAC release catalog + resumable source-audit journal
              |
              v
one DICOM member -> bounded leased cache
              |
              v
canonical single-file AIME/DICOM -> QC/scanner evidence
              |
              v
frozen patient split -> TRAIN B0/B1 feature sampler
              |                         |
              v                         v
per-image ExperimentArtifactWriter   TRAIN FCM fit
              |                         |
              +-------------------------+
                                        |
                                        v
                         VALIDATION fixed-centre inference
                                        |
                                        v
                       Experiment Registry result handoff
```

On restart, the existing ExperimentArtifactWriter manifest is the checkpoint boundary. TRAIN features and TRAIN/VALIDATION inference summaries/maps are reused only after exact source, patient, split, run, processor, path, byte-size and SHA-256 checks. The campaign-state sidecar binds the same output directory to the full release/audit/catalog/protocol/split/config/code/Registry context. A mismatch or damaged artifact is a hard failure, never an instruction to discard evidence or silently re-download.

Canonical owners remain singular: DatasetRecord/governance, AIME intake, BoundedAssetCache, BCQE numerical primitives, ExperimentArtifactWriter and Experiment Registry. TEST AssetRefs/member locators are removed from downstream processing; only aggregate TEST counts remain. B0/B1 are exploratory intensity/composition partitions and do not assign tissue labels.

PR #53 is an integration candidate, not a merged or real-data-validated release. Exact-head CI, wheel smoke, operator-side live Range probes, real DICOM acquisition and an authorized protocol-frozen pilot remain separate acceptance gates. The FCM protocol remains DRAFT and malignancy remains blocked.


## 23. Autonomous Research & Training Operating System (ARTOS)

ARTOS is the portable execution layer over the existing research control plane. It does not add a second Dataset Registry, AIME reader, task/adapter catalogue, Experiment Registry or model registry.

~~~text
DATASET / ANNOTATION / PROTOCOL EVENT (already admitted and versioned)
                         |
                         v
          CANONICAL COMPATIBILITY + ADAPTER REGISTRY
                         |
                         v
             READ-ONLY RESEARCH PREFLIGHT
      rights / DUA / ethics / privacy / identity /
      source integrity / patient grouping / reference standard
                         |
             missing gate -> BLOCKED
                         |
                         v
               IMMUTABLE CAMPAIGN FINGERPRINT
                         |
                         v
               LOCAL CONTROL PLANE
      supervisor + SQLite lease ledger + heartbeat
      retry policy + event hash chain + idempotency
                         |
                         v
                 FINITE WORKER JOB
        +----------------+-----------------+
        |                |                 |
        v                v                 v
   Windows CPU/CUDA   Lightning T4 (credit-gated)  Modal (grant-gated)  Institutional
   /Linux CPU/CUDA    (bounded session)  worker (optional)
        |                |                 |
        +----------------+-----------------+
                         |
                         v
           FULL-STATE CHECKPOINT / RESUME
      model + optimizer + scheduler + epoch +
      RNG + sampler + early stop + identity digests
                         |
                         v
              STAGED RESULT PACKAGE
      immutable config / provenance / metrics /
      checkpoint hashes / task status / non-claims
                         |
                         v
              HASH + IDENTITY VERIFICATION
                         |
                         v
           CANONICAL EXPERIMENT REGISTRY
         idempotent result record / review state
                         |
                         v
       EVENT-DRIVEN NEW CAMPAIGN OR NO-OP
      new source/annotation/protocol version or
      pre-registered replication / justified retry
~~~

The local coordinator is the only writer to its SQLite campaign ledger and canonical Experiment Registry. A cloud worker receives a bounded, read-only job package and returns a result package; it does not receive permission to mutate governance, approve protocols or write the canonical registry directly. Do not merge SQLite snapshots by file replacement.

Compute selection is `auto|cpu|cuda`; actual device availability, memory, software runtime, commit/tree and run duration are recorded. The finite worker is scheduled repeatedly by the local Task Scheduler or a hosted notebook scheduler. A free GPU is opportunistic capacity, not an availability guarantee or an always-on server.

Preemption recovery requires full-state, identity-bound checkpoints. The best-validation inference artifact remains distinct from the latest resume checkpoint. Dataset/split/protocol/code/config drift invalidates restore and creates a new campaign. TEST is a separate, sealed, single-use evaluation event; continuous training never retrains or tunes against TEST.

### Task pathways and compute policy

| Pathway | First execution target | Compute | Hard readiness boundary |
|---|---|---|---|
| Dataset admission / AIME / source audit | existing canonical ingestion | CPU + network | documentary rights/authorization/privacy, identity and source hashes |
| BCQE B0/B1 composition | remote Mammo-MX bounded Range adapter | CPU initially; GPU optional | frozen FCM protocol, accepted DatasetRecord, complete audit/split; fit/inference crash-resume remains open |
| Reader-density D1-D4 | existing BCQECNN trainer | CUDA preferred; CPU fallback | real cohort, verified patient grouping, reader-label semantics, provider-backed source loader and institutional approval |
| NVCE | existing deterministic feature adapter | CPU | remote one-image AIME-to-feature handoff, patient-grouped nested validation and repeat-acquisition evidence |
| MLLE | existing deterministic 2D measurement adapter | CPU | reader-reviewed contours/boxes and independently supported geometry for physical units |
| ROI anatomy / supervised tissue masks | existing U-Net trainer | CUDA preferred; CPU possible | dual-reader adjudicated masks, explicit class definitions and patient-level split |
| Full-field detection | existing Faster R-CNN baseline | CUDA preferred; CPU possible for small tasks | patient crosswalk, adjudicated boxes, negative semantics, frozen annotation protocol |
| Lesion segmentation | existing U-Net trainer | CUDA preferred; CPU possible | patient-linked adjudicated lesion contours; boxes cannot substitute for contours |
| Malignancy/pathology | BLOCKED | not schedulable | image-lesion-patient-specimen-pathology linkage and approvals |
| Physics / DQE | separate physical assurance pathway | CPU analysis + physical acquisition equipment | traceable phantom/dosimetry/geometry evidence and qualified physicist review |

### Continuous-operation policy
The optional Kaggle worker uses a 15-minute campaign lease, 30-second supervisor poll and 20-minute recovery grace before another attempt can claim the same campaign. The first no-cash hosted GPU bridge is Lightning AI Jobs: one interruptible T4 smoke with a manually verified promotional credit balance, no payment method, one provider attempt and no recurring scheduler. Its first workload is synthetic-only. The Modal adapter is the recurring-work target after a Modal for Builders grant and enforceable no-overage controls; it is disabled by default and rejects PHI and AIME/remote BCQE. Cloud provider credentials, billing status and grant balances are not programmatically verified by CI.


“Continuous training” means a continuously available **scheduler**, not endless epochs or repeated fitting of an unchanged cohort. The local coordinator tracks the admitted governance-dataset `current_version_number` and hashes the worker's `kernel-metadata.json` plus the configured code file. It starts another finite campaign only when an approved dataset/annotation/protocol version, worker-code fingerprint, preregistered analysis plan, authorized replication or reviewed retry changes. A completed campaign with an unchanged fingerprint returns `NO_WORK`; the orchestrator then becomes a no-op and consumes no further GPU sessions. A governance `BLOCKED` state cannot be bypassed by an old checkpoint. `--force-new-cycle` is a manual reviewed override and is never used by the recurring task.

Lightning is the initial account-level GPU smoke route: the submitter requests a T4 through a finite Job, writes outputs to the Teamspace Drive, downloads them, and verifies the run report and hashes. Its free CPU Studio is available without a card; GPU execution requires promotional credits visible in the account and must not fall through to pay-as-you-go. Colab Free remains an interactive manual fallback only. Kaggle is optional and not the commercial default. GitHub Actions remains synthetic-only software assurance, never a real patient-data training service.

Implementation increment: `feat/autonomous-training-runtime-20270101` / PR #54 stacked on PR #53. The worker CLI, full-state checkpoint contract, Kaggle event orchestrator, local result importer and Windows scheduling are code-bearing but remain subject to exact-head CI, operator setup and real-environment smoke tests. The importer uses the canonical local Experiment Registry transaction; it never replaces local SQLite with a worker snapshot. Remote BCQE global FCM fitting is deterministically recomputed from restored per-image features rather than resumed from an optimizer checkpoint; NVCE cohort-wide remote loading remains open. No model, dataset, governance or clinical-readiness claim is upgraded by this architecture section.
