# OncoPrecision — Plano Maestro de Integración de Plataforma

**Fase:** E0.26 · **Versión:** 0.1.0 · **Uso:** investigación retrospectiva, no dispositivo médico, no uso clínico.  
**Baseline inspeccionado:** rebuild/ci-e025-validation-20261214. **Rama de trabajo:** feat/platform-integration-e026-20261214.

## 1. Decisión de arquitectura

OncoPrecision no debe ser una colección de notebooks ni una cadena única de modelos. Es una plataforma de investigación con dos rutas científicas paralelas, servicios de aseguramiento y un plano de control.

- **Detection Intelligence:** localiza hallazgos. Box, punto y máscara son tareas separadas. Caracterización de lesión es posterior y distinta. Malignidad requiere evidencia histopatológica enlazada por lesión.
- **Tissue & Quantitative Characterization:** anatomía/ROI, composición BCQE, características NVCE y medición MLLE. Densidad BI-RADS, FCM y máscaras tisulares no son referencias intercambiables.
- **Validation & Assurance:** representación DICOM, física/scanner, QC, incertidumbre, cambio de dominio, evaluación y trazabilidad.
- **Experiment Intelligence:** controla protocolos, snapshots, ejecución allowlisted, replicación, artefactos y resultados. No vuelve a implementar detectores o segmentadores.

Los bloques 01–05 son una división de propiedad de ingeniería. El mapa científico detallado sigue siendo MASTER_PIPELINE_AND_PHASES.md. El registro ejecutable es platform_module_registry.json.

## 2. Qué hace cada bloque y por qué existe

| Bloque | Responsabilidad | Entrega | Motivo |
|---|---|---|---|
| 01 Data Intelligence | Inventario de fuentes, release/version, derechos, privacidad, identidad paciente, anotaciones, compatibilidad tarea-fuente y adaptadores específicos. | Dataset snapshot, annotation set, patient linkage, split y eligibility. | Una fuente no se vuelve utilizable porque el archivo se descargue. Su identidad, autorización y referencia deben ser conocidas. |
| 02 Image Intelligence | AIME/DICOM, píxel fuente, representación nativa/derivada, geometría, metadata, scanner profile y QC técnico. | Image contract, representation graph, metadata, provenance y QC report. | La representación y coordenadas condicionan cualquier modelo. Las transformaciones silenciosas destruyen reproducibilidad. |
| 03 Detection Intelligence | Detección/localización por tipo de referencia, candidates y caracterización separada; malignidad solo con vínculo histopatológico. | Detection result, lesion candidate set, FROC y métricas de localización. | Localizar no significa clasificar malignidad; cada tarea tiene referencia y unidad estadística propia. |
| 04 Tissue & Quantitative | ROI/anatomía, BCQE, NVCE y MLLE. | Máscaras anatómicas, composición, feature set, medidas 2D y uncertainty. | Las medidas biológicas requieren definición, unidades, escala, calibración y referencia independiente. |
| 05 Experiment Intelligence | Preregistro, freeze, snapshots, allowlisted runner, ejecución, provenance, artifacts, replication y dossier. | Run manifest, result, artifact manifest, report. | Permite reproducir y comparar métodos sin duplicar su lógica científica. |

Servicios transversales: scanner/física, QC, incertidumbre, evaluación, seguridad y gobernanza. No se ocultan dentro de un modelo.

## 3. Flujo integrado

1. Data Intelligence inventaría la fuente y conserva la identidad de versión, hash, derechos, evidencia de privacidad, relación paciente-examen-imagen, anotaciones y decisión de compatibilidad por tarea.
2. AIME consume solo activos admitidos y genera representaciones fuente verificadas. Los píxeles originales son inmutables.
3. Image QC y Scanner/Physics producen reportes independientes. Un QC PASS indica que las reglas técnicas declaradas pasaron; no indica ausencia de cáncer ni aptitud diagnóstica.
4. Después de la representación común, Detection y Tissue/Quantitative son ramas hermanas. ROI da contexto, pero no puede recortar silenciosamente la búsqueda de lesiones.
5. Uncertainty/QC agrega limitaciones y abstenciones sin mezclar fuzzy membership, score bruto, probabilidad calibrada e incertidumbre metrológica.
6. Evaluation usa la referencia, unidad, matching, métrica y análisis estadístico del protocolo.
7. Experiment Intelligence congela inputs y protocolo, invoca el adapter allowlisted, verifica outputs/hashes y registra resultados.
8. Research Interface muestra imágenes, overlays, métricas y evidencia. Hybrid Deployment permanece futura.

No todos los experimentos recorren cada módulo: el Task Contract declara qué servicios son obligatorios para esa pregunta científica. Phantom/equipment QA es un estudio físico independiente, no entrenamiento de pacientes.

