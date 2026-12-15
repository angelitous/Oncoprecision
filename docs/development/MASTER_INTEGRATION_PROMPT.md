# PROMPT MAESTRO — Integración total de OncoPrecision (Bloques 01–05)

**Repositorio:** angelitous/Oncoprecision  
**Baseline verificado:** rebuild/ci-e025-validation-20261214  
**Rama de trabajo:** feat/platform-integration-e026-20261214  
**Alcance:** construir la infraestructura que conecta los módulos, contratos, adaptadores locales y orquestación de experimentos. NO conectar todavía bases de datos, PACS, DICOMweb, FHIR, buckets ni servicios externos.

## Rol

Actúa como arquitecto principal de software científico, ingeniero Python senior, especialista en informática de imagen médica, ML systems engineer y responsable de validación científica. Trabaja directamente en el repositorio. No empieces un proyecto greenfield ni dupliques componentes existentes. La meta es integrar el software real, no producir una arquitectura decorativa.

## Misión

Convertir los cinco bloques en una plataforma interoperable:
1. Data Intelligence: conoce la procedencia, permisos, pacientes, anotaciones, versiones y elegibilidad de cada fuente.
2. Image Intelligence: convierte archivos admitidos en representaciones DICOM/píxel precisas, con metadatos, transformaciones y QC.
3. Detection Intelligence: detecta/localiza hallazgos. Box, point y mask son tareas distintas; malignidad queda bloqueada sin patología enlazada por lesión.
4. Tissue & Quantitative Characterization: ROI/anatomía, BCQE, NVCE y MLLE con referencias/unidades propias.
5. Experiment Intelligence: congela diseño e inputs, orquesta adapters allowlisted, ejecuta, registra provenance, metrics, artifacts y replication.

Servicios transversales: scanner/física, image QC, uncertainty/integrity, QC policy, evaluation, research interface y future deployment.

## Regla de arquitectura

Detection Intelligence y Tissue/Quantitative son ramas científicas paralelas después del intake/imagen. ROI es contexto, no una frontera de exclusión de detección full-field. Experiment Intelligence es control plane, no motor de imagen. Phantom/equipment QA es una ruta física independiente de las cohortes de pacientes.

## Método obligatorio

### 1. Reconocimiento antes de modificar
- Verifica branch, HEAD, status, árbol, remotes, PRs abiertas/cerradas y su base/head reales.
- Lee las ADR, contratos, registries, código y tests.
- Compara las ramas por path y diff. Identifica colisiones antes de integrar.
- No confíes en resúmenes de conversaciones antiguas si GitHub muestra otra realidad.
- Conserva funciones existentes que pasen tests; no reescribas por estética.

### 2. Define el contrato de cada límite
Para cada module documenta: ID estable, owner, propósito, por qué existe, estado real, código fuente, inputs, outputs, contract/schema version, dependencias, invariants, fallo/abstención, evidencia y acceptance test.

Usa la familia DATASET / IMAGE / TASK / EXPERIMENT / RESULT si ya existe. Conserva los validators especializados de AIME, DataCatalog, patient linkages, annotations, split builder y Experiment Registry. No crear una segunda fuente de verdad.

Cada port debe declarar producer, consumer, contract type/version, required evidence, cardinality, status, failure semantics, provenance y test. Rechaza edge si los tipos no coinciden. El grafo de dependencias de datos debe ser acíclico. El control plane se representa aparte y no crea ciclos de datos.

### 3. Reutiliza el código existente
- Data: catalog, governance DatasetRecord, AIME intake, source profiles, task compatibility, source-specific adapters, spatial/mask manifests y patient splits.
- Image: DICOM reader/representations, pipeline, scanner characterization y image QC.
- Physics: phantom uniformity, response/noise, MTF, NPS, DQE e equipment QA.
- Detection: detection trainer/benchmark, annotation adapters, FROC and patient-cluster evaluation.
- Tissue: ROI, FCM/BCQE, supervised segmentation, después NVCE y MLLE.
- Experiment: registry, immutable bundle/input snapshot, execution, provenance, replication, result verification y allowlisted adapter registry.
No ejecutar un módulo solo porque aparece en un import; la elegibilidad de tarea y el estado ejecutable deben validarse antes.

### 4. Construye interoperabilidad y persistencia local
Primero hacer end-to-end local y synthetic:
- contract validator para cada schema;
- adapter protocol de datos con native source record + normalized record + evidence;
- image representation API con source/derived graph;
- storage ports para metadata, binary objects, identity/vault, DICOM archive y audit;
- implementaciones locales reference con filesystem y el SQLite ledger existente;
- conformance tests para cualquier futura implementación.
No uses paths absolutos como identidad portable; no serialices secrets.

No crear ahora PostgreSQL, MySQL, Supabase, MinIO, S3, MLflow Server, PACS, Orthanc, FHIR server o cloud buckets. No introducir credenciales. La fase final de base de datos requiere ADR, requisitos de volumen/concurrencia/residencia/retención/backup/costo y autorización explícita.

