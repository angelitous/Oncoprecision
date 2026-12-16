# OncoPrecision — Master Validation Matrix

**Versión:** 1.0.10 · **Corte:** 2026-12-13  
**Registro canónico:** `docs/validation/master_validation_matrix.json`  
**Schema:** `schemas/master-validation-matrix.schema.json`

## 1. Objetivo de entrega

El INCAN recibirá el proyecto completo, integrado, automatizado, instalable y validado computacionalmente. No será el entorno para terminar módulos. La institución será el sitio de validación externa institucional y física; esa etapa no puede sustituirse mediante datasets públicos o simulación.

OncoPrecision continúa siendo un prototipo de investigación, no un dispositivo médico y no está autorizado para uso clínico.

## 2. Estados de implementación

| Estado | Significado |
|---|---|
| `SPECIFIED` | Arquitectura o requisito documentado; sin implementación funcional completa. |
| `NOT_IMPLEMENTED` | Módulo objetivo no construido; pueden existir métricas auxiliares. |
| `PROTOTYPE` | Implementación exploratoria. |
| `PARTIAL` | Componentes funcionales, pero alcance incompleto. |
| `IMPLEMENTED` | Contrato completo, integrado y versionado. |
| `BLOCKED` | Dependencia científica o de datos que impide avanzar. |

## 3. Niveles de validación

| Nivel | Evidencia |
|---|---|
| `NOT_STARTED` | Sin pruebas suficientes registradas. |
| `UNIT_TESTED` | Tests unitarios/contratos; no implica benchmark. |
| `UNIT_AND_SYNTHETIC_TESTED` | Tests unitarios y casos sintéticos controlados. |
| `REFERENCE_BENCHMARKED` | Comparación independiente con referencia y tolerancias predefinidas. |
| `EXTERNALLY_VALIDATED` | Validación externa independiente, por ejemplo en INCAN. |
| `BLOCKED` | Falta un estándar de referencia para validar la función. |

Las fixtures sintéticas verifican software y aritmética; no prueban exactitud física, eficacia clínica ni generalización.

## 3.1. Arquitectura de entrenamiento multi-dataset / multi-pathway (E0.20)

E0.20 no equivale a un único clasificador BCQE. Es la integración de contratos, compatibilidad fuente-tarea, particiones, modelos/análisis especializados y evaluación para ROI, BCQE, NVCE, MLLE, detección, segmentación de lesiones, malignidad condicionada, incertidumbre y QA físico. La relación exacta entre datasets, tareas y requisitos se valida en `docs/research/registry/task_dataset_compatibility.json`; el diseño científico está en `docs/research/MULTI_DATASET_MULTI_PATHWAY_TRAINING_ARCHITECTURE.md`.

El trainer Mammo-MX D1-D4 es un adaptador auxiliar de concordancia con la categoría del lector. No equivale a segmentación tisular. VinDr-Mammo es candidato para localización bajo DUA; CBIS-DDSM e INbreast requieren auditoría de anotaciones/dominio; las máscaras anatómicas/tisulares requieren referencias expertas; malignidad exige correspondencia lesión-paciente-muestra-histopatología. El estado de implementación de cada módulo permanece independiente y no cambia por la mera existencia de este registro.

## 4. Vista de los 25 módulos

| ID | Fase | Módulo | Implementación | Validación |
|---|---|---|---|---|
| `research-operating-system` | P0 | Research operating system and study governance | `PARTIAL` | `UNIT_AND_SYNTHETIC_TESTED` |
| `dataset-intake-governance` | P1 | Dataset intake, provenance, rights and privacy governance | `PARTIAL` | `UNIT_AND_SYNTHETIC_TESTED` |
| `dataset-recovery-connectors` | P1 | Automated public and institutional dataset recovery | `NOT_IMPLEMENTED` | `NOT_STARTED` |
| `aime-dicom-ingestion` | P2 | AIME DICOM acquisition and representation semantics | `PARTIAL` | `UNIT_AND_SYNTHETIC_TESTED` |
| `scanner-characterization` | P3 | Scanner and acquisition characterization | `PARTIAL` | `UNIT_AND_SYNTHETIC_TESTED` |
| `physics-aware-engine` | P3 | Physics-aware mammography and detector model | `SPECIFIED` | `NOT_STARTED` |
| `phantom-equipment-qa` | P3 | Phantom and equipment QA evidence registry | `PARTIAL` | `UNIT_AND_SYNTHETIC_TESTED` |
| `phantom-uniformity-response-noise` | P3 | Phantom uniformity and multiexposure response/noise | `PARTIAL` | `UNIT_AND_SYNTHETIC_TESTED` |
| `phantom-mtf` | P3 | Presampling MTF analysis | `PARTIAL` | `UNIT_AND_SYNTHETIC_TESTED` |
| `phantom-nps` | P3 | 2D NPS/NNPS and multilevel NPS | `PARTIAL` | `UNIT_AND_SYNTHETIC_TESTED` |
| `phantom-dqe` | P3 | Mammography DQE: NNPS research and IEC W_in/W_out | `PARTIAL` | `UNIT_AND_SYNTHETIC_TESTED` |
| `iec-dqe-uncertainty` | P3 | IEC DQE repeatability and GUM/JCGM 101 | `PARTIAL` | `UNIT_AND_SYNTHETIC_TESTED` |
| `synthetic-reference-lab` | P3/P13 | Synthetic image, phantom and known-answer laboratory | `NOT_IMPLEMENTED` | `NOT_STARTED` |
| `image-level-qc` | P4 | Image-level technical quality control | `PARTIAL` | `UNIT_AND_SYNTHETIC_TESTED` |
| `roi-anatomical-intelligence` | P5 | ROI and anatomical integrity | `PROTOTYPE` | `UNIT_AND_SYNTHETIC_TESTED` |
| `bcqe` | P6 | BCQE breast composition quantification | `PARTIAL` | `UNIT_AND_SYNTHETIC_TESTED` |
| `nvce` | P7 | NVCE feature extraction and calibration experiments | `NOT_IMPLEMENTED` | `NOT_STARTED` |
| `mlle` | P8 | MLLE 2D component measurement | `NOT_IMPLEMENTED` | `NOT_STARTED` |
| `detection-intelligence` | P9 | Full-field finding detection and localization | `NOT_IMPLEMENTED` | `NOT_STARTED` |
| `malignancy-intelligence` | P10 | Histopathology-linked malignancy classification | `BLOCKED` | `BLOCKED` |
| `uncertainty-integrity` | P11 | Model/data uncertainty, calibration and integrity | `PARTIAL` | `UNIT_AND_SYNTHETIC_TESTED` |
| `qc-orchestrator` | P12 | Cross-stage QC and bounded recovery | `PARTIAL` | `UNIT_AND_SYNTHETIC_TESTED` |
| `evaluation-benchmark-evidence` | P13 | Evaluation, benchmark and evidence registry | `PARTIAL` | `UNIT_AND_SYNTHETIC_TESTED` |
| `research-interface-reporting` | P14 | Research interface and reproducible reporting | `NOT_IMPLEMENTED` | `NOT_STARTED` |
| `hybrid-deployment-security` | P15 | Hybrid deployment, institutional integration and security | `SPECIFIED` | `NOT_STARTED` |

