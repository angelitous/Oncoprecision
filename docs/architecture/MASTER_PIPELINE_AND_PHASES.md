# OncoPrecision — Master Pipeline & Phase Map

**Canonical target architecture | v1.0 | 15 December 2026**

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

**E0.31 — Registry-backed cohort pathway:** the existing Mammo-MX `run_bcqe_fcm` now accepts the exact patient-level split manifest, audit and frozen protocol snapshot from an active Experiment Bundle. It maps SHA-256 patient-group keys to AIME's internal pseudonyms, checks exact patient coverage and uses that frozen TRAIN/VALIDATION/TEST assignment without randomizing again. Only TRAIN pixels are fitted and VALIDATION uses fixed-center inference; this runner never opens TEST DICOM pixels. The local `training_orchestrator.py` verifies the active `BUNDLE_VERIFIED` receipt, split/audit/data/protocol hashes, frozen `bcqe_fcm` configuration, seeds, runtime and clean Git commit/tree before running. Outputs live in a task subdirectory under the verified Registry run root and are registered by the existing `TrainingResultAdapter`; only the existing Registry result-verification lifecycle can complete the run. The cohort's `MammoMXCohortFeatureDataLoader` now yields patient-balanced image mini-batches; each source DICOM is copied into the shared SHA-256 bounded cache under a lease, transformed by AIME, sampled into B0/B1 feature arrays and evicted from the temporary cache after use. TRAIN feature sampling and VALIDATION fixed-center inference use this same cache/lease path. The disk-budget guard may additionally evict only eligible unleased cache objects before/after a registered cohort run.

This is still an unsupervised exploratory B0/B1 FCM analysis, not supervised tissue segmentation, a density CNN or clinical validation. The bundle must already declare endpoint IDs/statements, reference standard and metric/sample-size bindings; the orchestrator will reject missing or altered bindings instead of inventing post-hoc endpoints. Real data use still requires the existing AIME/source/rights/privacy approvals and a real authorized local run. See `docs/research/EXPERIMENT_TRAINING_RESULT_ADAPTER.md` and `docs/STATE.md`.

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


## E0.39 — Dataset-size-independent storage, cache reuse and checkpoint archive (2026-12-15)

**Decision:** ADR-0039 and `docs/research/STREAMING_STORAGE_POLICY.md`. This increment continues PR #28 on a separate storage-focused PR #29; it does not alter the 33 dataflow edges or Malignancy policy.

The platform keeps source dataset references, release identity, allowed locators, hashes, non-identifying metadata and provenance instead of mirroring every original DICOM locally. Exact source images are retrieved only when an authorized task requests them. The raw-image cache remains content-addressed and hard-capped, with LRU eviction and active leases. The worker now supports `RETAIN_UNTIL_PRESSURE` (default) for reuse across passes and `EVICT_AFTER_USE` as an explicit low-retention mode. Persistent counters report cache hits/misses, provider bytes downloaded, evicted bytes and eviction count.

A local content-addressed artifact archive separates durable artefacts from the raw-image cache. It stores reusable features, durable artifacts and selected checkpoints with immutable SHA-256 IDs, metadata allowlisting, experiment/run binding and verified restore. A selected checkpoint must carry a model version, role, epoch, selection metric/direction and selection reason. The caller explicitly archives the checkpoint selected by validation; the archive does not choose a model or certify scientific validity. The existing Experiment Registry remains the experiment lifecycle authority.

The `storage-report` CLI measures configured catalog, governance, optional local source-original, cache-index/raw-cache, queue, Experiment Registry, run-artifact, feature-cache, software/log, backup and archive paths separately. It is explicitly a configured-path report, not a complete census of system disk usage. The example 50.7 GB full raw mirror versus 2 GB raw cache yields approximately 96.1% less local raw-image storage in that hypothetical scenario. It is not measured OncoPrecision consumption and excludes all non-image artifacts.

**Scientific and operational limits:** the implementation remains local-only; no S3/R2, PACS/DICOMweb or remote artifact store is connected. Cache-reuse tests are synthetic and establish only a repeated cache hit, not epoch-throughput or real-dataset storage savings. Cross-pathway feature-cache versioning/quotas, automatic checkpoint registration in every trainer, intermediate-artifact pruning, remote backup/WORM and real authorized pilot measurements remain open. No real VinDr retrieval is claimed, and VinDr patient-level training remains blocked pending verified longitudinal patient grouping.


### Mammo-MX cohort cache reuse

