# 05 — Experiment Intelligence & Platform Integration

**Estado del contrato:** DRAFT — v1.0.0  
**Ámbito:** contratos de referencia para integración, registry, orquestación, evaluación y consulta.  
**Producto:** PROTOTIPO DE INVESTIGACIÓN — NO ES DISPOSITIVO MÉDICO — NO PARA USO CLÍNICO.

## 1. Objetivo y límite

Experiment Intelligence es el plano de control y evidencia de OncoPrecision. No reemplaza los motores de los bloques 01–04 y no fuerza una secuencia lineal. Registra experimentos y artefactos, valida el grafo de dependencias, coordina ejecuciones, conserva eventos y expone resultados comparables.

Este cambio establece contratos versionados; no afirma que el registry, scheduler, worker, API o interfaz visual estén implementados. Tampoco inicia entrenamiento ni evaluación con datos reales.

## 2. Topología de integración

| Subsistema | Contrato que consume el coordinador | Salidas registrables |
|---|---|---|
| 01 — Data Intelligence | snapshots de dataset, selecciones, anotaciones y split manifests | dataset/catalog manifests, annotation manifests, split manifests |
| 02 — Image Intelligence | adaptador de QC, preparación, ROI/anatomía y física | QC reports, imágenes preparadas, ROI/máscaras, mediciones |
| 03 — Detection | adaptador de detección por tarea | hallazgos, localizaciones, puntuaciones, mapas y máscaras |
| 04 — Characterization | adaptador de caracterización por tarea | mapas tisulares, composición, mediciones y scores |
| 05 — Experiment Intelligence | registry, DAG, execution records, resultados y API | manifiestos sellados, eventos, checkpoints, reportes y comparaciones |

**No hay dependencia implícita entre motores.** Una pathway puede enlazar imágenes directamente desde el bloque 01 usando una entrada de tipo dataset. Si requiere QC, anatomía o ROI, declara además una entrada de tipo pathway output desde el bloque 02 y una dependencia explícita. El scheduler ejecuta en paralelo los nodos habilitados sin dependencias pendientes.

## 3. Objetos normativos

- **Experiment Manifest:** declaración completa y preregistrada del experimento. Se edita solamente mientras el ciclo de vida sea DRAFT.
- **Seal Record:** evento independiente que contiene hash del manifiesto canónico, fecha, actor, algoritmo de canonicalización y referencia de clave de firma. No se inserta el hash dentro del propio manifiesto.
- **Pathway Run:** una ejecución de una pathway concreta. Cada reintento tiene un número de intento y registro propio.
- **Run Event:** historial append-only y ordenado por secuencia para cambios de estado, checkpoints, métricas y errores.
- **Artifact Manifest:** identidad, hash, tamaño, tipo, clasificación de sensibilidad y procedencia del artefacto. No almacena URLs firmadas ni rutas absolutas.
- **Result Envelope:** resultado de una pathway con métricas, artefactos visuales, incertidumbre, evidencia y limitaciones.
- **Evaluation Report:** evaluación y comparación preregistrada con cohorte, unidad de agregación, intervalos de confianza, método estadístico y correcciones por multiplicidad.

Los esquemas JSON normativos se encuentran en contracts/v1; la API de referencia está en contracts/v1/openapi.yaml. El ejemplo en contracts/examples es un fixture sintético de contratos, no evidencia de ejecución.

## 4. Inmutabilidad y hashing

1. El manifiesto sellado se serializa mediante **JSON Canonicalization Scheme (RFC 8785)** y se calcula SHA-256 sobre sus bytes canónicos UTF-8.
2. El registry almacena el digest en un Seal Record separado. Un manifiesto sellado nunca se actualiza ni se sobrescribe.
3. Un cambio en datos, split, código, entorno, modelo, configuración, métrica primaria o pathway genera una nueva revisión/experimento. La relación con el original se conserva mediante parent_experiment_id.
4. Los artifacts se identifican por SHA-256 del contenido. El storage usa object keys opacas y políticas de retención/inmutabilidad; el registro conserva la referencia, no credenciales ni URLs de acceso.
5. El código debe apuntar a commit y tree SHA exactos, con working_tree_clean = true. La imagen del contenedor y el lockfile también se identifican por digest.
6. El assignment manifest del split queda versionado y restringido. La unidad primaria es paciente. Si no puede verificarse una clave de paciente, el manifiesto debe declarar unidad examen y justificar la desviación; no se puede describir como split independiente por paciente.