## 5. Registro detallado por módulo

### research-operating-system — Research operating system and study governance

**Estado:** `PARTIAL` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/experiments/bundle.py`, `src/oncoprecision/experiments/registry.py`, `src/oncoprecision/experiments/execution.py`, `src/oncoprecision/experiments/pathway_runner.py`, `docs/research/EXPERIMENT_BUNDLE_CONTRACT.md`, `docs/research/EXPERIMENT_EXECUTION_CONTRACT.md`, `docs/research/PATHWAY_EXECUTION_ADAPTER_CONTRACT.md`, ADR-0025, ADR-0026 y ADR-0027.
- **Tests:** `tests/test_experiment_registry.py`, `tests/test_experiment_bundle.py`, `tests/test_experiment_execution.py`, `tests/test_pathway_runner.py`, `tests/test_research_catalog.py`, `tests/test_research_os.py`.
- **Benchmarks:** Freeze receipt and strict JSON validation; source/intake hash reconciliation; split group completeness/leakage; endpoint/statistical-plan binding; registry first-event/state-machine/hash-chain verification; run-context binding; exact endpoint/reference-standard inventory; artifact hash and post-registration re-verification; deterministic synthetic runner-summary bytes; one-command run-pathway lifecycle.
- **Criterios:** Every executable experiment must pass `validate-bundle` and register through `register-verified`; `start-verified` revalidates the bundle and creates a run-context receipt. The initial `run-pathway` adapter accepts only a fixed allowlisted synthetic runner and assertion IDs frozen in config; it generates a path-free deterministic summary and MVP-0B.2 report, registers results and calls `verify-results`. Assertion fractions are software checks only; they are not biomedical performance metrics. Research cohorts still require patient-grouped splits.
- **Brechas:** No ROI/BCQE/Detection/Malignancy model runner, reader study, real-cohort runner or physical-acquisition runner; no immutable snapshot locking the exact inputs for the full runtime; no physical-acquisition bundle, signed freeze receipt, WORM event store, authenticated external rights/DUA, expert-reference dataset, pathology linkage or clinical/physical validation. Result files remain external local artifacts and require explicit `verify-results` for byte-level re-verification.
- **Validación externa INCAN:** Review protocol, endpoint freeze, source authorization, patient grouping and the boundary between software assertion fractions, result provenance and independently validated scientific endpoints.

### dataset-intake-governance — Dataset intake, provenance, rights and privacy governance

**Estado:** `PARTIAL` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/intake/engine.py`, `src/oncoprecision/intake/artifacts.py`, `src/oncoprecision/governance/contracts.py`, `src/oncoprecision/governance/registry.py`, `tests/test_intake.py`, `docs/governance/DATA_GOVERNANCE.md`, `src/oncoprecision/intake/verification.py`, `tests/test_run_verification.py`, `docs/architecture/MVP_0A_RUN_INTEGRITY_CONTRACT.md`, `docs/decisions/ADR-0024-run-integrity-manifest-and-independent-verifier.md`
- **Tests:** `tests/test_intake.py`, `tests/test_run_verification.py`
- **Datasets candidatos:** Mammo-MX: Mexican-domain DICOM after rights/schema/patient-linkage audit. NCI IDC: collection-specific access and rights audit. VinDr-Mammo, CBIS-DDSM, INbreast: annotation and license audit required.
- **Benchmarks:** Independent file inventory and hash comparison. Duplicate, corruption, missingness, PHI and rights-gate fixtures.
- **Criterios:** Unknown/prohibited rights fail closed before pixel processing. Source and derived objects have separate hashes and lineage. Patient hierarchy is pseudonymous and deterministic. Missing annotations remain unknown; no patient leakage. Privacy covers tags, private elements, burned-in pixels and overlays. Persisted runs include a SHA-256-linked integrity sidecar; the independent verifier checks JSON/NPY content and references without rerunning DICOM processing. Optional source-folder verification compares content hashes and duplicate multiplicity. Every unique source hash has one persisted file-processing disposition; dossier processing summaries and report processing/reason/image/scanner/duplicate/QC counters reconcile with persisted artifacts. Pixel references must resolve to the same source hash and pseudonymous patient/study/series identity.
- **Brechas:** Dataset-specific rights and annotation audits. Institutional de-identification and pixel privacy validation. Lesion/examination linkage adapters. The local sidecar is unsigned and not WORM; a privileged actor able to rewrite the complete run can recompute the hashes.
- **Validación externa INCAN:** Validate hospital-approved intake, privacy, access and lineage on approved test data.

### dataset-recovery-connectors — Automated public and institutional dataset recovery

**Estado:** `NOT_IMPLEMENTED` · **Validación:** `NOT_STARTED`

- **Evidencia:** `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`, `docs/governance/DATA_GOVERNANCE.md`
- **Tests:** No registrados.
- **Datasets candidatos:** Zenodo API; NCI IDC; local filesystem; future read-only DICOMweb.
- **Benchmarks:** Canonical DOI/collection metadata comparison. Fixture tests for pagination, retry, resume, checksum and throttling.
- **Criterios:** Resumable deterministic downloads; trusted checksums verified; local hashes recorded. Version, rate limits and errors are auditable. Initial PACS integration is read-only. Rights gates run before pixel processing.
- **Brechas:** No Zenodo/IDC clients, resumable object cache or DICOMweb connector.
- **Validación externa INCAN:** Test local import and read-only institutional endpoint after IT approval.

### aime-dicom-ingestion — AIME DICOM acquisition and representation semantics