The patient-balanced Mammo-MX cohort feature loader now shares the retention policy with the streaming worker. The default RETAIN_UNTIL_PRESSURE preserves verified inputs in the bounded cache between training-feature extraction and subsequent train/validation image-summary reads. EVICT_AFTER_USE remains explicit. The cohort run manifest freezes this policy and the synthetic integration test checks cache hits, misses and evictions. This pathway uses Mammo-MX files already in its governed local source volume; it does not prove remote full-cohort streaming or reduce that source volume's size.


## 21. Integration synchronization and evidence boundary — 2026-12-16

The active storage branch PR #29 is being synchronized on the current PR #28 head. PR #27's current head is `4f761f7dac52b3de8c1417dfb8459adc3874ec22`; its exact commit assurance and CPU synthetic smoke passed. PR #28's current head is `62c0d54317a1d93baddfa29230952bfcc192de2b`; CPU smoke passed while current-head assurance remained in progress at the latest poll. PR #29's prior head passed CI, but its synchronized head requires new exact-head checks.

The 33-edge graph remains unchanged: 30 non-malignancy edges are runtime-conformance verified with producer and consumer adapters, and three Malignancy edges remain BLOCKED_BY_POLICY. The research-space infrastructure component remains SPECIFIED_ONLY.

The AIME contract-bridge mismatch regression test constructs a divergent persisted record with `dataclasses.replace`; it does not mutate `DatasetRecord.version`, because DatasetRecord is intentionally frozen. This preserves the negative `DATASET_RECORD_PATH_MISMATCH` test without weakening the admission or contract checks. This is test-fixture-only, not a change in dataset rights, cohort eligibility, or clinical status.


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

## E0.40 — Mammo-MX remote ZIP-member Range transport (2026-12-22)

**Implementation proposal in review:** PR #44, based on PR #29's bounded-storage branch. This section records a first transport implementation, not an activated Mammo-MX streaming workflow.

### Data-plane target

`Zenodo release record → small metadata validation → archive/member reference index → HTTP Range reader → one ZIP member → existing BoundedAssetCache lease → existing AIME/DICOM/QC → durable Experiment Registry evidence → release lease`.

The new `MammoMXRemoteZipProvider` is source-specific and deliberately sits behind the current OncoPrecision owners. It does not replace AIME, DatasetRecord/governance, DataCatalog, the PR #29 cache, IntegrationRuntime or Experiment Registry. The provider validates the pinned Zenodo v1.0.0 record metadata, reads central-directory metadata through a bounded seekable HTTP Range file, and retrieves one selected member only. ZIP member size, CRC-32 and extracted DICOM SHA-256 are verified before the member enters the bounded cache under an active lease.

### Fail-closed transport policy

- Require a real one-byte HTTP 206 probe; `Accept-Ranges` alone is not considered proof.
- Require exact Content-Range byte interval and object total length, matching Content-Length, identity Content-Encoding and a strong ETag.
- Pin member-index entries to the observed archive size and ETag; revalidate with If-Range when retrieving a member.
- Reject ignored Range/HTTP 200 full-body responses, malformed/unsatisfied ranges, missing/weak/changed validators, unapproved hosts/redirects, size drift and ZIP/CRC/hash errors.
- Never fall back to full archive download.
- The published archive MD5 is release metadata only. Selective member reads do not verify the whole-archive MD5; each extracted DICOM receives an independent SHA-256.

### Current implementation boundary

Implemented on the PR #44 branch:
- InvenioRDM record metadata parser for `files.entries` and list-shaped file entries;
- thirteen pinned Mammo-MX archive descriptors and a non-destructive one-byte-per-archive probe script;
- bounded-memory range reader and ZIP/ZIP64 central-directory member index;
- selected-member decompression with size/ratio/CRC-32/SHA-256 gates;
- cache integration through PR #29's existing `BoundedAssetCache` and active lease;
- synthetic HTTP/ZIP/cache tests.

Not yet implemented:
- persistent protected canonical AssetRef/member index in DataCatalog;
- metadata CSV adapter to patient/study/image HMAC references and source-release manifest;
- streamed single-image AIME audit replacing the local-directory inventory;
- provider-backed Mammo-MX BCQE cohort loader replacing local `source_paths`;
- end-to-end synthetic remote member → AIME → durable feature/result → lease release → eviction/re-fetch test;
- live Range probes on the operator's network, real ZIP central-directory inspection, real data retrieval or training.

The initial PR #44 CI attempt found one unused import and missing same-PR traceability document updates; the import was removed and those documents are being updated. Exact-head CI must be rerun before this increment can be considered software-validated.

### Operator boundary

