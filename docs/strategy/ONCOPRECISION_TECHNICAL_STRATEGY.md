# OncoPrecision — estrategia científica, técnica y de producto

**Decisiones aprobadas por el fundador**
- Tesis: detección/localización de hallazgos y clasificación de malignidad (dos tareas relacionadas, con referencias distintas).
- Mercado: México como primer entorno de colaboración y validación; arquitectura preparada para expansión internacional.
- Despliegue: híbrido, con inferencia local en la institución y plano central de gestión sin exportar PHI por defecto.
- Producto: plataforma de investigación y aseguramiento de IA mamográfica; no es dispositivo médico y no se autoriza uso clínico por este documento.

**Estado del documento:** estrategia aprobada; implementación condicionada a los gates de recuperación y validación registrados en `docs/STATE.md`.

## 1. Tesis y producto

OncoPrecision se desarrollará como una plataforma de inteligencia mamográfica con dos motores sobre infraestructura compartida:

1. **Detection Intelligence:** localización de hallazgos mamográficos sospechosos y, como segunda tarea supervisada, estimación de malignidad cuando exista una referencia histopatológica verificable.
2. **Validation & Assurance Intelligence:** caracterización de adquisición, integridad DICOM, control de segmentación anatómica, incertidumbre, detección de cambios de dominio, trazabilidad y evaluación independiente del desempeño.

La tesis aborda ambas tareas, pero no las mezcla en una sola etiqueta. La detección/localización se evalúa contra anotaciones espaciales de hallazgos; la clasificación de malignidad se evalúa contra resultados patológicos vinculados de forma válida a la lesión/paciente. BI-RADS no sustituye histopatología y la ausencia de una caja anotada no constituye automáticamente una etiqueta negativa.

## 2. Preguntas científicas

**Q1 — Detección:** ¿qué tan bien localiza el sistema hallazgos anotados en mamografías no vistas, medido por sensibilidad por lesión y FROC?

**Q2 — Malignidad:** cuando existe histopatología vinculada, ¿qué capacidad tiene el clasificador para discriminar lesiones benignas y malignas, y qué calibración presenta?

**Q3 — Generalización:** ¿qué cambios de desempeño aparecen entre fabricantes, modelos, centros, proyecciones, representaciones y densidades?

**Q4 — Integridad anatómica:** ¿con qué frecuencia la ROI excluye anatomía o regiones anotadas con hallazgos, y cómo se detecta ese error?

**Q5 — Assurance:** ¿pueden los controles de calidad, incertidumbre y abstención identificar una proporción útil de entradas/resultados no confiables sin crear una carga de revisión inaceptable?

**Hipótesis primaria:** una arquitectura acquisition-aware con análisis anatómico y de lesiones desacoplados, más supervisión QC explícita, puede mejorar la robustez y reducir fallos silenciosos frente a un pipeline de referencia. La hipótesis queda por probar; no se presume el resultado.

## 3. Principios no negociables

- La unidad de partición es la paciente; todas sus imágenes, vistas, estudios y lesiones vinculadas permanecen en una sola partición.
- Congelar el test externo y sus hashes antes de comparar modelos.
- No entrenar, ajustar umbrales ni seleccionar modelos usando el test.
- Diferenciar etiquetas radiológicas, anotaciones espaciales, resultados patológicos y variables técnicas.
- Conservar imagen DICOM original y registrar cada transformación derivada.
- No utilizar un único umbral de intensidad como identidad universal de tejido.
- No permitir que una ROI sea el único filtro de la ruta de detección; mantener análisis de campo completo o un mecanismo independiente de recuperación.
- No convertir falta de datos, falta de anotación o abstención en resultado negativo.
- No usar resultados sintéticos como evidencia de rendimiento clínico.
- No afirmar sensibilidad, especificidad, calibración o validez clínica sin evaluación real y reproducible.

## 4. Arquitectura objetivo

### 4.1 Acquisition & Data Integrity
AIME se conserva como baseline de ingesta. Centralizará lectura/decodificación DICOM, validación de metadatos, control de PixelData, hashes, anonimización/seudonimización, procedencia y registro de transformaciones. Debe resolver los defectos D4 y D7 del baseline antes de declararse estable.