**Estado:** `PARTIAL` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/dicom/reader.py`, `src/oncoprecision/dicom/representations.py`, `src/oncoprecision/intake/engine.py`, `tests/test_dicom_reader.py`, `tests/test_representations.py`, `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`
- **Tests:** `tests/test_dicom_reader.py`, `tests/test_representations.py`
- **Datasets candidatos:** Mammo-MX after rights/privacy audit. Synthetic Part 10 mammography edge-case fixtures.
- **Benchmarks:** DICOM PS3.3, PS3.5 and PS3.15; pydicom codec cross-check.
- **Criterios:** Consistent file-meta and dataset SOP identity. Immutable source pixels; transformations are traceable derivatives. Unsupported SOP/frames/syntax rejected or quarantined. Every supported syntax/codec has reproducible tests.
- **Brechas:** JPEG, JPEG-LS, JPEG 2000 and RLE codec coverage incomplete. Advanced LUT, malformed metadata, overlays and extra IOD cases.
- **Validación externa INCAN:** Compare approved DICOM objects with independent viewer/parser.

### scanner-characterization — Scanner and acquisition characterization

**Estado:** `PARTIAL` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/scanner/characterization.py`, `src/oncoprecision/domain/profile.py`, `tests/test_scanner_characterization.py`, `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`
- **Tests:** `tests/test_scanner_characterization.py`
- **Datasets candidatos:** Mammo-MX for multi-vendor metadata after audit; approved phantom acquisitions.
- **Benchmarks:** DICOM definitions, manufacturer documentation and cross-vendor audit.
- **Criterios:** Every fact records source tag, unit and unknown state. Class signature is not a unique physical device identifier. Conflicts are surfaced rather than inferred.
- **Brechas:** Multi-vendor/manufacturer mapping and physical linkage not validated.
- **Validación externa INCAN:** Compare with equipment technical record and physicist-confirmed acquisition logs.

### physics-aware-engine — Physics-aware mammography and detector model

**Estado:** `SPECIFIED` · **Validación:** `NOT_STARTED`

- **Evidencia:** `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`, `docs/research/RESEARCH_CHARTER.md`
- **Tests:** No registrados.
- **Datasets candidatos:** Published spectrum/attenuation references with units; synthetic known-truth cases.
- **Benchmarks:** Traceable mammography physics reference calculations.
- **Criterios:** Equations state assumptions, units and domain. Dimensional tests reject incompatible units. Compare outputs with independent calculations. Do not infer non-identifiable physics from pixels.
- **Brechas:** No integrated spectrum, filtration, attenuation, scatter or detector-conversion model.
- **Validación externa INCAN:** Compare frozen predictions with measured beam quality and geometry records.

### phantom-equipment-qa — Phantom and equipment QA evidence registry

**Estado:** `PARTIAL` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/qa/equipment.py`, `tests/test_equipment_qa.py`, `docs/qa/EQUIPMENT_QA_RECORD_SCHEMA.md`, `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`
- **Tests:** `tests/test_equipment_qa.py`
- **Datasets candidatos:** Approved equipment QA records and phantom measurements; synthetic criteria fixtures.
- **Benchmarks:** Model/version-applicable manufacturer, ACR, IAEA or local criteria.
- **Criterios:** Criteria cite source/version/section/applicability. No PASS/FAIL without approved evidence. Final PASS requires qualified physicist sign-off. Records are versioned and immutable.
- **Brechas:** External physicist concordance and signature workflow.
- **Validación externa INCAN:** Shadow-mode comparison with existing official QA.

### phantom-uniformity-response-noise — Phantom uniformity and multiexposure response/noise

**Estado:** `PARTIAL` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/phantom/uniformity.py`, `src/oncoprecision/phantom/response_noise.py`, `tests/test_phantom_uniformity.py`, `tests/test_phantom_response_noise.py`, `docs/qa/PHANTOM_IMAGE_UNIFORMITY.md`, `docs/qa/PHANTOM_RESPONSE_NOISE.md`
- **Tests:** `tests/test_phantom_uniformity.py`, `tests/test_phantom_response_noise.py`
- **Datasets candidatos:** IAEA HHS 47 procedures; synthetic PMMA; authorized For Processing series.
- **Benchmarks:** IAEA HHS 47 §§4.2.9–4.2.10 and local approved protocol.
- **Criterios:** ROI, phantom geometry and acquisition conditions explicit. Regression/residuals/units/hashes reproducible. DR/CR semantics separated; unsupported normalization abstains. No equipment decision without approved criterion.
- **Brechas:** Independent reference comparison, physical phantom and dosimetry validation.
- **Validación externa INCAN:** Compare with independent analysis of identical authorized phantom series.

### phantom-mtf — Presampling MTF analysis

**Estado:** `PARTIAL` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/phantom/mtf.py`, `tests/test_phantom_mtf.py`, `docs/qa/PHANTOM_MTF.md`
- **Tests:** `tests/test_phantom_mtf.py`
- **Datasets candidatos:** Synthetic slanted edges with known blur/pitch; AAPM TG162 examples; authorized edge images.
- **Benchmarks:** IAEA HHS 47 §4.2.11; AAPM TG162; applicable IEC method.
- **Criterios:** Known-answer MTF within preregistered tolerance. Direction, spacing, reviewed edge ROI and linearization mandatory. Abstain for presentation/derived images or missing geometry. Compare full curves.
- **Brechas:** Independent TG162 comparison and physical edge-tool traceability.
- **Validación externa INCAN:** Paired comparison with independent reference implementation on identical acquisitions.

### phantom-nps — 2D NPS/NNPS and multilevel NPS

**Estado:** `PARTIAL` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/phantom/nps.py`, `src/oncoprecision/phantom/nps_series.py`, `tests/test_phantom_nps.py`, `tests/test_phantom_nps_series.py`, `docs/qa/PHANTOM_NPS.md`, `docs/qa/PHANTOM_NPS_SERIES.md`
- **Tests:** `tests/test_phantom_nps.py`, `tests/test_phantom_nps_series.py`
- **Datasets candidatos:** Synthetic flat-field ensembles with known spectra; TG162; authorized repeat flat-fields.
- **Benchmarks:** AAPM TG162; IEC 62220-1-2; independent periodogram under matched normalization.
- **Criterios:** Known-noise spectra/frequency grids meet preregistered tolerances. For Processing and calibration state matched. Measured kerma linked to settings; mAs not a dose substitute. ROI/window/detrend/units explicit.
- **Brechas:** Independent implementation and physical flat-field series; finite-sample/cross-frequency uncertainty.
- **Validación externa INCAN:** Compare against independent NPS analysis of matched images and normalization.