## 4. Contratos comunes y puertos

La familia de contratos interoperables contiene DATASET, IMAGE, TASK, EXPERIMENT y RESULT. Cada contrato identifica versión, IDs opacos, hashes, evidence references, estados y limitaciones. La base del contrato compartido no reemplaza los validators especializados de AIME, DataCatalog, anotaciones, splits o Experiment Registry.

- DATASET: source, version, access/rights, ethics/privacy, patient grouping, inventory hash, annotation set y task eligibility.
- IMAGE: asset hash, SOP/transfer syntax, representation, photometric semantics, dimensions, spacing/orientation, parent derivation y transform chain.
- TASK: task family, target, analysis unit, ontology, missingness/negative policy, reference standard, split policy, endpoints y claim boundary.
- EXPERIMENT: exact dataset/annotation/split, frozen protocol, preprocessing, code/tree, dependency/runtime, seeds, method/config y statistical plan.
- RESULT: run/task/data binding, typed outputs, coordinates, score semantics, reference standard, QC, uncertainty, metric, limitations y artifact hashes.

Las conexiones entre productores y consumidores se registran en platform_module_registry.json. La validación comprueba IDs, rutas del repositorio, tipos de puertos y que el grafo de datos no contenga ciclos. Un grafo válido comprueba estructura, no implementación funcional de cada arista.

## 5. Reglas semánticas no negociables

- Study, Series, SOP Instance, exam/case y patient son entidades distintas. No usar un identificador de estudio como paciente sin un crosswalk aprobado.
- Source pixels no se sobreescriben. Cada derivado lleva parent representation, transform, parámetros, tamaño, semántica e hash.
- Coordenadas canónicas: frame explícito; cualquier conversión source-to-canonical debe declararse y conservarse. Las cajas canónicas XYXY son zero-based y half-open solo después de confirmar la semántica fuente.
- UNKNOWN no es negativo. Positive, known negative y unknown tienen evidencia propia.
- Box, point y pixel mask son distintos.
- BI-RADS density no es pixel tissue segmentation. FCM membership no es probabilidad. Reader annotation no es histopatología.
- Aleatoric, epistemic, calibration error, annotation ambiguity, fuzzy-membership ambiguity y metrological uncertainty no son intercambiables.
- Todo resultado queda ligado a dataset/annotation/split/protocol/model/config/code/runtime/seed y reference standard exactos.
- GitHub contiene software, tests, schemas, protocols y metadatos no identificables; nunca DICOM, PHI, crosswalk, claves, DUA ni weights.
- Malignancy permanece BLOCKED hasta demostrar imagen-lesión-paciente-muestra-histopatología.
- No se permite que Detection dependa de una ROI heurística para excluir zonas del campo completo.

## 6. Fuentes: adaptadores independientes, no una falsa base armonizada

| Fuente | Uso potencial | Límite esencial que el adaptador debe mantener |
|---|---|---|
| VinDr-Mammo | Localización con anotaciones espaciales de lectores, bajo su acceso/DUA. | 5,000 exams y 20,000 imágenes; el identificador disponible study_id identifica el exam, no demuestra por sí mismo agrupación longitudinal paciente. La liberación 1.0.0 tiene split publicado train/test, que debe ser respetado o tratado según protocolo y rights. |
| CBIS-DDSM | Mass/calcification ROI y ciertas tareas sobre subset/pathology auditado. | Es digitized film, no native FFDM. TCIA informa 1,566 participantes aunque los metadatos DICOM muestran 6,671 PatientIDs; requiere participant crosswalk. ROI puede ser localización amplia, no contorno preciso universal. |
| INbreast | FFDM con contornos XML de especialistas después de auditoría. | 115 casos/410 imágenes en la publicación original; el contrato público de licencia no está claramente especificado. Obtener permiso escrito y validar XML, coordenadas y enlaces. |
| Mammo-MX | BI-RADS/reader-density tasks y exploración por dominio tras rights audit. | 3,368 pacientes/13,659 exámenes con BI-RADS y densidad; no convertir estas etiquetas en box lesion, tissue mask o pathology label. |
| Cohorte local expert | Anatomy/tissue masks, adjudication y pathology linkage si se adquieren prospectivamente o bajo autorización. | Dual-reader, adjudication, privacidad, consentimiento/waiver, linked patient/specimen/pathology, exact release. |

Cada source adapter conserva el schema nativo, su provenance y los campos no mapeados. La normalización común crea referencias, no destruye la semántica de origen.

## 7. Persistencia: preparar puertos ahora, conectar bases al final

No crear servicios remotos en E0.26. Definir interfaces y tests de conformidad antes de elegir un proveedor.