Do not use `scripts/acquire_mammo_mx.py --all-cohorts` or the local-mirror workflow for the 74.6 GB no-mirror objective. PR #44 stays Draft until exact-head CI, actual endpoint Range capability, canonical catalog mapping, the AIME/DataLoader vertical slice and bounded-cache recovery tests pass. Malignancy remains BLOCKED.

## E0.41 — Protected remote metadata and member catalog (2026-12-22)

**Implementation branch:** \`feat/mammo-mx-remote-catalog-20261222\`, stacked on PR #44. This increment is separate from the provider branch and is not merged.

### Remote metadata ingestion

The release bootstrap now has a defined small-metadata flow:

\`Zenodo record JSON → pinned Metadata.csv file descriptor → bounded Metadata.csv download → Content-Length + publisher MD5 + SHA-256 → canonical in-memory CSV parser → governance-gated remote asset catalog\`.

The Metadata.csv parser is shared with the existing local Mammo-MX adapter; remote and local acquisition do not fork the source schema validation rules. Raw source identifiers remain in process memory only.

### Protected remote asset catalog

The new \`MammoMXRemoteCatalog\` is a dataset-specific locator index, not a replacement for \`DataCatalog\` or \`DatasetRecord\`. It stores:
- HMAC image asset IDs and the HMAC patient identifier produced by the exact AIME source-override derivation;
- HMAC of the ZIP member path, not the original member path;
- archive name, archive ETag/size, ZIP header offset, compressed/uncompressed sizes, CRC-32 and compression method;
- source laterality/view/BI-RADS/density fields and source dimensions;
- exact release, Metadata.csv SHA-256, key version, immutable catalog SHA-256 and explicit unresolved linkage/label-scope states.

It does not store ImageID, source patient token or the ZIP member path. The catalog only builds when the exact Mammo-MX DatasetRecord is ACCEPTED and its academic research gate returns PASS. The SQLite file must live outside the repository, without symlink paths; it uses WAL/FULL synchronous writes and POSIX mode 0600.

### Evidence and limits 
### CI-driven contract corrections

The first PR #45 synthetic runs exposed two implementation gaps: the catalog query did not select the stored member-name HMAC needed for the round-trip index check, and patient pseudonym generation duplicated AIME's internal algorithm. The catalog projection now includes the HMAC field, and AIME exposes `patient_internal_id_from_source_override()` which is shared by its intake path and the remote catalog. The tests exercise multiple images belonging to one patient and verify identity-key rotation is rejected. These fixes are present on the latest PR #45 branch head; exact-head CI is still pending.


The new tests cover metadata parsing/download, governance gate, AIME HMAC compatibility, raw identifier absence in SQLite, idempotent catalog creation and ZIP member index drift. They are synthetic and await exact-head CI.

The catalog does **not** prove longitudinal patient identity: its HMAC matches source grouping as AIME does, while \`patient_linkage_status\` remains \`SOURCE_FILENAME_GROUPING_PENDING_DICOM_AIME_CROSSCHECK\`. Similarly, \`label_scope_status\` remains \`IMAGE_ROW_ASSOCIATION_SCOPE_UNRESOLVED\`.

Not yet implemented: live Zenodo metadata/Range retrieval, actual 13-archive indexing, persistent DataCatalog adapter, streamed single-image AIME audit, provider-backed BCQE DataLoader and end-to-end remote member → AIME → durable output → lease-release/re-fetch. PR #44's exact head \`ddd8210\` passed full Linux/Windows CI, traceability and dependency audit; PR #45 still needs its own exact-head verification. Malignancy remains blocked.

## E0.42 — Single remote Mammo-MX image through AIME under cache lease (2026-12-22)

**Implementation PR:** #46 Draft, stacked on PR #45 and PR #44. Not merged.

### Execution sequence

`HMAC asset ID + current Metadata.csv + fresh ZIP member locator`
→ validate frozen remote catalog and source release
→ transiently resolve source patient token in memory
→ fetch exactly one ZIP member with HTTP Range
→ add verified member to the PR #29 bounded content-addressed cache and pin it with a lease
→ `ingest_single_file()` (canonical AIME `_inspect_one()` path)
→ verify source PatientID against Metadata.csv and HMAC patient ID against catalog
→ canonical `read_dicom()` decode
→ caller performs downstream work and durable persistence inside the lease context
→ release lease / permit later eviction.

### Implementation boundary

`acquire_remote_mammo_mx_image()` yields a read-only `DicomImage` pixel matrix and sanitized per-image metadata only while the cache lease is held. Source path, raw PatientID, raw ImageID and raw ZIP member path are not included in the returned session. If metadata hash, HMAC, ZIP locator, ETag, file SHA, source PatientID, SOP/codec, dimensions, laterality/view or burned-in annotation checks fail, the operation aborts before exposing an image session.

The source token is resolved in process memory for only the selected asset; it is passed to canonical AIME single-file intake and immediately transformed into the same pseudonym by the shared `patient_internal_id_from_source_override()` helper. This verifies source-key consistency, not longitudinal identity. The catalog's linkage and label-scope statuses remain pending/unresolved.

### Synthetic evidence and remaining work

A local HTTP 206 test server serves a synthetic ZIP containing a valid Part 10 mammography DICOM. The vertical-slice tests assert successful AIME/DICOM decode, immutable pixels, active-lease eviction prevention, lease release, and fail-closed source-ID and member-index mismatch cases. Separate tests cover single-file intake and symlink rejection.

Not yet included: batch scheduling, prefetch policy, patient-balanced streamed DataLoader, BCQE/FCM batch execution, durable experiment/artifact write while the lease is active, cache recovery/eviction/re-fetch round trip at the full pipeline boundary, real Zenodo endpoint behavior, actual Mammo-MX images, or real-data model training. PR #46 stays Draft until exact-head Linux/Windows CI passes. No clinical or malignancy capability is enabled.

## E0.43 — Resumable remote cohort audit with lease-scoped durable receipts (2026-12-22)

**Implementation branch:** `feat/mammo-mx-streamed-release-audit-20261222`, stacked on PR #46. Not merged; exact-head CI pending.

### Release-level preflight

`13 pinned archive descriptors + complete Metadata.csv + fresh ZIP64 central-directory member index`
→ require the exact 13 archive set and one stable size/strong ETag per archive
→ build one HMAC-keyed, hash-pinned Metadata.csv lookup in memory
→ bind every runtime ZIP locator to the frozen catalog
→ reject extra ZIP DICOM members, missing metadata rows, changed offsets/CRCs/ETags or incomplete archive coverage
→ write a remote acquisition manifest with published MD5 metadata and actual 206-based Range capability evidence.

### One-member audit loop

For each HMAC asset ID, in deterministic order:

1. Acquire one member via PR #44 HTTP Range provider.
2. Enter PR #46 AIME/DICOM session and keep the PR #29 cache lease active.
3. Compute source DICOM SHA-256 and decoded pixel-array SHA-256; collect AIME pseudonyms, source label assertions, dimensions, DICOM technical metadata and burned-in annotation state.
4. Commit one sanitized audit receipt to the external SQLite journal **before** leaving the lease context.
5. Release the lease and advance to the next asset.

A restart uses the same deterministic run binding (catalog SHA, metadata SHA, acquisition-manifest SHA, governance-record SHA and identity-key version), skips previously committed asset receipts, and reacquires only incomplete assets. A changed run binding cannot silently reuse a prior journal.

### Durable outputs and limits

### Code and configuration provenance

Each audit run now produces a code manifest hashing the source modules that govern remote transport, member catalog, cache, AIME and DICOM, alongside package/runtime versions. It also emits the exact execution policy: Range block/cache limits, central-directory and member limits, allowed hosts, cache byte ceiling and lease duration. Both hashes enter the acquisition manifest and SQLite run identity. Changing code or configuration therefore yields a different run identity; an old journal cannot silently resume with a different execution path. Journal schema v2 migrates prior v1 receipts without deleting entries and recreates the immutable identity trigger to cover the added fields.

After complete coverage, the audit emits the existing acquisition-manifest, BCQE source-manifest and audit-report schemas; per-image entries contain only hashes, HMAC pseudonyms, source assertion fields and technical metadata. The SQLite journal and JSON outputs are external to the repository. Neither the journal nor final manifest stores raw ImageID, source patient token, ZIP member path, or source DICOM path.

The audit explicitly distinguishes published whole-archive MD5 metadata from actual verification: it retrieves selected members and verifies member size/CRC-32/source SHA-256, but does **not** claim to verify a whole ZIP MD5. No full ZIP mirror is created.

PR #47 tests the orchestration, 13-archive catalog coverage, interrupted-run resume and privacy properties with synthetic catalog/member records and a mocked AIME session. PR #46 separately tests the local HTTP Range → actual synthetic DICOM → AIME → cache lease path. PR #47 exact-head CI is pending.

Not yet integrated: provider-backed patient-balanced DataLoader, frozen patient splits over the remote manifest, BCQE B0/B1 feature extraction, Experiment Registry result persistence/receipts and remote campaign orchestration. Existing BCQE still expects local DICOM paths and Metadata.csv; the next gate is a remote AssetRef-based source resolver that can read only the frozen TRAIN/VALIDATION assets one lease at a time. The sealed test must remain untouched before its preregistered evaluation step.

Patient grouping and label scope stay unresolved as separately recorded. The source BI-RADS/density fields do not become pathology targets. Malignancy remains blocked.

## E0.45 — Remote Mammo-MX patient-split BCQE feature input (2026-12-22)

**Implementation branch:** `feat/mammo-mx-remote-bcqe-asset-loader-20261222`, stacked on PR #47. Not merged; exact-head CI pending.

### Reproducible source-to-split binding

`completed remote audit + canonical BCQE manifest + external audit journal + frozen Experiment Bundle split`
→ verify manifest SHA and all journal receipts
→ join manifest/journal by source SHA-256 and decoded pixel SHA-256
→ HMAC patient references must match across receipt and manifest
→ hash each patient pseudonym and require exact membership in the frozen TRAIN/VALIDATION/TEST groups
→ expose TRAIN or VALIDATION AssetRefs only through partition-specific APIs.

### Shared processing path

`TRAIN HMAC AssetRef`
→ bind runtime ZIP locator to catalog
→ acquire one DICOM through Range + bounded cache lease
→ canonical AIME single-file intake + DICOM decode
→ validate source SHA-256, pixel SHA-256 and patient pseudonym
→ call the same `_normalise_dicom_image_features()` used by the local BCQE runner
→ sample B0 intensity and B1 intensity/local-mean/local-standard-deviation features patient-balanced
→ write feature arrays and sanitized result receipt through ExperimentArtifactWriter while lease remains active
→ release lease and advance to next image.

VALIDATION uses `open_remote_mammo_mx_validation_image()` and the same normalizer under lease; caller fixed-center inference and durable persistence must happen inside the context. TEST is not exposed by the training loader; any TEST session request is rejected before network access.

### Boundary and next integration

The new adapter does not create a second feature algorithm, DataCatalog or experiment registry. It consumes HMAC references from the audit journal and the exact frozen patient-only split. BI-RADS and breast-density source assertions are excluded from all feature sampling and FCM targets. Label scope remains unresolved and patient grouping remains subject to the stated DICOM/AIME linkage limitation.

Not yet included: complete `run_bcqe_fcm_remote()` orchestration, TRAIN B0/B1 FCM model fitting from durable feature batches, fixed-center VALIDATION inference, per-image validation summaries, model/evaluation/run manifests and final verified Experiment Registry result receipt. No TEST bytes are accessed. No live Zenodo, real DICOM or cohort-scale training has run.

## E0.46 — Remote BCQE FCM TRAIN/VALIDATION runner with verified Registry completion (2026-12-22)

**Implementation branch:** `feat/mammo-mx-remote-bcqe-asset-loader-20261222`, PR #49 Draft; stacked on PR #47. Exact-head CI pending; not merged.

### Runner sequence

`completed remote audit + journal + frozen patient split + active preregistered Experiment Registry run`
→ verify DatasetRecord/rights gate, exact HMAC AssetRef set, remote catalog/Metadata.csv/acquisition-manifest hashes and key version
→ verify ExperimentManifest, bundle and configuration SHA, frozen protocol snapshot, split audit, code/tree, environment, seeds and BCQE parameter bindings
→ require complete preregistered Training Result Adapter and supported endpoint metric/sample-size paths
→ patient-balanced TRAIN remote feature batches under per-image AIME/cache lease
→ fit B0 and B1 with the same `_fit_variant()` FCM implementation as local runner
→ one-image-at-a-time TRAIN/VALIDATION AIME and shared BCQE feature-map normalization
→ fixed-center `_infer_image()` outputs and per-image durable result receipts while the lease remains active
→ aggregate TRAIN/VALIDATION metrics, write models/evaluation/split/image summaries/membership previews
→ construct a run manifest from exact preregistered bindings and verified artifact hashes
→ `ExperimentArtifactWriter.record_completed_run()` finalizes streamed artifacts and records the verified Training Result receipt.

### Fail-closed contract

The runner blocks before remote source I/O when the protocol is not FROZEN/PREREGISTERED, DatasetRecord is not ACCEPTED, bundle/config or source/split/code bindings drift, runtime AssetRef set differs from the audit index, identity key/Metadata.csv/catalog release differs, the frozen split is incomplete, required configuration/endpoint binding is absent, or the requested metric/uncertainty/sample-size contract cannot be computed by this FCM method. No endpoint or confidence interval is invented.

Only TRAIN fitting and VALIDATION fixed-center inference are run. TEST patient counts can appear in the split/evaluation receipt, but no TEST image bytes are requested or opened. The image-level feature and inference writer persists artifacts before each lease exits; the final verified Registry receipt is created only after all run artifacts pass the preregistered adapter.

### Evidence boundary

PR #49 includes synthetic tests for asset/journal/split binding, TRAIN feature persistence while leased, split rejection and DRAFT protocol/source-release mismatch preflight. Exact-head CI is pending. No live release, real DICOM, live Range availability, cohort-scale runtime benchmark or scientific result is claimed. Patient linkage and annotation scope remain unresolved. FCM clusters remain exploratory intensity partitions, not tissue or pathology labels.

## E0.47 — Byte-exact split and upstream audit provenance at remote BCQE preflight (2026-12-22)

Before mapping any remote AssetRef to a patient partition, the remote BCQE index must receive the frozen split file bytes, verify `sha256(bytes) == ExperimentManifest.split_manifest_sha256`, parse those bytes and confirm the parsed mapping equals the supplied object. A mapping cannot be paired with an unrelated but well-formed SHA string.

Before requesting source images, the remote runner verifies the active `BUNDLE_VERIFIED` and `RUN_STARTED` receipts, the same immutable ExperimentManifest hash and run ID, and the physical SHA-256 of the bundle descriptor file against the Registry receipt. The source audit journal's own implementation manifest and execution configuration SHA-256 values are preserved in the BCQE AssetIndex and final run manifest, separate from the BCQE campaign's own code/config hashes.

This is a software provenance guarantee only. It does not authenticate external source rights, patient linkage, label scope, scientific validity or institutional authorization; those existing gates remain independent.

## E0.48 — Offset-directed ZIP member reads and executed-code attestation in remote BCQE (2026-12-22)

PR #49 now carries the direct-extraction optimization that was proposed in the separately closed PR #48. The provider builds the full central-directory map once per archive, pins entries to archive size and strong ETag, and later retrieves each DICOM using its indexed local-header offset plus only that member's compressed byte range. Each local header is checked against the HMAC-bound catalog locator; decompression is bounded and the extracted object must pass exact uncompressed size, ZIP CRC-32 and SHA-256 before entering the existing content-addressed cache under lease. No per-image central-directory re-read or full-ZIP fallback is used.

Remote BCQE preflight also verifies that the current clean Git checkout commit and tree exactly equal the frozen ExperimentManifest code commit/tree. A dirty checkout or code drift fails before remote source I/O, independently of the audit's source-characterization code/config provenance hashes.

Tests cover byte-range locality relative to a synthetic ZIP central directory, local-header filename tampering, ZIP64 local size sentinels, and matching/mismatching/dirty Git code provenance. Exact-head PR #49 Linux/Windows CI is pending. This does not establish real Zenodo behavior, throughput, clinical validity or model performance.

## E0.49 — Operator-facing remote Mammo-MX preflight and resumable audit command (2026-12-22)

**Command:** `oncoprecision-mammo-mx-audit` (also `python scripts/research/run_mammo_mx_remote_audit.py`).

### Default / preflight mode

`Zenodo record metadata`
→ pin the Metadata.csv file descriptor
→ download only Metadata.csv and verify exact size, publisher MD5 and SHA-256
→ for each of the thirteen pinned ZIPs, issue one byte-range request and require HTTP 206, exact Content-Range and strong ETag
→ emit sanitized host/ETag fingerprints, metadata SHA and pass/block status.

No central-directory indexing, member catalog construction, DICOM member download, AIME pixel decode, cache creation or training happens in default mode.

### Explicit bounded audit mode

`--execute-audit` is required to continue. The command reuses the already-probed descriptors and Metadata.csv bytes, checks the ACCEPTED DatasetRecord and PASS academic gate, loads a protected external identity key, constructs the frozen HMAC remote catalog, then invokes the resumable audit for at most `--max-images-per-invocation` new members (default 100). Catalog, cache, SQLite journal and report roots are external to Git; the audit journal is the restart checkpoint. Re-running with the same release/key/config resumes prior durable receipts; changed release/catalog/key binding blocks.

### Fail-closed boundaries

Any failed 206/ETag probe blocks before ZIP indexing. Full ZIP fallback is not supported. Protected roots reject symlink ancestry and must live outside the repository. POSIX key-file mode is checked; the command does not currently inspect Windows DACLs. Reports are sanitized and do not contain raw ImageID, PatientID, member path or key bytes.

CI uses synthetic HTTP and catalog fixtures; operator-network Range capability, live metadata/member retrieval and real AIME audit remain unverified. The command does not open TEST or train any model.

**Decision record:** ADR-0041, `docs/decisions/ADR-0041-remote-mammo-mx-audit-operator-cli.md`, governs the installed command. The no-flag default is strictly non-destructive preflight; bounded image auditing requires explicit `--execute-audit`, validated governance, external protected roots and a bounded per-run member cap.

The command also validates all execution-only parameters and positive resource limits before provider construction. An incomplete `--execute-audit` invocation exits with an argument error before any HTTP request; this prevents malformed commands from triggering remote preflight work.

The packaged command resolves the actual source checkout root using the module location or working-directory ancestry. It fails closed for catalog/cache/journal/output/key path operations when the checkout root cannot be discovered, preventing wheel or editable-install layout from silently changing the repository-exclusion check.

**Partial-failure accounting:** when explicit image processing may have started, a blocked command report states that durable journal progress may exist and that the same catalog/journal must be reused to resume. It deliberately does not claim zero members processed from an exception path.

**Sealed TEST boundary:** the remote split index verifies all three partitions but materializes HMAC AssetRefs only for TRAIN and VALIDATION. TEST contributes only patient/image counts to the split-coverage report; its asset IDs, source hashes and patient-level references are discarded before the index is returned. TEST data cannot be iterated from `RemoteMammoMXAssetIndex.assets`.

The sealed TEST boundary is applied before returning the execution context: TEST member locators and TEST raw patient tokens are removed from the runtime `RemoteMammoMXMetadataLookup`, and TEST HMAC AssetRefs are not present in `RemoteMammoMXAssetIndex.assets`. Only aggregate TEST patient/image counts survive to prove split coverage. Exact-head synthetic CI is pending.

## E0.50 — Remote BCQE runtime context is restricted to TRAIN/VALIDATION only (2026-12-22)

The upstream remote audit intentionally indexes the complete cohort (including TEST) so source/member coverage can be reconciled. The downstream BCQE AssetIndex intentionally retains only TRAIN and VALIDATION AssetRefs; TEST is reduced to aggregate split counts. A runner handoff must therefore not require the full source-audit maps to have the same cardinality as the downstream AssetIndex.

Before creating the feature loader, run_remote_bcqe_fcm() now verifies that every TRAIN/VALIDATION AssetRef has a runtime member, replaces the member map with exactly that AssetRef set, and uses MammoMXRemoteMetadataLookup.restricted_to() to drop all other in-memory metadata/patient-token entries. The release hashes, archive inventory, acquisition manifest binding and exact restricted lookup cardinality remain required. Missing mappings or restriction failures still abstain. No TEST member locator or raw patient-token entry is passed into the downstream loader context.

The synthetic runner test models an audit context with TRAIN, VALIDATION and TEST while its frozen BCQE AssetIndex contains only TRAIN/VALIDATION. It asserts the downstream loader receives only the two eligible member references and the two-entry restricted metadata lookup. This closes the previously failing REMOTE_BCQE_REMOTE_RELEASE_BINDING_MISMATCH at the source-context boundary without weakening the sealed-TEST invariant.

**Validation status:** corrected exact-head PR run 51189404417 passed: Linux 1024 passed/9 skipped and Windows 1022 passed/11 skipped. Ruff, mypy, Bandit, compilation, package/CLI smoke, traceability and production dependency audit passed. Skips are optional PyTorch-dependent suites and platform-specific permission checks. No live Zenodo Range, real Mammo-MX DICOM, real FCM training or clinical validation is claimed.


## E0.51 — Safe two-mode remote BCQE operator module

The implementation module oncoprecision.training.remote_bcqe_cli separates a non-destructive preflight from a governed cohort run:

- **Default mode:** validate the pinned record, fetch only the small Metadata.csv and perform one-byte HTTP 206 Range probes for the thirteen ZIP archive endpoints. It does not index central directories, request a DICOM member, create the cache, run AIME or start training.
- **Execution mode:** requires the explicit --execute-bcqe flag and a previously completed remote AIME audit, accepted DatasetRecord, protected identity-key file/version, existing HMAC catalog, bounded cache, audit journal/output, frozen patient split, verified Experiment Bundle, frozen protocol and already active Experiment Registry run. Incomplete arguments block before image requests.
- The command reuses the existing run_remote_bcqe_fcm_from_audit implementation and ExperimentArtifactWriter. Metadata.csv is staged only in a short-lived protected directory; raw identifiers are not placed in reports or durable experiment artifacts.
- The existing runner owns the one result-completion transition. Failed execution reports that durable journal progress may exist and must be resumed against the same catalog/journal and active Registry run.
- TEST stays inaccessible to the runtime image loader; the report states NOT_ACCESSED. The model result remains exploratory unsupervised BCQE, not a tissue or diagnostic claim.

The module and synthetic tests are now in PR #49; ADR and installable console-script mapping are handled by PR #52. The local supervisor pathway adapter and interruption recovery remain separate. No live Range/DICOM/BCQE campaign is claimed.

## E0.51 — Operator entry point for the remote Mammo-MX BCQE campaign (2026-12-22)

The Python API chain is now exposed through the installed \`oncoprecision-mammo-mx-bcqe\` entry point and \`scripts/research/run_mammo_mx_remote_bcqe.py\`.

Default invocation is strictly preflight-only: release metadata/Metadata.csv integrity and thirteen one-byte Range probes. It does not build ZIP member indexes, open DICOM pixels, create experiment state or launch a model. Cohort execution requires the explicit \`--execute-bcqe\` flag plus the existing accepted DatasetRecord, protected external identity key, catalog, completed resumable audit journal/output, frozen patient split, active verified Experiment Registry run, bundle and frozen protocol snapshot. Required argument validation precedes network work.

The command composes existing owners rather than duplicating them: MammoMXRemoteCatalog, BoundedAssetCache, ExperimentRegistry, ExperimentArtifactWriter and \`run_remote_bcqe_fcm_from_audit()\`. The exact frozen split file bytes are SHA-256-bound to the runner's active Experiment Manifest. The runner still performs the authoritative audit/journal/member/catalog reconciliation and performs its own preregistered bundle/protocol/code/tree/endpoint checks before DICOM member reads. Successful completion uses the existing artifact writer and Training Result Adapter/Registry completion path.

The preflight Metadata.csv bytes are held only in a short-lived temporary directory below the configured external cache root and removed on normal exit. They are not inserted into the image cache or Registry artifacts. The operator report is redacted and excludes source-patient tokens, raw ImageID, member paths and key bytes. TEST remains aggregate-only and is never opened by the remote runner.

**Validation status:** synthetic CLI tests cover the execution gate, preflight block, existing Registry/audit reuse, metadata temp cleanup and report redaction. Exact-head CI for this CLI increment is pending. No live Zenodo endpoint probe, real DICOM processing, cohort-scale performance or clinical validation is claimed.

## E0.55 — Supervised remote BCQE CLI handoff

`oncoprecision-mammo-mx-remote-bcqe` is the operator entrypoint for the existing remote BCQE execution path. It is a pathway command, not an alternate dataset registry or training engine. It consumes the completed audit state already committed by the remote audit command: external Metadata.csv, release-bound catalog, append-only journal, audit output receipts and shared bounded image cache.

The ordering is safety-critical:

1. Validate external paths, accepted DatasetRecord/research-use gate, identity key/version and all required existing audit artifacts.
2. Open the existing ExperimentRegistry and construct ExperimentArtifactWriter for the supplied experiment ID and run root. A non-active Registry run fails before source metadata is fetched.
3. Invoke the same preregistration preflight as the underlying runner. It binds the active Registry receipts, current Git commit/tree, verified bundle, frozen protocol, exact frozen patient-split bytes and declared split SHA-256.
4. Only after that preflight passes, fetch lightweight Zenodo archive descriptors and invoke the existing runner with the existing remote catalog, audit journal, audit receipts and bounded cache.
5. The runner persists each per-image result under the active lease and owns the single Registry completion lifecycle. The CLI independently checks the durable run manifest and refuses success unless the run is EXPLORATORY_CLUSTERING_COMPLETE and TEST remains NOT_ACCESSED.

The runner's execution context exposes only TRAIN/VALIDATION AssetRefs and their member locators. TEST is retained as aggregate split-coverage evidence only. The CLI does not train a malignancy model, convert BI-RADS/density into ground truth or change the existing scientific interpretation.

**Current gap:** this is an operator command, not yet a scheduled local-supervisor pathway. ADR-0043 records this decision. A subsequent local-supervisor adapter must submit this same command as a governed job, persist the same experiment/run IDs, and recover a process interruption from the Registry/journal without creating a second run. Exact-head CI, live Zenodo Range verification, real-data AIME/BCQE execution, cohort-scale benchmark and institutional authorization remain separate acceptance gates.