### phantom-dqe — Mammography DQE: NNPS research and IEC W_in/W_out

**Estado:** `PARTIAL` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/phantom/dqe.py`, `src/oncoprecision/phantom/iec_dqe.py`, `tests/test_phantom_dqe.py`, `tests/test_phantom_iec_dqe.py`, `docs/qa/PHANTOM_DQE.md`, `docs/qa/PHANTOM_IEC_DQE.md`
- **Tests:** `tests/test_phantom_dqe.py`, `tests/test_phantom_iec_dqe.py`
- **Datasets candidatos:** AAPM TG162; synthetic known DQE; authorized matched MTF/NPS/STP/dosimetry.
- **Benchmarks:** AAPM TG162; IEC 62220-1-2; independent implementation of each formula.
- **Criterios:** NNPS and W_in/W_out stay distinct. Same inverse STP for required For Processing signals. MTF/SNR_in²/K_AD/NPS_out link to exact condition and frequency. Known-answer tolerances frozen before testing. No IEC conformity claim without full normative/physical validation.
- **Brechas:** Physical reference agreement, spectrum/q0/STP/HVL/dosimetry traceability; 2D DQE(u,v); complete clause assessment.
- **Validación externa INCAN:** Independent physicist calculation on identical source acquisitions.

### iec-dqe-uncertainty — IEC DQE repeatability and GUM/JCGM 101

**Estado:** `PARTIAL` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/phantom/iec_empirical_uncertainty.py`, `src/oncoprecision/phantom/iec_dqe_pilot_kit.py`, `src/oncoprecision/phantom/iec_dqe_type_b_inventory.py`, `src/oncoprecision/phantom/iec_gum_uncertainty.py`, `src/oncoprecision/phantom/iec_uncertainty_design.py`, `tests/test_phantom_iec_empirical_uncertainty.py`, `tests/test_iec_dqe_pilot_kit.py`, `tests/test_iec_dqe_type_b_inventory.py`, `tests/test_phantom_iec_gum_uncertainty.py`, `docs/qa/IEC_DQE_REPEATABILITY_PROTOCOL.md`, `docs/qa/IEC_DQE_GUM_BUDGET.md`
- **Tests:** `tests/test_phantom_iec_empirical_uncertainty.py`, `tests/test_iec_dqe_pilot_kit.py`, `tests/test_iec_dqe_type_b_inventory.py`, `tests/test_phantom_iec_gum_uncertainty.py`
- **Datasets candidatos:** Synthetic complete blocks with known covariance; authorized repeated blocks with traceable STP/dosimetry.
- **Benchmarks:** JCGM 100/101; BIPM GUMsuite; independent Monte Carlo implementation.
- **Criterios:** Known covariance/hand-calculable cases pass. MC stability and first-order/nonlinear tolerances preregistered. Type B evidence/units/PDF/df/sensitivities/dependence documented. Exact hashes link Type A/design/manifest/inventory. No physical uncertainty claim without real blocks.
- **Brechas:** No physical repeat blocks; no independent MC benchmark or covariance-estimation uncertainty; hashes do not prove source authenticity or independence; cross-frequency covariance incomplete.
- **Validación externa INCAN:** Run repeat protocol and compare with independent metrology analysis.

### synthetic-reference-lab — Synthetic image, phantom and known-answer laboratory

**Estado:** `NOT_IMPLEMENTED` · **Validación:** `NOT_STARTED`

- **Evidencia:** `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`, `docs/research/RESEARCH_CHARTER.md`
- **Tests:** No registrados.
- **Datasets candidatos:** Procedural edge, flat-field, Poisson/Gaussian/structured noise and detector response with latent truth.
- **Benchmarks:** Closed-form MTF/NPS/DQE; Monte Carlo generator verification; independent references.
- **Criterios:** Generators document equations/units/seeds/truth. Distributions match theoretical moments/spectra within preregistered tolerance. Synthetic data labeled and barred from acquired clinical data. Fault injection covers blur, noise, drift, saturation and missing calibration.
- **Brechas:** No reusable image generator or known-truth corpus.
- **Validación externa INCAN:** Use synthetic data for software assurance only, separate from physical concordance.

### image-level-qc — Image-level technical quality control

**Estado:** `PARTIAL` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/pipeline.py`, `src/oncoprecision/qc/engine.py`, `tests/test_pipeline.py`, `tests/test_qc.py`
- **Tests:** `tests/test_pipeline.py`, `tests/test_qc.py`
- **Datasets candidatos:** Synthetic controlled encoding, spacing, clipping, corruption and artifacts; Mammo-MX eligible subset.
- **Benchmarks:** DICOM pixel module and modality-specific technical QC references.
- **Criterios:** Invalid encoding/dimensions/scale flagged. Technical quality separated from diagnostic quality and lesion absence. Warnings/abstentions carry reason and evidence.
- **Brechas:** Artifact/positioning/coverage/noise QC incomplete; no adjudicated fault benchmark.
- **Validación externa INCAN:** Compare with technologist/physicist adjudication on non-clinical tests.

### roi-anatomical-intelligence — ROI and anatomical integrity

**Estado:** `PROTOTYPE` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/anatomy/roi_candidate.py`, `src/oncoprecision/anatomy/metrics.py`, `tests/test_roi.py`, `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`
- **Tests:** `tests/test_roi.py`
- **Datasets candidatos:** Audited public expert masks; synthetic truncation and artifact cases.
- **Benchmarks:** Expert masks; Dice, IoU, HD95, boundary and regional coverage.
- **Criterios:** Compare with expert references and regional metrics. Evaluate posterior/peripheral/chest-wall/pectoral regions. ROI never blocks full-field lesion detection. Missing masks are unknown.
- **Brechas:** Heuristic threshold/largest-component prototype; expert masks and robust MLO handling absent.
- **Validación externa INCAN:** Compare frozen outputs with expert masks; no diagnosis.

### bcqe — BCQE breast composition quantification