| Puerto | Qué guarda | Implementación futura candidata |
|---|---|---|
| Metadata Repository | Dataset, annotation, task eligibility, experiment, run, result, audit metadata. | PostgreSQL después de conocer concurrencia, aislamiento, residencia, backup y retención. |
| Object Store | DICOM, NPY/arrays, masks, overlays, checkpoints y artifacts. | S3-compatible/MinIO institucional con versioning, encryption, retention y checksum verification. |
| Identity Vault | HMAC keys, signing keys y crosswalk autorizado. | Vault/KMS institucional, acceso mínimo y rotación administrada. |
| DICOM Archive Gateway | Search/retrieve/store DICOM. | DICOMweb QIDO-RS/WADO-RS/STOW-RS al PACS/VNA institucional, empezando read-only. |
| Audit/Event Store | Acceso, export, policy decision y run events. | Append-only storage con protección contra modificación. |

FHIR R5 ImagingStudy/ImagingSelection es una capa de interoperabilidad/referencia clínica opcional, no el archivo de píxeles: ImagingStudy referencia DICOM study/series/instances; retrieve del objeto requiere el archivo o WADO-RS. MLflow puede ser un logger/visualizador opcional, pero el ledger y experimento propio del repositorio siguen siendo autoridad hasta una ADR que asigne ownership, idempotency, artifacts y migration. Evitar dos registries maestros.

La selección de proveedor requiere: número de instituciones, estudios/imágenes, concurrencia, GPUs/worker model, residencia, permisos, retention/deletion, RPO/RTO, backups, query patterns, throughput, presupuesto y quién opera PACS. No decidir ahora por moda.

## 8. Integración de ramas/PRs observada

La inspección encontró trabajo separado, no una pila lista para merge:
- PR #15: contratos DATASET/IMAGE/TASK/EXPERIMENT/RESULT y JSON Schema validation.
- PR #18: CBIS-DDSM e INbreast source audit adapters.
- PR #19: E0.23 detection cohort admission.
- PR #14: Image Intelligence / VinDr secure access.
- PR #16 y #10: BCQE/FCM y contratos de tissue characterization.
- PR #13: Experiment Intelligence registry/validation.
- PR #17 y #9: detector y multi-dataset training.
- PR #12: Data Intelligence Foundation, cerrado; revisar el contenido resultante en la rama integrada.

No hacer merges ciegos: PRs tienen bases distintas y varias copias de source profiles/compatibility/adapter registries. Integrar con diff de paths, preservar la única autoridad y actualizar tests byte-parity y cross-module.

## 9. Criterios de aceptación antes de conectar una DB

- [ ] Un registro autoritativo de módulo/estado/propósito/owner.
- [ ] Una familia de contratos con versioning y runtime validators.
- [ ] Tests productor-consumidor para todas las conexiones de ports.
- [ ] Source-adapter conformance fixtures CBIS/INbreast/VinDr/Mammo-MX sin downloads.
- [ ] DICOM/representation/coordinate round-trip and transform tests.
- [ ] Patient leakage tests, split antes de tile/crop/augmentation.
- [ ] Detection y Tissue consumen snapshot común sin preprocessing oculto.
- [ ] Experiment runner usa adapters allowlisted e input snapshot inmutable.
- [ ] Result bundle portable, PHI-minimised, hash-verifiable.
- [ ] All CI green, wheel install, CLI smoke, concurrency tests for local stores.
- [ ] Threat model, data residency, retention, access roles, backup/restore, RPO/RTO and cost decision.
- [ ] ADR aprobada para cada servicio remoto. Hasta entonces todos los storage adapters externos permanecen NOT_CONNECTED.

## 10. Base de estándares e investigación

- DICOM PS3.15 advierte que el uso de Attribute Confidentiality Profiles no garantiza por sí solo desidentificación del Information Object completo; la revisión debe considerar contexto, pixels y riesgo de reidentificación.
- DICOM PS3.18 separa QIDO-RS (search), WADO-RS (retrieve) y STOW-RS (store).
- FHIR R5 ImagingStudy referencia estudios, series e instancias; el recurso no almacena los DICOM. ImagingSelection permite referir instancias, frames y regiones.
- CLAIM 2024 sirve como guía de reporte para investigación AI en imagen. STARD-AI 2025 es complementario cuando la pregunta es diagnostic accuracy. Ninguna checklist demuestra validez científica.
- VinDr-Mammo exige usuario registrado y DUA firmado. CBIS-DDSM es digitized film y exige crosswalk de participante. INbreast necesita aclaración escrita de derechos. Mammo-MX tiene labels BI-RADS/density y no implica pixel mask o lesion annotation.