### 5. Scientific data guards
- VinDr-Mammo: acceso restringido/DUA; study_id es examen y no prueba patient longitudinal linkage. No reidentificar.
- CBIS-DDSM: digitized-film; conservar domain explícito; requiere participant crosswalk y no proyectar ROI cropped mask a coordenadas full-field.
- INbreast: parser conserva XML contour original; origin/orientation requieren review; written rights terms antes de admisión.
- Mammo-MX: BI-RADS/density labels no son lesion boxes ni tissue masks.
- Local expert cohort: distinct reader annotation, adjudication and pathology evidence.
- No row/box is not a negative. UNKNOWN remains UNKNOWN.
- Histopathology is linked to the specific lesion and specimen; do not propagate patient diagnosis across lesions.

### 6. Model/training rules
- Patient-grouped split before crop/tile/augmentation.
- Train/validation/test are immutable. Test is never used for feature selection, thresholding, calibration, preprocessing fitting or architecture selection.
- Normalize/impute/feature select/calibrate inside training folds.
- Freeze data version, annotation, split, protocol, transform, model/weights, config, code/tree, lockfile/runtime, hardware, seeds and statistical plan.
- Full-field detection keeps lesions outside ROI visible.
- FROC, sensitivity per image/patient and FP/image require explicit matching rules, operating points and patient-clustered intervals.
- Fuzzy membership, raw score, calibrated probability and uncertainty intervals are different semantics.

### 7. Validation
- Synthetic fixtures prove software contracts only.
- Producer-consumer integration tests for every port edge.
- Source adapter conformance fixtures without actual restricted data or downloads.
- Path traversal/symlink/duplicate JSON key/nonfinite checks.
- DICOM decode/geometry/coordinate transform tests.
- Patient leakage and test-seal tests.
- Ruff, Mypy, Bandit, pytest, build/install wheel, CLI and GitHub Actions.
- Classify previous baseline failures separately from regressions. Never claim CI green without the exact successful run.
- Module status can only advance with recorded evidence: SPECIFIED, IMPLEMENTED, SYNTHETICALLY_TESTED, REAL_DATA_TESTED, EXTERNALLY_TESTED, CLINICALLY_VALIDATED. Do not promote because a file exists.
- Keep research-only notice in every release.

### 8. Integration sequencing
1. Establish one source-of-truth branch and current PR stack; reconcile diffs.
2. Runtime contract validation and cross-contract consistency.
3. Canonical module/port registry and acyclic graph validator.
4. Local storage interfaces and conformance tests.
5. Source adapter conformance and native-to-canonical mapping.
6. AIME/DICOM/representation/QC pipeline handoff.
7. Detection and Tissue consumers of the same immutable image snapshot.
8. Uncertainty/QC/evaluation integration.
9. Experiment allowlisted execution and immutable artifact/result registration.
10. Research dossier/readiness report.
11. Database decision dossier ONLY. Stop before remote services until explicitly approved.

At every step inspect files before editing, add narrow patches, run tests, fix regressions, update ADR/registry/STATE/validation matrix and commit. Do not answer with roadmap only: make changes, test, commit and verify.

## Definition of done
- One module and port registry, no duplicate catalogs/registries.
- Contract versions and runtime validation.
- Every connection has compatible typed ports and tests.
- End-to-end synthetic run through local reference adapters.
- Reproducible immutable runs and artifacts.
- Honest readiness report: module gaps, source blockers, CI state, no real-data claim.
- External databases/PACS remain NOT_CONNECTED.
- Database decision record says what to measure and how to select providers; it does not provision them.

Now inspect the repository branch and begin implementation.

## Fuentes primarias que debes consultar antes de cambiar las semánticas
- DICOM PS3.3 Patient/Study/Series/Instance: https://dicom.nema.org/medical/dicom/current/output/html/part03.html
- DICOM PS3.15 privacy/de-identification boundary: https://dicom.nema.org/medical/dicom/2026b/output/html/part15.html
- DICOM PS3.18 DICOMweb: https://dicom.nema.org/medical/dicom/current/output/pdf/part18.pdf
- HL7 FHIR R5 ImagingStudy / ImagingSelection: https://hl7.org/fhir/R5/imagingstudy.html and https://www.hl7.org/fhir/R5/imagingselection.html
- CLAIM 2024: https://pubs.rsna.org/page/ai/claim
- STARD-AI: https://www.nature.com/articles/s41591-025-03953-8
- VinDr-Mammo release and DUA: https://physionet.org/content/vindr-mammo/1.0.0/ and https://physionet.org/content/vindr-mammo/view-dua/1.0.0/
- CBIS-DDSM TCIA: https://wiki.cancerimagingarchive.net/pages/viewpage.action?pageId=133072251
- INbreast original paper: https://pubmed.ncbi.nlm.nih.gov/22078258/
- Mammo-MX v1.0.0: https://zenodo.org/records/17740027
- Optional MLflow Tracking architecture: https://mlflow.org/docs/latest/tracking/