**Estado:** `PARTIAL` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/anatomy/fcm.py`, `src/oncoprecision/anatomy/metrics.py`, `tests/test_fcm.py`, `tests/test_uncertainty_metrics.py`, `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`
- **Tests:** `tests/test_fcm.py`, `tests/test_uncertainty_metrics.py`
- **Datasets candidatos:** Audited expert tissue masks; synthetic mixtures with labels and domain shift.
- **Benchmarks:** Expert masks, independent composition reference, reader agreement and cross-domain reproducibility.
- **Criterios:** Cluster mapping frozen from training/reference and no assumed cluster order. FCM membership is not probability/histology. Outputs state representation, ROI, scale and uncertainty.
- **Brechas:** Classic FCM primitive only; no validated adaptive/supervised composition model or reference cohort.
- **Validación externa INCAN:** Frozen-model comparison with approved external labels without test tuning.

### nvce — NVCE feature extraction and calibration experiments

**Estado:** `NOT_IMPLEMENTED` · **Validación:** `NOT_STARTED`

- **Evidencia:** `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`, `docs/research/RESEARCH_CHARTER.md`
- **Tests:** No registrados.
- **Datasets candidatos:** Audited cohorts with tissue masks/acquisition metadata; synthetic controlled feature shifts.
- **Benchmarks:** Feature stability, test-retest, inter-device/inter-view and calibration.
- **Criterios:** Features have definitions/units/version/input scope. Selection nested in patient-level training splits. Stability/drift separated from discrimination. No biomarker claim without biological validation.
- **Brechas:** Feature registry, extraction and calibration experiments absent.
- **Validación externa INCAN:** Freeze features; measure repeatability/domain shift without test refitting.

### mlle — MLLE 2D component measurement

**Estado:** `NOT_IMPLEMENTED` · **Validación:** `NOT_STARTED`

- **Evidencia:** `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`, `docs/research/RESEARCH_PROTOCOL.md`
- **Tests:** No registrados.
- **Datasets candidatos:** Expert masks; synthetic shapes with known geometry and spacing.
- **Benchmarks:** Known geometric phantom and expert masks; bias/repeatability.
- **Criterios:** Pixel and physical units separate; physical units require valid spacing. Coordinate/model version retained. Measurement bias and uncertainty quantified. No 3D inference from 2D.
- **Brechas:** No validated measurement engine or uncertainty model.
- **Validación externa INCAN:** Compare to known geometry and expert annotations.

### detection-intelligence — Full-field finding detection and localization

**Estado:** `NOT_IMPLEMENTED` · **Validación:** `NOT_STARTED`

- **Evidencia:** `src/oncoprecision/evaluation/detection.py`, `src/oncoprecision/validation/splits.py`, `tests/test_evaluation.py`, `tests/test_validation.py`, `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`, `docs/research/RESEARCH_PROTOCOL.md`
- **Tests:** `tests/test_evaluation.py`, `tests/test_validation.py`
- **Datasets candidatos:** VinDr-Mammo; CBIS-DDSM; INbreast; Mammo-MX only for supported audited labels.
- **Benchmarks:** Expert boxes/contours; FROC, sensitivity at fixed false positives/image, patient metrics, localization and CIs.
- **Criterios:** Implement and version full-field detector. Patient-level split before patches; hash partitions. No tuning on sealed test. Report FROC, false positives/image and subgroups. ROI cannot suppress candidates.
- **Brechas:** Only metric/split primitives; no trained detector, training pipeline or spatial annotation adapter.
- **Validación externa INCAN:** Frozen shadow inference and independent adjudication on approved cases.

### malignancy-intelligence — Histopathology-linked malignancy classification

**Estado:** `BLOCKED` · **Validación:** `BLOCKED`

- **Evidencia:** `src/oncoprecision/evaluation/classification.py`, `tests/test_evaluation.py`, `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`, `docs/research/RESEARCH_PROTOCOL.md`
- **Tests:** `tests/test_evaluation.py`
- **Datasets candidatos:** Only lesion-patient-exam-linked histopathology cohorts; no public source pre-approved.
- **Benchmarks:** Pathology-linked outcome and expert pathology adjudication.
- **Criterios:** Labels from lesion-linked histopathology, never BI-RADS proxy. Multiple lesions and temporal linkage explicit. Patient split and leakage checks. Report discrimination, operating points, calibration, CIs and prevalence.
- **Brechas:** No verified linked cohort or classifier; blocked pending governance/reference adequacy.
- **Validación externa INCAN:** Requires separate ethics/privacy/pathology approval; no clinical use.

### uncertainty-integrity — Model/data uncertainty, calibration and integrity

**Estado:** `PARTIAL` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/uncertainty/fuzzy.py`, `tests/test_uncertainty_metrics.py`, `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`
- **Tests:** `tests/test_uncertainty_metrics.py`
- **Datasets candidatos:** Synthetic shifts, corruption and known uncertainty; approved patient-grouped cohorts.
- **Benchmarks:** Reliability, Brier, calibrated risk/coverage and OOD benchmarks.
- **Criterios:** Aleatoric, epistemic, reference ambiguity, FCM ambiguity and OOD distinct. Calibration fitted without test leakage. Abstention risk/coverage measured. Low uncertainty is not absence of disease.
- **Brechas:** Only FCM membership entropy; ensembles, calibrated prediction, segmentation uncertainty and OOD absent.
- **Validación externa INCAN:** Frozen uncertainty policy evaluated against independent expert adjudication.

### qc-orchestrator — Cross-stage QC and bounded recovery