Referencias primarias: DICOM PS3.15/PS3.18, HL7 FHIR R5 ImagingStudy/ImagingSelection, CLAIM 2024 (RSNA), STARD-AI (Nature Medicine 2025), PhysioNet VinDr-Mammo 1.0.0, TCIA CBIS-DDSM, publicación original INbreast y Zenodo Mammo-MX.

## Storage-port implementation

E0.26 now defines typed interfaces for ObjectStore, MetadataRepository, IdentityVault, DicomArchive and AuditEventSink. A local content-addressed filesystem object store is the first reference implementation. It writes by SHA-256, rejects symlinks and path escape, uses atomic replacement, and verifies size/hash on every read. The metadata/identity/DICOMweb/audit adapters remain interfaces only; the existing experiment registry remains the source of truth for experiment lifecycle. This is not a production database or object-store deployment.


## 11. Referencias primarias verificables

1. DICOM PS3.3, modelo Patient–Study–Series–Instance: https://dicom.nema.org/medical/dicom/current/output/html/part03.html
2. DICOM PS3.15 (2026b), Attribute Confidentiality Profiles y límite de desidentificación: https://dicom.nema.org/medical/dicom/2026b/output/html/part15.html
3. DICOM PS3.18 (2026d), DICOMweb; QIDO-RS, WADO-RS y STOW-RS: https://dicom.nema.org/medical/dicom/current/output/pdf/part18.pdf
4. HL7 FHIR R5 ImagingStudy: https://hl7.org/fhir/R5/imagingstudy.html
5. HL7 FHIR R5 ImagingSelection: https://www.hl7.org/fhir/R5/imagingselection.html
6. CLAIM 2024 update, RSNA: https://pubs.rsna.org/page/ai/claim
7. STARD-AI 2025, Nature Medicine: https://www.nature.com/articles/s41591-025-03953-8
8. VinDr-Mammo 1.0.0, PhysioNet: https://physionet.org/content/vindr-mammo/1.0.0/ and its DUA: https://physionet.org/content/vindr-mammo/view-dua/1.0.0/
9. CBIS-DDSM, TCIA: https://wiki.cancerimagingarchive.net/pages/viewpage.action?pageId=133072251
10. INbreast original publication, PubMed: https://pubmed.ncbi.nlm.nih.gov/22078258/
11. Mammo-MX v1.0.0, Zenodo: https://zenodo.org/records/17740027
12. MLflow Tracking architecture (reference for optional future telemetry, not authority replacement): https://mlflow.org/docs/latest/tracking/

### Interpretación y decisiones

- DICOM PS3.15 explica que los perfiles de confidencialidad sobre atributos no garantizan que el Information Object completo esté desidentificado. La evaluación de riesgo debe incluir contexto de uso y datos de píxel, por lo que el pipeline requiere revisión de imágenes además de headers.
- El modelo de información DICOM separa Patient, Study, Series e Instance. En una fuente distribuida, un identificador de Study no puede asumirse como una identidad longitudinal de paciente sin evidencia/crosswalk.
- VinDr-Mammo tiene 5,000 exámenes/20,000 imágenes en su release 1.0.0; PhysioNet requiere usuario registrado y DUA firmado. El dataset publica un study_id por examen, por lo que la partición longitudinal no puede suponerse a partir de ese campo.
- TCIA describe CBIS-DDSM como 1,566 participantes pero 6,671 PatientIDs DICOM. El participant crosswalk es requisito de agrupación; además los ROI de CBIS no deben reinterpretarse universalmente como máscaras de contorno preciso.
- La publicación original de INbreast comunica 115 casos/410 imágenes y contornos XML de especialistas. Esto respalda la existencia de annotations; no sustituye una revisión de condiciones de reutilización.
- Mammo-MX describe 3,368 pacientes y 13,659 exámenes con categorías BI-RADS y densidad. Esos labels sirven para preguntas compatibles de concordancia con lectores; no proporcionan por sí mismos box de lesión, máscaras de tejido o histopatología.
- DICOMweb define búsqueda, recuperación y almacenamiento como transacciones separadas. FHIR ImagingStudy e ImagingSelection ofrecen referencias/interoperabilidad de estudios, instancias, frames y regiones; ImagingStudy no almacena el DICOM.
- CLAIM 2024 y STARD-AI orientan el reporte transparente de estudios de IA/precisión diagnóstica; cumplir sus checklists mejora transparencia, pero no valida por sí solo el modelo.
- MLflow separa metadatos de run/backend y artifacts binarios. OncoPrecision ya tiene un Experiment Registry propio: solo considerar MLflow después de decidir explícitamente qué sistema es authority, o usarlo como telemetría subordinada.