### 4.2 Image & Domain Intelligence
Construirá un perfil por imagen/examen con metadatos disponibles y características calculadas: fabricante/modelo/proyección, BitsStored, PixelSpacing, ImageType, distribución de intensidades, clipping, ruido y artefactos. Los metadatos faltantes se registran como desconocidos, nunca se imputan como hechos. Elegirá únicamente perfiles de preprocesamiento versionados y validados. Se prioriza domain generalization; domain adaptation será controlada y evaluada por separado.

### 4.3 Anatomical Intelligence
Conserva ROI y BCQE. Mantendrá baselines clásicos (umbralización/morfología/FCM), un baseline supervisado (nnU-Net o U-Net con MONAI) y una variante híbrida. Separará:
- máscara de píxeles válidos;
- máscara de mama completa;
- segmentación de composición adiposa/fibroglandular/indeterminada;
- candidatos o máscaras de lesiones.

FCM es agrupamiento no supervisado; sus memberships no son probabilidades ni nombres histológicos. La correspondencia de clusters se valida con referencias anotadas. Evaluación ROI: Dice, IoU, HD95/medidas de contorno, cobertura posterior/periférica y análisis de errores por proyección.

### 4.4 Detection Intelligence
Desarrollará primero un detector de candidatos/localización sobre imagen de campo completo o mosaicos multiescala, sin depender exclusivamente de la ROI. Baseline reproducible: un detector de objetos (Faster R-CNN o RetinaNet) seleccionado tras benchmark pequeño y preregistrado; no se entrenarán múltiples familias sin una razón experimental. Después podrá incorporarse contexto de cuatro vistas (R-CC, L-CC, R-MLO, L-MLO) como fase posterior. Cada candidato conservará coordenadas, vista, escala y trazabilidad.

La clasificación de malignidad será un segundo problema supervisado. Solo se habilitará en el subconjunto con diagnóstico patológico vinculado y criterios de correspondencia documentados. Las etiquetas BI-RADS pueden analizarse como tarea radiológica separada, no como sinónimo automático de malignidad histológica.

### 4.5 Uncertainty & Integrity Engine
Combinará calibración, ensembles/desacuerdo, incertidumbre de segmentación, detección OOD y evaluación de estabilidad bajo perturbaciones técnicamente admisibles. Separará incertidumbre de datos, incertidumbre del modelo y ambigüedad/referencia. Ningún score de confianza garantiza ausencia de lesión.

### 4.6 QC Orchestrator
Supervisor transversal basado en contratos/eventos, no un bucle que reejecuta todos los modelos continuamente. Cada etapa entrega resultado, versión, parámetros, métricas de calidad, warnings y procedencia. Reglas deterministas para integridad técnica; modelos auxiliares para OOD/incertidumbre; reglas versionadas por tarea/dominio. Estados: PASS, WARNING, REVIEW_REQUIRED, ABSTAIN. Un candidato detectado fuera de ROI no se descarta: genera evento de discrepancia y revisión de ROI.

### 4.7 Deployment & Research Interface
Visor/reporte para investigación, API y adaptadores DICOM/PACS en una fase posterior. La interfaz mostrará hallazgos como resultados de investigación, no diagnósticos, mientras no exista autorización regulatoria y validación clínica aplicable.

## 5. Estrategia de datos y referencia

### Fuentes y función prevista

| Fuente | Uso previsto | Limitación/gate |
|---|---|---|
| Mammo-MX (Zenodo 17740027) | Caracterización del dominio mexicano, DICOM y metadatos; estudio de densidad/BI-RADS según diccionario | La adquisición B0 + Metadata del repositorio aún no se ha ejecutado. Verificar la semántica de B0, la llave paciente y el contenido de anotaciones; B0 no debe tratarse como benignidad. |
| VinDr-Mammo | Detección/localización con anotaciones radiológicas espaciales; análisis de BI-RADS/densidad | Verificar condiciones de acceso/licencia, unidad paciente, diccionario y procedencia; etiquetas radiológicas no equivalen a patología. |
| CBIS-DDSM | Cohorte complementaria para lesiones y tareas con referencia patológica cuando el enlace caso-lesión esté disponible | Película digitalizada, distribución distinta de FFDM; no mezclar sin armonización/evaluación de dominio. |
| INbreast / EMBED | Evaluación complementaria o expansión | Acceso, permisos, etiquetas y linkage deben verificarse antes de incorporar. |