**Estado:** `PARTIAL` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/qc/engine.py`, `src/oncoprecision/qc/orchestrator.py`, `tests/test_qc.py`, `tests/test_pipeline.py`, `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`
- **Tests:** `tests/test_qc.py`, `tests/test_pipeline.py`
- **Datasets candidatos:** Synthetic PASS, WARNING, quarantine, abstain and failure event streams.
- **Benchmarks:** Contract tests, fault injection, audit event replay and bounded retry.
- **Criterios:** Stages emit provenance/version/parameters/metrics/failures. QC states versioned and scoped. Recovery bounded, idempotent and auditable. Technical pass is not diagnostic validity.
- **Brechas:** Stage contracts/events, rule registry and full event replay incomplete.
- **Validación externa INCAN:** Shadow-mode comparison against manually adjudicated non-clinical cases.

### evaluation-benchmark-evidence — Evaluation, benchmark and evidence registry

**Estado:** `PARTIAL` · **Validación:** `UNIT_AND_SYNTHETIC_TESTED`

- **Evidencia:** `src/oncoprecision/evaluation/classification.py`, `src/oncoprecision/evaluation/detection.py`, `src/oncoprecision/validation/splits.py`, `src/oncoprecision/experiments/manifest.py`, `tests/test_evaluation.py`, `tests/test_validation.py`
- **Tests:** `tests/test_evaluation.py`, `tests/test_validation.py`
- **Datasets candidatos:** Mammo-MX, VinDr-Mammo, CBIS-DDSM, INbreast only for verified labels and rights.
- **Benchmarks:** Known-answer metrics, patient leakage, cluster bootstrap, FROC and classification/segmentation metrics.
- **Criterios:** Metrics match hand calculations. Patient split before augmentation/tiling. Benchmark binds data/split hash, commit, model, seed and environment. Report denominators, missingness, CIs and subgroups. External test is sealed.
- **Brechas:** No unified dataset-to-benchmark runner/report registry; no external results.
- **Validación externa INCAN:** Preregister external endpoints and freeze artifacts before site test.

### research-interface-reporting — Research interface and reproducible reporting

**Estado:** `NOT_IMPLEMENTED` · **Validación:** `NOT_STARTED`

- **Evidencia:** `src/oncoprecision/cli.py`, `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`
- **Tests:** No registrados.
- **Datasets candidatos:** Synthetic case bundles with source/derived images, masks, results, QC and lineage.
- **Benchmarks:** Report snapshot and source-to-display traceability audit.
- **Criterios:** Source/derived views displayed separately with lineage. Every finding/output points to version and source. Warnings/abstentions visible. Reports reproducible from immutable run manifest.
- **Brechas:** CLI JSON only; no integrated viewer/report UI or role-aware review.
- **Validación externa INCAN:** Usability and traceability assessment using non-clinical cases.

### hybrid-deployment-security — Hybrid deployment, institutional integration and security

**Estado:** `SPECIFIED` · **Validación:** `NOT_STARTED`

- **Evidencia:** `docs/architecture/MASTER_PIPELINE_AND_PHASES.md`, `docs/governance/DATA_GOVERNANCE.md`, `docs/governance/INTEGRATED_DEVELOPMENT_FRAMEWORK.md`, `README.md`
- **Tests:** No registrados.
- **Datasets candidatos:** No public dataset; threat model, security fixtures and approved institutional test environment.
- **Benchmarks:** Threat model, RBAC/audit, backup/restore and offline tests.
- **Criterios:** Institution-controlled storage/local inference; no PHI export by default. RBAC, least privilege, audit, encryption and key management tested. Version integrity and rollback controlled. Network/offline/compute constraints verified. Security review before PHI access.
- **Brechas:** No local inference service, deployment bundle, RBAC integration or security tests; PACS/residency unverified.
- **Validación externa INCAN:** Isolated approved environment, read-only initial access, no patient-care integration.


## 6. Gate de entrega integral

El paquete **NO ESTÁ LISTO** hasta que todos los módulos requeridos cumplan simultáneamente:

1. `implementation_status=IMPLEMENTED`.
2. `validation_level=REFERENCE_BENCHMARKED` como mínimo.
3. Todos los paths de evidencia existen.
4. Cada criterio de aceptación tiene tests, resultados o benchmarks reproducibles vinculados.
5. No quedan brechas abiertas que bloqueen su alcance.
6. La versión se instala en un entorno limpio y reproduce resultados desde manifiestos versionados.

`EXTERNALLY_VALIDATED` no es requisito antes del envío: es la etapa posterior en la institución.

## 7. Datasets y referencias

Los datasets públicos son candidatos, no activos aprobados automáticamente. Antes de utilizarlos se verifica versión, licencia, permisos, estructura, linkage paciente/examen/imagen, semántica de etiquetas, privacidad y referencia estándar.

| Recurso candidato | Uso posible | No demuestra por sí solo |
|---|---|---|
| Mammo-MX | Ingestión DICOM y caracterización del dominio mexicano. | MTF/NPS/DQE físico ni histopatología vinculada. |
| AAPM TG162 / DQEss | Método y software de referencia MTF/NPS/DQE. | Validación física del detector del INCAN. |
| Repetibilidad de fantomas | Variabilidad de las métricas que contiene. | Validez de algoritmos que requieren imágenes originales. |
| Dataset AEC/fantoma | Metadatos, exposición y métricas documentadas. | Trazabilidad dosimétrica sin certificados. |
| VinDr-Mammo, CBIS-DDSM, INbreast | Detección/segmentación según etiquetas y derechos auditados. | Histopatología lesion-linked automáticamente. |
| Fantomas sintéticos/digitales | Pruebas con verdad conocida y fault injection. | Respuesta física real del detector. |

Una imagen DICOM `FOR PRESENTATION` no es automáticamente válida para metrología. MTF/NPS/DQE requieren representación adecuada, linealización, geometría, calibración y condiciones de adquisición suficientes.

## 8. Laboratorio de validación computacional

Cada módulo aplicable debe recorrer: (1) known-answer tests; (2) pruebas sintéticas de ruido, blur, no linealidad, saturación, deriva y artefactos; (3) benchmark independiente con entradas/condiciones idénticas; (4) integración con datos públicos auditados; (5) regresión y fault injection; (6) validación externa con protocolo congelado y sin tuning del conjunto externo.

Las tolerancias no definidas por una norma o referencia deben justificarse y preregistrarse antes del benchmark. No se inventarán para hacer pasar pruebas.

## 9. Gates transversales

| Gate | Condición de paso | Bloqueo |
|---|---|---|
| Derechos/privacidad | Permisos y revisión por dataset/sitio. | Licencia desconocida, PHI no controlada o linkage no autorizado. |
| DICOM | SOP, Transfer Syntax, encoding y representación elegible. | PixelData corrupto o semántica desconocida. |
| Paciente | Todas las vistas/exámenes del paciente en una partición. | Solapamiento o identidad no confiable. |
| Metrología | Unidades, geometría, calibración, HVL, kerma y fuentes trazables. | Magnitud inferida sin evidencia. |
| Incertidumbre | Tipo A/B, covarianza, PDFs y dependencias documentados. | Doble conteo o dependencia no evaluada. |
| Reproducibilidad | Hashes, versiones, seed, entorno y reportes persistidos. | Resultado sin vínculo verificable con entradas. |
| Seguridad | Despliegue local, permisos mínimos y auditoría. | Exportación no autorizada o PACS no aprobado. |
| Claims | Conclusiones limitadas a evidencia. | Claims clínicos/IEC/equipo no validados. |

## 10. Reglas de entrenamiento

- Auditar licencia, etiquetas, linkage y privacidad antes de entrenar.
- Particionar por paciente antes de patches, vistas derivadas o augmentation.
- BI-RADS no sustituye histopatología.
- Detección y malignidad son tareas distintas.
- Malignidad permanece bloqueada sin referencia histopatológica vinculada a lesión y paciente.
- Congelar el conjunto externo: no ajustar modelos ni umbrales en él.
- Versionar pesos, código, datos, particiones, configuración, seeds y entorno. No guardar datos protegidos ni pesos restringidos en GitHub.

## 11. Paquete de transferencia

Antes de transferir deben existir release/commit/hashes, SBOM/dependencias, instalación/rollback, configuración local, RBAC/auditoría, modo offline si aplica, manifiestos no identificables, linaje de modelos, informe de validación computacional, benchmarks, limitaciones, protocolo externo preregistrado, manual técnico y respuesta a fallos.

La evaluación en INCAN comienza en shadow/research mode; no reemplaza QA oficial ni interviene en decisiones clínicas.

## 12. Automatización

```powershell
oncoprecision validate-master-validation-matrix `
  --matrix ".\\docs\\validation\\master_validation_matrix.json" `
  --output-json ".\\validation-output\\master-validation-matrix-report.json"
