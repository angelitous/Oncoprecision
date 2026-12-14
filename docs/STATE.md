# ONCOCORE — STATE

**Repositorio:** angelitous/Oncoprecision  
**Rama de trabajo:** feat/image-intelligence-validation (derivada de sprint/S0; no mergeada)  
**Main de referencia:** 6f6d5ea23a8f8b743bd290093bdd06d3be37287f  
**Producto:** PROTOTIPO DE INVESTIGACIÓN — NO ES DISPOSITIVO MÉDICO — NO PARA USO CLÍNICO.

## 1. Estado de gates

| Gate | Estado | Evidencia | Criterio pendiente |
|---|---|---|---|
| G0 — activo sellado | INCOMPLETE | CI PR #87 (run 46571675446) y push #86 (run 46571669436) PASS sobre commit 5c58182; lectura de notebook desde blob Git `HEAD`, regresión LF→CRLF probada, G0 tests 7/7, Mammo-MX 7/7, SHA-256 496e22a7…ac1ca52, módulos ZIP Python 52/52 y sin datos de investigación en Git | Cuarentena persistente local, bundle Git externo verificado, suite heredada en sandbox real sin red/Drive y tag G0 |
| G1 — núcleo reproducible | BLOCKED | No existe todavía paquete fuente reproducible ni CI heredada validada | Cerrar G0; después D1–D4, D6–D7, golden tests, versión única e instalación limpia |
| G2 — integridad de datos | NOT STARTED | El conector Mammo-MX está escrito, pero la adquisición no se ha ejecutado | Adquirir, verificar hashes/licencia/procedencia y validar DICOM |
| G3 — independencia por paciente | NOT STARTED | No hay llave de paciente validada | Definir/verificar llave; particiones por paciente |
| G4 — test sellado | NOT STARTED | No existe test externo sellado | Separación, permisos, hash y control de acceso |
| G5 — harness y baselines | NOT STARTED | No hay harness de evaluación preregistrado | Métricas, umbrales, baseline fuerte y análisis agrupado por paciente |
| G6 — procedencia de modelos | NOT STARTED | No hay registro de modelos/splits/configuración | Contratos de artefactos, hashes y trazabilidad completa |
| G7 — autorización de entrenamiento | BLOCKED | No existe autorización escrita del usuario en esta conversación | G1–G6 completos, hipótesis y métricas preregistradas y autorización expresa |
| G8 — modelo confiable | BLOCKED | No autorizado/iniciado | G7, al menos cinco semillas, calibración, robustez, abstención y reproducción independiente |
| G9 — validación externa/regulatoria | BLOCKED | No iniciada | Evidencia externa, regulación aplicable y protocolo prospectivo |

## 2. Backlog heredado

| ID | Estado | Hallazgo | Acción |
|---|---|---|---|
| D1 — fuentes embebidas | VERIFIED_STATIC; aceptación INCOMPLETE | 11 entradas Python embebidas (10 no vacías y un __init__.py vacío) y 5 inclusiones ZIP (4 archivos únicos) inventariados | Sellado estático y cuarentena con scripts/close_g0.py; después migración versionada en G1 |
| D2 — decoder gate | FAIL | El reporte asigna decoder_gate: PASS aunque existan fallos registrados | Corregir lógica y añadir inyección de fallo que exija FAIL/INCOMPLETE |
| D3 — versión | FAIL | El paquete MVP 0.1.3 declara __version__ = "0.1.2" | Fuente única en pyproject.toml y prueba |
| D4 — lector DICOM | FAIL | Reconocimiento DICOM divergente entre rutas BCQE/AIME/MVP | Lector central y pruebas con preámbulo, sin extensión, sin preámbulo y corrupto |
| D5 — tests | INCOMPLETE | Existen tests sintéticos; no hay ejecución heredada confirmada | Ejecutar suites en sandbox aislado y añadir fixtures DICOM desidentificados |
| D6 — resolución nativa | FAIL | Se conserva el original, pero el pipeline de análisis reduce hasta 1,100 px y no mantiene ruta nativa equivalente | Preservar matriz nativa; declarar escala y PixelSpacing por operación |
| D7 — multiframe/DBT | PARTIAL PASS | Una ruta rechaza NumberOfFrames != 1; cobertura transversal incompleta | Rechazo explícito probado en todas las rutas |

## 3. Estado de la rama S0

Implementado en sprint/S0:

- Inventario estático del único archivo de main, SHA-256 y manifiesto de módulos/ZIP.
- scripts/close_g0.py: parser léxico de tokens y ast.literal_eval solo del diccionario EMBEDDED_FILES; sin exec/import del código recuperado; verifica hash del notebook, 11 entradas Python, 5 inclusiones ZIP/4 únicos y cada miembro; parsea sintaxis de 52 módulos Python de los ZIP; escribe cuarentena fuera del checkout y manifiesto local.
- `scripts/close_g0.py --source-from-git`: obtiene el notebook canónico desde `git cat-file blob HEAD:<ruta>`, verifica tamaño/SHA-256 antes de extraer y no depende de los finales de línea del worktree de Windows. `scripts/Close-G0.bat` ya usa esta opción.
- `.gitattributes` marca `oncoprecision_arp_aime_colab_v0_2.py` como `-text`; el lanzador CMD ejecuta `git -c core.autocrlf=false -c core.eol=lf checkout-index --force` antes de que Python compare el SHA-256 local contra el manifiesto. No requiere PowerShell ni alterar la política de ejecución.
- tests/test_g0_sealing.py: pruebas para extracción, integridad, traversal, destino dentro del repo y prevención de sobrescritura.
- .github/workflows/s0-integrity.yml: ejecuta pruebas estándar offline y vuelve a extraer/verificar los blobs en un runner efímero; no ejecuta código heredado ni descarga Mammo-MX.
- scripts/Close-G0.bat: lanzador Windows basado únicamente en CMD, Git y Python; no usa PowerShell ni ExecutionPolicy Bypass. Retira el antiguo scripts/Close-G0.ps1 tras la alerta heurística IDP.Generic; permite únicamente su ausencia local por cuarentena para que el pull retire el archivo del checkout. El workflow conserva artefacto temporal de cuarentena 14 días.
- Cliente de adquisición Mammo-MX y sus pruebas offline; todavía no ejecutados contra Zenodo.

**No confundir:** la validación efímera de CI no equivale a cuarentena física persistente, backup offline independiente ni ejecución de las pruebas históricas. No se declara G0 PASS.

## 4. Datos y privacidad

- El conector Mammo-MX se limita a B0.zip y Metadata.csv del record 17740027; valida identidad del record, DOI, licencia y MD5 publicado; calcula SHA-256 local.
- Los datos y sus derivados permanecen fuera de Git. El workflow rechaza DICOM, B0.zip y Metadata.csv versionados.
- El resumen/manifiesto local no debe incluir ImageID, edad, rutas absolutas del usuario ni filas del CSV.
- La adquisición no se ha ejecutado en esta sesión. No se afirma que el dataset exista localmente ni que sus checksums locales hayan pasado.

## 5. Afirmaciones permitidas

- VERIFIED_DIRECT: el repositorio conectado tiene main como rama por defecto y el commit de referencia indicado arriba.
- VERIFIED_STATIC: el archivo original contiene los módulos y paquetes embebidos, así como los defectos D2/D3/D4/D6 y el rechazo parcial D7.
- VERIFIED_STATIC: el código de sellado y sus pruebas están añadidos a sprint/S0; la ejecución del workflow debe verificarse antes de atribuir PASS.
- UNVERIFIED: ejecución end-to-end, métricas de segmentación, precisión, sensibilidad, generalización, calibración, robustez o valor clínico.
- No existe evidencia E1, E2 o E3.
- No se permite afirmar uso clínico ni rendimiento clínico.

## 6. Bloqueos y próxima secuencia

1. CI S0 verificada: PR #87 (run 46571675446) y push #86 (run 46571669436) PASS. La prueba `test_git_blob_source_ignores_windows_worktree_line_endings` confirma que `git cat-file blob HEAD:<ruta>` devuelve bytes canónicos aunque el worktree se convierta de LF a CRLF. El job ejecutó 7/7 pruebas G0, 7/7 del conector Mammo-MX, STATIC_EXTRACTION_PASS, SHA-256 496e22a7683c36bac10d4a7cf369594dc377c8116d9331c487c342e59ac1ca52, sintaxis 52/52 y ausencia de datos en Git. OFFLINE_BACKUP sigue INCOMPLETE y LEGACY_SANDBOX NOT_RUN.
2. Ejecutar scripts/Close-G0.bat en el equipo local para materializar cuarentena persistente.
3. Crear bundle Git y verificarlo en un disco externo/almacenamiento independiente mediante --backup-root.
4. Ejecutar la suite heredada solo dentro de un sandbox real, sin red ni acceso a Drive; nunca ejecutar el notebook original en el host.
5. Crear y verificar el tag G0 cuando estén cumplidas las condiciones anteriores.
6. Abrir S1 para D2–D4, D6–D7 y golden tests.