## 5. Grafo y ejecución

Cada pathway declara pathway_id, motor, versión del adaptador, tarea, configuración, entradas, salidas y dependencias. Al sellar y antes de ejecutar, el coordinador debe:

- comprobar que cada dataset y versión existe en los snapshots declarados;
- comprobar que cada salida referenciada existe en la definición de su pathway;
- comprobar que cada dependencia apunta a una pathway declarada y habilitada;
- comprobar que el grafo es acíclico (DAG);
- comprobar que no hay referencias a versiones mutables;
- resolver la clausura de dependencias para cualquier selección parcial de pathways;
- rechazar manifiestos incompletos sin convertir fallos en PASS.

Una pathway solo pasa a QUEUED cuando todos sus inputs están resueltos. Los nodos independientes pueden arrancar en paralelo. Un fallo local no borra las salidas válidas de otras pathways; el estado agregado se calcula sin ocultar fallos o exclusiones.

### Estados

- Pathway run: QUEUED → RUNNING → SUCCEEDED | FAILED | CANCELLED | TIMED_OUT; SKIPPED requiere razón explícita.
- Retry: crea un nuevo intento; no sobrescribe el intento fallido.
- Checkpoint: artefacto inmutable asociado al run, con hash y procedencia.
- Event log: append-only, con secuencia monótona y digest del payload. Los logs no deben contener PHI, identificadores de paciente ni rutas privadas.

## 6. Procedencia obligatoria

Cada resultado debe poder reconstruir esta cadena:

experiment_id → manifest_digest → dataset snapshot + selection + annotations → split manifest → code commit/tree + source bundle → container image + lockfile → pathway config + model weights → run_id/attempt → input/output/checkpoint artifacts → result/evaluation report

Todos los hashes son SHA-256 de bytes definidos; no se aceptan etiquetas de versión como sustituto de un digest. El manifest registra referencias opacas a artefactos, no contenido DICOM ni identificadores directos.

## 7. Métricas, comparación y validación

- Una métrica se registra con identificador, unidad, dirección, cohorte, unidad de agregación, número de observaciones y, cuando aplique, intervalo de confianza.
- No se agregan métricas calculadas sobre distintos splits, diferentes unidades de análisis, definiciones incompatibles o cohortes solapadas sin un protocolo explícito.
- La comparación de pathways conserva el método estadístico, el emparejamiento/unidad de análisis, intervalo de confianza, p-value y corrección por multiplicidad cuando aplique.
- La incertidumbre y la calibración se declaran por separado del score. Un score no equivale a probabilidad calibrada.
- Los estados de evidencia distinguen especificación, verificación estática, ejecución, reproducción independiente y validación externa.
- El contrato fuerza clinical_validation_established = false. No se permite inferir validez clínica de resultados internos o retrospectivos. Cualquier eventual evaluación clínica requiere protocolo y gobernanza separados.

## 8. Privacidad y seguridad

- No incluir nombres, MRN, fechas de nacimiento, PatientID DICOM, ImageID directo, rutas locales o filas de metadata en los manifiestos, logs o resultados públicos.
- Los splits por paciente se representan mediante tokens HMAC en un artefacto restringido, nunca mediante identificadores en claro. La clave HMAC se mantiene fuera del registry.
- DICOM originales, metadata y artefactos derivados sensibles viven en storage controlado y fuera de Git.
- Acceso a imagen/máscara por ruta auditada, autorización por rol y grants efímeros. Nunca persistir URLs firmadas en manifiestos o reportes.
- La API entrega metadatos y permisos, no credenciales permanentes ni rutas absolutas del servidor.

## 9. API e interfaz

El contrato OpenAPI declara operaciones para crear/consultar drafts, sellar manifiestos, ejecutar pathways, leer runs/eventos, recuperar resultados y evaluación, crear replicaciones y solicitar acceso auditado a artifacts.

La futura interfaz de investigación será un cliente de esta API. Debe poder seleccionar experimento/dataset/pathway, inspeccionar imágenes con overlays/máscaras/mediciones sincronizadas y mostrar métricas, incertidumbre, checkpoints, errores, hashes y limitaciones. La UI no recalcula métricas ni altera resultados registrados.