Crear un **Dataset Manifest** sin PHI: fuente/versión/licencia, hashes, conteos, campos disponibles, reglas de inclusión, unidad paciente validada, distribución de fabricante/proyección y estado de anotaciones. Datos, DICOM y CSV con información sensible permanecen fuera de Git y de logs/artefactos públicos.

Las fuentes no se fusionan por conveniencia. Mantener cohortes y procedencias identificables y reportar resultados separados. Una evaluación mexicana externa requiere datos autorizados de una institución mexicana; Mammo-MX público no sustituye una validación institucional independiente.

## 6. Diseño de entrenamiento y evaluación

### Detección/localización
- Referencia espacial: cajas o máscaras adjudicadas por lectores expertos.
- Métricas primarias: sensibilidad por lesión y FROC (sensibilidad frente a falsos positivos por imagen).
- Secundarias: AP/mAP, sensibilidad por paciente, análisis por tipo de hallazgo y proyección.
- Los candidatos no anotados se revisan como no etiquetados/desconocidos, salvo que exista referencia negativa explícita.

### Clasificación de malignidad
- Cohorte separada con benignidad/malignidad histopatológica y linkage verificable.
- Métricas: AUROC, AUPRC cuando el desbalance lo requiera, sensibilidad a especificidad predefinida, especificidad, Brier score, curvas de calibración e intervalos de confianza.
- No tratar BI-RADS 4/5 como confirmación histopatológica.
- Reportar prevalencia y espectro de casos; PPV/NPV dependen de prevalencia.

### ROI/composición
- Dice, IoU, HD95, sensibilidad/precisión por píxel, cobertura de lesiones por ROI y análisis de borde posterior/periferia.
- No usar Dice global como única garantía de que no se omitieron lesiones.

### Generalización y estadística
- Split agrupado por paciente antes de cualquier augmentación o extracción de parches.
- Congelar test y evaluación externa; test no se utiliza para selección.
- Al menos cinco semillas cuando haya entrenamiento autorizado y recursos suficientes.
- Bootstrap agrupado por paciente para intervalos de confianza.
- Reportar desempeño por centro, fabricante/modelo, proyección, tipo de imagen y densidad, cuidando tamaños pequeños y multiplicidad.
- Evaluación de riesgo-cobertura para abstención; reportar tanto riesgo de los casos aceptados como porcentaje de casos revisados/abstencionistas.
- Preregistrar pregunta, cohorte, endpoint primario, regla de aceptación, análisis y hashes antes de acceder a resultados de test.

## 7. Despliegue híbrido para México y expansión internacional

**Plano local (hospital/centro):**
- DICOM/PACS permanece en la red institucional.
- Inference service local; sin envío automático de imágenes/PHI a la nube.
- Cifrado en tránsito y reposo, RBAC, auditoría, retención y borrado controlados.
- Procesamiento asíncrono y fallos seguros; la indisponibilidad de OncoPrecision no bloquea el flujo clínico existente.
- Registro de versiones/configuraciones.

**Plano central opcional:**
- Gestión de licencias, versiones de software, políticas QC y telemetría agregada no identificable.
- No recopilar PHI ni imágenes por defecto.
- Actualizaciones firmadas, verificables y con rollback.
- Federación de métricas solo con autorización y gobernanza.

**Integración futura:** DICOM/DICOMweb y PACS primero; estándares clínicos adicionales solo cuando un caso de uso lo exija. El despliegue clínico está condicionado a análisis regulatorio, gestión de riesgos, sistema de calidad, ciberseguridad, evidencia y autorización pertinente en México y en cada mercado de destino.

## 8. Plan de ejecución por gates

### S0 — Recuperación y preservación (actual)
G0 está **INCOMPLETE**, aunque la CI de S0 pasó. Pendiente: cuarentena persistente local, bundle Git verificado en almacenamiento externo, pruebas legacy solo en sandbox real sin red/Drive y tag G0. No ejecutar el notebook en el host.