La acción manual se solicitará únicamente cuando haga falta el equipo local, un sandbox o un almacenamiento físico al que esta sesión no tiene acceso.

## 7. Reglas invariables

- No escribir en main, no force-push y no hacer merge por el usuario.
- Commits atómicos en sprint/Sx; PR para revisión.
- Nunca declarar PASS por omisión.
- Nada de código heredado se ejecuta durante la extracción estática.
- No entrenar, afinar ni generar datos sintéticos para entrenamiento hasta completar G1–G6 y obtener autorización escrita expresa en esta conversación (G7).
- El análisis debe usar paciente como unidad; si la llave no puede validarse, declarar unidad examen.
- Pre-registrar hipótesis, métrica primaria, umbrales, regla de aceptación y hashes antes de calcular métricas.
- El notebook sigue siendo interfaz de investigación; la arquitectura fuente futura vive en src/oncoprecision/.


## 8. Módulo 2 — Image Intelligence & Validation

**Estado:** IMPLEMENTACIÓN CANDIDATA; CI del código en commit `39bc6489a67d83f092de14782bf55d16af047b0b` PASS (compileall, Ruff y 15/15 tests). **No es gate de datos reales ni físico aprobado.**

Rama aislada: feat/image-intelligence-validation. Se creó un paquete fuente independiente de los blobs heredados del notebook:

- Modelo de imagen 2D inmutable, metadatos técnicos permitidos, huella de píxeles y SHA-256 de origen.
- Lector DICOM centralizado para MG monocromo, validación estructural y de transferencia, decodificación nativa y rechazo de multiframe.
- QC técnico configurable con límites explícitos; no emite aceptación clínica ni clasificación calibrada de exposición.
- ROI mamaria heurística con máscara y coordenadas. Para MLO, la región pectoral es solamente una candidata geométrica para revisión; nunca se excluye automáticamente.
- Primitivas de phantom/QA separadas: uniformidad, respuesta, NPS, MTF slanted-edge, DQE con fluencia calibrada y propagación de incertidumbre.
- Pruebas con fixtures DICOM y phantoms sintéticos marcados como SYNTHETIC; workflow de CI independiente.

**Límites actuales:** CI PASS aplica solo a fixtures sintéticos y tests de software; no se ha adquirido ni inspeccionado un DICOM real en esta rama; no hay adquisiciones reales de phantom, calibración trazable, comparación de MTF con referencia ni acuerdo de ROI con anotadores. Por tanto, no se declara validación física, validez anatómica ni aceptación clínica.

**Relación con los gates:** G0 permanece INCOMPLETE y G1 permanece BLOCKED hasta cerrar las tareas físicas de S0. Este paquete no modifica los gates, no ejecuta el notebook legado y no autoriza entrenamiento. La promoción requiere CI en limpio, pruebas con DICOM real legalmente accesible, inspección independiente de decodificación y protocolo phantom trazable.


## 9. Módulo de acceso y normalización — VinDr-Mammo

**Estado:** conector de acceso y esquema implementados; descarga real pendiente de autorización local del licenciatario.

- Catálogo de datasets con VinDr-Mammo v1.0.0 y adaptadores reutilizables/pendientes para Mammo-MX, CBIS-DDSM e INbreast.
- Integración con PhysioNet CLI oficial: login local, comprobación de requisitos/DUA, dry-run, descarga reanudable y verificación de checksums.
- Perfiles de adquisición diferenciados: tres CSV de anotaciones/metadata o CSV + colección DICOM completa.
- Conservación de la estructura fuente; auditoría de columnas, joins, cajas delimitadoras, integridad de las cuatro vistas, split y presencia de archivos.
- Adaptador VindrImageRecord + load_vindr_sample conectado con Image Intelligence; las cajas se ofrecen al motor de detección, BI-RADS/densidad al de clasificación. No se fabrican máscaras de segmentación ni mediciones phantom inexistentes.
- Datos restringidos y manifiestos locales fuera del repositorio; CI utiliza solo fixtures sintéticos.

**Evidencia de software:** commit 70415ee386ca02416c46042a3e786374f3f406b1; CI PASS: compileall, Ruff y 22/22 pruebas. **No se ha iniciado adquisición real**, no hay afirmación de que VinDr-Mammo exista localmente y no se han validado imágenes reales. El usuario debe autenticar su propia cuenta PhysioNet localmente y cumplir el DUA. El split fuente se conserva por estudio/examen; la independencia a nivel paciente no está verificada.

Módulo y guía: docs/data/vindr-mammo-access.md. Los gates G0/G1 y la autorización de entrenamiento no se modifican.