## 10. Criterios de aceptación del bloque 05

- [ ] Schemas JSON 2020-12 parseables y con referencias locales resueltas.
- [ ] Un manifest sellado conserva el mismo digest al recuperarse y recalcularse desde bytes canónicos.
- [ ] Una modificación de cualquier input/configuración genera nuevo manifest digest.
- [ ] La validación rechaza ciclos, pathway inexistente, dataset/version no declarado y output no declarado.
- [ ] Detection y Characterization pueden ejecutarse directamente desde 01 sin dependencia obligatoria de 02.
- [ ] Una pathway que declara input de 02 no se encola hasta que su dependencia termine satisfactoriamente.
- [ ] Runs, retries, events y checkpoints conservan historial sin sobrescribir intentos previos.
- [ ] Un experimento produce resultados consultables que apuntan al mismo manifest digest y a artifacts verificables.
- [ ] Una replicación conserva parent lineage, pero usa nuevo experiment_id y nueva revisión.
- [ ] Comparaciones reportan cohorte, unidad, intervalos, método y limitaciones.
- [ ] No se almacenan identificadores directos de paciente ni datos de investigación en Git.
- [ ] La interfaz presenta el estado de validación real y nunca afirma validez clínica por defecto.

**Estado en esta entrega:** contratos y fixture añadidos; no hay backend, scheduler, worker, registry persistente ni interfaz conectada. Los criterios funcionales permanecen abiertos hasta su implementación y pruebas end-to-end.

## 11. Secuencia de implementación posterior

1. **Contract validation:** validadores de esquema, DAG, sellado RFC 8785, digest y reglas de transición.
2. **Registry persistence:** almacenamiento transaccional de drafts, seal records, run events y artifact metadata.
3. **Engine adapters:** interfaces estables para 01–04 y comprobaciones de capabilities/compatibilidad.
4. **Execution coordinator:** DAG scheduler, concurrencia, idempotencia, reintentos, checkpoints y cancelación.
5. **Results API + research UI:** consulta unificada, visualización e informes.
6. **Reproducibility gate:** reconstrucción desde el manifiesto sellado en entorno limpio y comparación independiente.

Este bloque no autoriza entrenamiento. Se mantienen los gates G1–G6 y la autorización expresa G7 definidos en docs/STATE.md.


## 12. MVP-05.1 — Contract Validation & Immutable Experiment Registry

The first runtime foundation is implemented in `src/oncoprecision/experiment_intelligence/`:

- JSON Schema Draft 2020-12 validation with local contract references and format checking.
- Semantic checks for dataset snapshots, model references, declared pathway outputs, dependency validity, duplicate identifiers, artifact digest consistency, acyclic dependencies, and direct patient/image identifier fields.
- Deterministic dependency-closure resolution for selected pathways. Independent Detection/Characterization pathways remain directly runnable from the dataset input.
- RFC 8785 canonical JSON bytes and SHA-256 helpers. The canonicalization implementation is pinned to the Trail of Bits `rfc8785` package; ordinary sorted JSON serialization is not accepted as a substitute.
- SQLite registry with append-only experiment revisions, optimistic revision checks, a separate seal record, idempotent sealing, and explicit conflict/state errors.
- Artifact metadata registration verifies actual bytes, digest and size when content is supplied. The database stores metadata only; research-image bytes remain outside SQLite and Git.
- Offline unit tests cover valid/invalid manifests, DAG behaviour, direct engine inputs, immutable revisions, sealing, reopening the registry, artifact integrity, and stale writes.

### Runtime boundary

The registry is a local SQLite persistence component, not yet an HTTP service or distributed scheduler. No engine adapter, worker, training loop, image viewer, or production deployment is included in MVP-05.1. These interfaces remain the next integration steps. No research data was used, and no model was trained or evaluated.


### MVP-05.1 verification result

The current runtime CI execution passed on 2026-12-14 on commit d0cf5fc0d11c8a858b858d9de9cc90d9485121f3 (GitHub Actions run 49333133863). It ran 39 tests: G0 sealing 7/7, Mammo-MX acquisition 7/7, contract catalog 5/5 and Experiment Intelligence runtime 20/20. Static extraction passed, 52 embedded Python modules passed syntax checks, and no research data files were tracked in Git. The complete G0 gate remains INCOMPLETE for the separate offline-backup and isolated legacy-sandbox requirements.