```

Un comando exitoso valida consistencia del registro y paths; no significa que el producto esté listo.

## 13. Estado inicial

La matriz contiene 25 módulos y el estado global es **NOT READY**. Hay componentes parciales de intake, DICOM, QA, MTF/NPS, DQE e incertidumbre; faltan conectores, laboratorio sintético de verdad conocida, modelos de detección, clasificador histopatológico, interfaz y despliegue institucional. Malignidad permanece bloqueada hasta contar con estándar lesion-linked aprobado.


## 14. MVP 0.1 staged release tiers

The machine-readable matrix defines cumulative MVP gates. These are not aliases for the broader FULL_PLATFORM gate.

| Tier | Adds | Exit evidence |
|---|---|---|
| MVP-0A | Governance, data intake, AIME, scanner profile, image QC and pipeline dossier | Rights-approved local 2D FFDM cohort, DICOM known-answer support, lineage and technical QC. |
| MVP-0B | ROI, BCQE, NVCE, MLLE, synthetic reference lab and their uncertainty | Expert masks, reference comparisons, unit-safe measurements and feature stability. |
| MVP-0C | Full-field detection | Locked patient-level test set, frozen detector and lesion-level FROC/error review. |
| MVP-0D | Integrated viewer/reporting and local deployment | Reproducible dossier, stage QC/uncertainty, local security and explicit conditional-module states. |
| MVP-0E | Physical assurance software | Independent numerical/reference benchmarks and a traceable phantom acquisition workflow, ready for external physical validation. |

The dataset-recovery connector module is outside MVP 0.1 because the first product boundary is controlled local-folder intake; production PACS/DICOMweb and public download automation are later extensions.

Malignancy is conditional in MVP-0D: when no eligible lesion/patient-linked histopathology cohort exists, it may remain BLOCKED only if every case dossier says NOT_AVAILABLE with reason NO_VALID_LESION_LINKED_HISTOPATHOLOGY_REFERENCE. It must never default to BENIGN or NEGATIVE.

The MVP-0E software package can be ready for external validation while physical acquisitions, certificate authenticity, dosimeter traceability and qualified physicist concordance remain pending. Those are the purpose of the external validation stage, not outcomes that software CI can certify.

## 15. MVP-0A integration update — 2026-12-12

The current branch adds explicit three-state dataset admission, per-file processing outcomes linked to source hashes, a scanner-class registry, versioned image technical QC rules (1.1.0), per-study research dossiers and a final intake_report.json completion artifact. These changes are backed by synthetic tests and are recorded in the active source tree.

The machine-readable statuses of dataset-intake-governance, aime-dicom-ingestion, scanner-characterization, image-level-qc, qc-orchestrator and evaluation-benchmark-evidence remain PARTIAL. This increment does not authenticate external licenses/ethics evidence, approve a clinical cohort, establish pixel-level anonymity, benchmark every DICOM codec, validate physical scanner behavior or satisfy the MVP-0A reference-benchmark gate. The matrix must continue to report the tier as not release-ready until those requirements have evidence.

## 16. MVP-0B.2 — verified experiment execution and result evidence (2026-12-13)

The experiment registry now has a strict result-report contract bound to the registered manifest, verified bundle and RUN_STARTED execution-context receipt. The registry recomputes the SHA-256 and byte size of each report artifact under a safe local run root. Successful completion is only possible through an atomic result-registration path that appends artifact evidence, RESULTS_RECORDED and RUN_COMPLETED. The generic event API cannot create those success receipts.

The separate verify-results command reopens a previously recorded result report and re-hashes its files to detect post-registration drift. The ordinary experiment verify command checks the SQLite database and event-chain/state-machine integrity; it does not claim to have reopened external result files.

This increment is an engineering evidence-control plane, not an execution adapter for model training/inference, reader studies, physical acquisitions or task-specific analysis. Tests use synthetic software assertions only. No scientific performance, pathology correctness, physical QA or clinical validity is inferred. The research-operating-system row remains PARTIAL / UNIT_AND_SYNTHETIC_TESTED, and MVP release readiness remains dependent on the independent data/reference/physical evidence gates.


## 17. MVP-0B.3 — deterministic synthetic pathway adapter (2026-12-13)

An allowlisted deterministic runner now executes the synthetic dataset-intake/governance software pathway end to end. The run-pathway CLI command preflights the hash-bound runner configuration, validates the bundle, starts a unique verified run, evaluates the frozen assertion inventory, writes runner-summary.json and result-report.json, records the outputs through the MVP-0B.2 registry and re-opens the artifacts to verify their hashes.

The current assertions cover bundle/manifest linkage, config/seed binding, split audit reconciliation, endpoint/reference-standard binding and intake/source verification. The runner configuration cannot select arbitrary modules or commands, and run directories are not overwritten.

The endpoints are fractions of deterministic software assertions. They are not segmentation, detection, malignancy, clinical or physical-performance measures. The adapter is a reference implementation for the execution contract only. The research-operating-system row remains PARTIAL / UNIT_AND_SYNTHETIC_TESTED; real cohort, model, reader, pathology and physical QA runners remain future work.


## 19. Current integration CI and PR #29 base synchronization — 2026-12-16

PR #27 current head `4f761f7dac52b3de8c1417dfb8459adc3874ec22` passed continuous code assurance (`49713249996`) and CPU synthetic smoke (`49713249987`).

PR #28 current head `62c0d54317a1d93baddfa29230952bfcc192de2b` is synchronized to the current PR #27 head. CPU push smoke (`49713523251`) passed; push assurance (`49713523266`) and PR-triggered assurance/smoke (`49713532106` / `49713532015`) were still running at the latest poll. Keep the PR Draft until current-head CI completes.

PR #29 prior head `935707ceaddc91d3a79688d6c8295ce53c06cb10` passed exact-head continuous assurance (`49622988792`) and CPU synthetic smoke (`49622988845`). The storage implementation retains the bounded cache, persistent counters, configured-path accounting and local provenance-checked artifact archive. After synchronization to PR #28 HEAD `62c0d54317a1d93baddfa29230952bfcc192de2b`, new exact-head CI is required. Earlier CI is not carried forward as proof for the new merge commit.

The graph remains 33 edges: 30 non-malignancy runtime-conformance verified and three Malignancy edges blocked by policy. The physical research-space module remains SPECIFIED_ONLY. The 50.7 GB / 2 GB storage comparison is illustrative only; no real remote-source saving or clinical validation is claimed.


## 20. PR #30 Mammo-MX acquisition correction — 2026-12-16

The acquisition adapter now strips only an optional leading Zenodo `v`/`V` version prefix and surrounding whitespace before comparison with the pinned `EXPECTED_VERSION`; the normalized value is persisted in the manifest. Tests use mocked publisher metadata and a temporary output directory. Unexpected releases remain blocked, and source DOI/ID, file catalogue, licensing, checksums and download scope remain unchanged.

Prior exact-head PR checks on `78563ff201117a5048e3fab3c5b33231f980bd2d` passed continuous assurance (`49641184175`) and CPU synthetic smoke (`49641184167`). The current branch is synchronized to PR #29 head `a2b0ee2e0aed53fd7e987ca2eba5727427ce6b03`; new head CI is required. No live Zenodo payload was downloaded.


## 21. PR #31 Windows local runtime entrypoint — 2026-12-16

PR #31 prior head 0ad5f6c624d4ab6b19752984dd3a01227d21388f passed exact-head assurance (49712560300) and CPU synthetic smoke (49712560198). The implementation has been synchronized to PR #30 current head a81089d2e18bbbb372534daad72595d700733587; exact-head checks on the new commit are required.

The single PowerShell facade delegates to existing runtime owners. The confirmed live acquisition was metadata-only: 13,659 CSV rows and unique ImageID values; no cohort ZIP, DICOM or model training occurred. The private DatasetRecord remains PENDING / REQUIRES_REVIEW. Local Windows setup, Task Scheduler, DICOM processing, real cohort training, physical QA and clinical validation are not proven by CI.

## 22. Mammo-MX B0 privacy, derivation and pixel-review evidence — 2026-12-16

PR #32 adds a header-only privacy v2 audit, coded Acquisition Context preflight, pilot-scoped secure B0 derivative, HMAC-scoped sequence-path recurrence, offline GDCM gallery and aggregate-only pixel-screen submission. The header audit parsed 20/20 files, counted 80 private-creator reservation elements and 772 private data-element instances across 39 distinct private tag kinds, found zero unmapped private blocks, and reported two invalid optional InstanceCreatorUID values. It exports no raw identity/private values, raw UIDs or PixelData.

The derivative created 20 pseudonymous copies, verified source-file hashes unchanged and byte-identical PixelData payloads (20/20). The derivation read payload bytes for integrity verification but did not decode or modify them. The offline gallery decoded derived copies only. The derivative retains PatientIdentityRemoved=NO and explicitly disclaims complete DICOM IOD/PS3.15 conformance.

The submitted aggregate visual-screen summary reports 20 pseudonymous images with all four structured criteria NO. It also records that an accidental free-text “yes” was corrected and had no effect on structured decisions. However, reviewer authorization is self-attested (independent authorization not verified), the current-session derived-manifest match is NOT_VERIFIED_IN_THIS_SESSION, and privacy decision remains self-reported/pending governance. Training and clinical use remain false.

PR #32 old head `da049f5058adcb4440a2c9d84c9a0a31a011be88` passed exact-head continuous assurance (`49710572455`) and CPU synthetic smoke (`49710572436`). The current branch is synchronized to PR #31 head `61a983b52732833d3606fc4b6d6729cef504278a`; the new two-parent head must pass fresh exact-head CI. No B1–B6 acquisition or full-dataset admission is claimed.


## 23. Sequential dataset/task campaign orchestration — 2026-12-16

Added a task/dataset campaign controller that composes the canonical Data Catalog, source profiles, task/dataset compatibility registry, training-adapter registry, DatasetRecord/AIME admission and existing task-specific runners. It enumerates six dataset profiles and 18 registered task bindings in deterministic order. Planning is read-only; execution is one process at a time and only follows task/source/AIME/runtime gates. FCM retains its exploratory designation and explicit opt-in.

The audit found a critical source-storage mismatch and corrected the catalog: Mammo-MX is now IMPLEMENTED_AUDIT_ONLY for campaign execution. Its existing audit and D1-D4/FCM cohort code expect a complete local DICOM tree; the cache-backed FCM loader only copies from already-local paths. The existing range/selective retrieval provider and asset registry are VinDr/PhysioNet-specific and do not resolve Zenodo 17740027 ZIP members. Therefore no Mammo-MX density or FCM task can be dispatched, even with all governance booleans set true. No 74.6 GB archive mirror is part of the campaign.

The campaign runtime validator was also corrected to require only task-specific split/protocol bindings and to permit a new output directory to be absent during planning. Regression tests cover canonical catalog ordering, the Mammo-MX source block, FCM exploratory semantics, deterministic disk-pressure cleanup and sequential dispatch using an isolated synthetic eligible-plan fixture. Exact-head CI must pass after the latest commits; no real cohort training has run.

Experiment Registry result integration remains incomplete for density, detection and U-Net tasks. The local run-manifest is not a Registry result receipt. Only mark a task Registry-registered after the existing Training Result Adapter and Experiment Registry verify its exact artifacts.