### S1 — Core reproducible
Solo después de G0:
1. Extraer y comparar estáticamente el paquete 0.1.3 y módulos AIME/BCQE.
2. Resolver D2: decoder gate no puede declarar PASS cuando existen fallos.
3. Resolver D3: versión única y coherente en pyproject/paquete.
4. Resolver D4: un lector DICOM central con pruebas adversariales.
5. Resolver D6: conservar matriz nativa y registrar escalas/PixelSpacing por operación.
6. Resolver D7: rechazo multiframe/DBT coherente en todas las rutas hasta que exista soporte explícito.
7. Ejecutar golden tests y equivalencia del legado en sandbox.
8. Crear instalación limpia reproducible, CI y API estable.
No reemplazar funciones legacy sin pruebas de equivalencia.

### S2 — Integridad de datos y cohortes
Ejecutar adquisición B0 + Metadata tras revisar destino/espacio y consentir la descarga. Verificar hashes, DICOM headers/PixelData, diccionario y llave de paciente. Incorporar VinDr/CBIS únicamente después de verificar acceso/licencia y protocolos. Datos nunca se commitean.

### S3 — Benchmark y evaluación congelada
Construir manifests, anotaciones, splits agrupados por paciente, cohortes de validación y test externo. Preregistrar endpoints y congelar hashes.

### S4 — Modelos y Assurance
Después de S1–S3, iniciar entrenamiento autorizado; baselines, detector, clasificador con patología, ROI, domain generalization y QC. Reportar incertidumbre y abstención.

### S5 — Demo de investigación v0.1
DICOM desidentificado → caracterización → ROI → detección/candidatos → clasificación solo si hay etiqueta patológica disponible → QC → reporte reproducible. La demo debe exhibir casos aceptados, revisados y abstencionistas, y mostrar limitaciones. No uso clínico.

### S6 — Piloto institucional/regulatorio
Solo tras colaboración institucional, protocolo aprobado, evaluación independiente, gestión de riesgos, seguridad, regulación y autorizaciones aplicables.

## 9. Primera demo: Definition of Done

- Instalación reproducible desde un checkout limpio.
- Ingesta DICOM validada; formatos no soportados se rechazan explícitamente.
- Manifiesto de adquisición y transformaciones.
- ROI visible y controles geométricos/anatómicos.
- Detector de candidatos con localización y score no presentado como probabilidad calibrada salvo calibración demostrada.
- Clasificador de malignidad ejecutable únicamente para una cohorte con referencia histopatológica válida.
- QC transversal con PASS/WARNING/REVIEW_REQUIRED/ABSTAIN.
- Ruta de campo completo independiente del recorte ROI.
- Reporte que incluya versiones, métricas, limitaciones y procedencia.
- Tests unitarios/integración/golden y evaluación offline reproducible.
- Datos y artefactos sensibles fuera del repositorio.

## 10. Riesgos principales y mitigación

| Riesgo | Mitigación |
|---|---|
| Fuga de paciente | Split agrupado y comprobaciones automatizadas |
| BI-RADS usado como patología | Esquemas de etiquetas separados y validación del linkage |
| ROI omite lesión | Detector de campo completo y métrica de cobertura ROI-lesión |
| Domain shift | Test por fabricante/centro y OOD |
| Transformación destruye hallazgo | Imagen original preservada y pruebas de preservación |
| Labels incompletas | Zona desconocida; no inferir negativos |
| Dataset local no representativo | Colaboración institucional mexicana independiente |
| Scope demasiado amplio | Tesis con endpoints separados y fases de cuatro vistas |
| Riesgo regulatorio/privacidad | Uso research-only, control local y análisis regulatorio temprano |

## 11. Política de releases y evidencia

Cada modelo y pipeline tendrá versión, commit, configuración, hashes de pesos, datos, splits, seed, entorno, métricas y limitaciones. Nunca se etiquetará como "clínicamente validado" por superar pruebas internas. Las afirmaciones se clasificarán como evidencia de ingeniería, interna, externa o prospectiva.

**Decisión final:** OncoPrecision persigue dos motores comerciales —Detection Intelligence y Validation & Assurance— con un plano común de datos y despliegue híbrido. La tesis estudia detección/localización y malignidad como tareas separadas. México es el primer entorno de colaboración y validación; la arquitectura se diseña para expansión global.
