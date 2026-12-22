# Informe de implementación — OncoPrecision Lab, capa de integración de datasets

Formato de salida de la directiva. Cada estado se apoya en evidencia observable; lo que no se ejecutó se dice explícitamente.
Referencia de commit Git: **ninguna** (el entorno no tenía repositorio; no se creó ningún commit).

## Resumen de estados

| Fase | Estado | Evidencia principal |
|---|---|---|
| 0 — Inspección del repositorio | **BLOCKED** | No hubo acceso a tu repo. Se entrega `scripts/phase0_inventory.py` (probado en un repo sintético) para ejecutarlo tú |
| 1 — Contratos | **COMPLETED** (como propuesta) | 16 clases de contrato con 196 campos documentados; `docs/CONTRACTS.md` generado; prueba que falla si un campo no tiene especificación |
| 2 — Pruebas de contrato | **COMPLETED** | 25 pruebas de contrato; las nuevas condiciones de fallo se detectan (ver mutación) |
| 3 — Adaptadores | **PARTIALLY COMPLETED** | 5 adaptadores probados con fixtures sintéticos; **ninguno contra datos reales** |
| 4 — Validación de dominio | **COMPLETED** (sobre sintéticos) | 13 comprobaciones con evidencia estructurada; 28 pruebas con fallos inyectados |
| 5 — Motor de compatibilidad | **COMPLETED** | Reglas, matriz, `ExecutionGuard` con 16 restricciones ejecutables; 29 pruebas |
| 6 — Integración de pipelines | **PARTIALLY COMPLETED** | Puertos y 3 pipelines probados con **dobles de prueba**, no con tus motores reales |
| 7 — Reproducibilidad | **COMPLETED** (herramientas) | Manifiesto congelado, auditoría de reproducibilidad y de fuga; no se ejecutó sobre experimentos reales |
| 8 — Regresión y revisión independiente | **PARTIALLY COMPLETED** | Pruebas unitarias, contrato, adaptador, integración, fuga, recuperación de almacenamiento, privacidad y e2e sobre sintéticos. **Regresión contra tus 106 pruebas existentes: no ejecutable aquí** |

## REPOSITORY FINDINGS
Ninguno observado: no se inspeccionó tu repositorio. Las afirmaciones del documento de estrategia sobre el estado del repo (106 pruebas
existentes, demo sintético, 20 DICOM de 8 estudios en Mammo-MX B0, puertos `DetectorPort`/`ExternalSegmenterPort`) quedan como **UNKNOWN**; los
nombres de puertos se usaron como propuesta (`PROPOSED`), no como capacidad existente.

## IMPLEMENTED CHANGES
Todo lo siguiente es nuevo (no se modificó ningún archivo existente): 60 módulos de paquete + `cli.py` (4 776 líneas), 10 módulos de prueba más
ayudantes (1 689 líneas), 5 perfiles JSON, 3 scripts, README, ARCHITECTURE, CONTRACTS (generado), INTEGRATION_GUIDE, 4 ADR, plantilla de CI.
Contratos introducidos: `DatasetSourceProfile`, `DatasetManifest`, `PatientRecord`, `StudyRecord`, `BreastRecord`, `AcquisitionRecord`, `ImageRecord`,
`AnnotationRecord`, `LabelAssertion`, `PathologyRecord`, `PathologyLinkage`, `EvidenceRecord`, `CompatibilityDecision`, `ExperimentManifest` (+ `DatasetSnapshot`, `ExecutionRequest`).

## REUSED COMPONENTS
Ninguno: no se conocen tus componentes. `integration/ports.py` define cómo se reutilizarán (envoltorios `EnginePort`), sin duplicar motores.
Dependencias nuevas: **ninguna** en runtime (verificado: cero imports de terceros); `pytest` solo en desarrollo.

## TEST EXECUTION (comandos ejecutados y resultados reales)
| Comando | Resultado |
|---|---|
| `python -m pytest -q` (copia limpia) | **151 passed** en 0,80 s (Python 3.12.3) |
| por área: contratos / adaptadores / validación / compatibilidad / experimentos / almacenamiento / privacidad / e2e / docs | 25 / 19 / 28 / 29 / 13 / 5 / 5 / 10 / 17 |
| `python scripts/mutation_smoke.py` | **14/14 mutantes detectados** |
| `python -m oncoprecision_lab.cli ingest ...` sobre VinDr sintético | evidencia y matriz generadas; release no registrado ⇒ todo `BLOCK` |

**Fallos encontrados y resueltos durante el desarrollo** (no se ocultan):
- 2 pruebas mal planteadas (datos del hash perceptual; tupla vs lista) → se corrigieron las pruebas, no el código.
- El motor devolvía BLOCK para INbreast porque ninguna imagen tenía ruta de archivo → comportamiento correcto; se añadió `image_path_template` (sin adivinar rutas).
- `DOMAIN_STRATIFICATION_REQUIRED` se imponía a etapas de entrenamiento → **defecto real del guardián**, corregido (solo aplica a solicitudes que evalúan).
- La auditoría exigía protocolo de evaluación a experimentos que no evalúan → defecto real, corregido (solo si hay tareas de evaluación).
- La primera pasada de mutación dejó **2 supervivientes** (razón de fallo imprecisa; detección enmascarada por un aviso del adaptador) → se añadieron 2 pruebas; segunda pasada 14/14.

No ejecutado: Python 3.10/3.11 (solo 3.12 disponible; `requires-python>=3.10`), el workflow de CI (es plantilla), `pip install -e .`.

## SCIENTIFIC INTEGRITY ASSESSMENT
Codificado y probado: ausencia de anotación ≠ negativo (5 estados); BI-RADS ≠ histopatología; patología de paciente ≠ de lesión; espaciado desconocido ⇒ sin mm;
película digitalizada ≠ FFDM nativo; splits por paciente (y rechazo de generarlos sin identidad real); test fuera de optimización; Línea III solo con vínculo auditado;
tres líneas sin mezclar; procedencia y hashes preservados; estados `UNKNOWN` nunca reemplazados por valores por defecto.
**Límites:** (1) los fixtures son sintéticos: demuestran comportamiento del software, no rendimiento científico ni integración con datos reales; (2) los nombres de
columnas/XML de los cinco adaptadores son **supuestos** (`SCHEMA_ASSUMPTION`), incluidos los de VinDr y las reglas BI-RADS 1/2/3-5 de localización, que debes confirmar en la documentación de la release;
(3) los metadatos de los perfiles (2.º documento) están marcados `claims_origin: NOT verified`; (4) las comprobaciones de tipo de adquisición son *declaradas*, no derivadas de DICOM; (5) ningún motor científico se ejecutó.

## SECURITY AND PRIVACY ASSESSMENT
Los registros canónicos solo llevan identificadores seudónimos, códigos de institución y rutas relativas; se rechazan rutas absolutas/`..` en procedencia, imágenes, máscaras y manifiestos;
el adaptador descarta rutas absolutas del origen con un aviso. Pruebas: sin rutas absolutas, correos ni campos de identificación directa en snapshot, manifiestos y evidencia.
No cubierto: anonimización de píxeles/DICOM, control de acceso, cifrado en reposo, cumplimiento normativo.

## REMAINING WORK
1. Ejecutar Fase 0 en tu repo y reconciliar (colisiones de nombres, utilidades equivalentes, estilo).
2. Verificar cada adaptador con la release real (`inspect-columns`) y registrar el release solo después.
3. Escribir los `EnginePort` reales y repetir la regresión con tus 106 pruebas.
4. Lectura de DICOM (tipo de adquisición, espaciado, conformidad) para convertir declaraciones en evidencia.
5. Hash perceptual sobre píxeles reales; descarga por bloques de Mammo-MX con `BoundedImageCache`.
6. Auditoría del vínculo paciente–mama–biopsia en CMMD/CBIS-DDSM.

## NEXT PHASE
Fase 0 real (`scripts/phase0_inventory.py --run-tests`) y, después, primera rebanada: Mammo-MX → caracterización; segunda: VinDr → baseline de detección.
Ningún pathway debe considerarse operativo mientras el motor de compatibilidad siga devolviendo BLOCK para él con tus datos reales.
