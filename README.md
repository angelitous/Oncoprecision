# OncoPrecision Lab

Sistema de referencia **ejecutable** de la arquitectura de OncoPrecision (investigación retrospectiva en mamografía digital
convencional 2D FFDM). Implementa las tres líneas del protocolo — **I** caracterización y patrones, **II** detección de campo
completo (baseline raw + guiada), **III** concordancia lesión–espécimen — junto con gobernanza, almacenamiento acotado,
registro auditable y evaluación estadística por paciente.

> **Uso previsto:** investigación retrospectiva. **No es dispositivo médico**, no está validado clínicamente y no emite
> diagnósticos, recomendaciones clínicas ni garantías de ausencia de cáncer.

## Qué demuestra y qué NO demuestra (leer primero)

| Nivel de afirmación | Estado |
|---|---|
| Implementado | Sí — 27 módulos, ~5 200 líneas, CLI |
| Ejecutado | Sí — flujo completo en ~80 s (`oncoprecision-lab demo`) |
| **Verificado técnicamente** | **Sí — 106 pruebas automatizadas + ejecución completa con datos SINTÉTICOS** |
| Evaluado internamente (datos reales) | **No** |
| Probado externamente / validación institucional | **No** |
| Uso clínico | **No** |

Todos los números del reporte provienen de un simulador cuya dificultad se fija por parámetros. Sirven para verificar que la
**maquinaria** (gates, aislamiento, cobertura, test sellado, estadística por paciente, procedencia) funciona; **no** son
evidencia sobre mamografías reales. El libro mayor de estado usa tres ejes independientes —código / integración / evidencia—
y nada pasa a `IMPLEMENTED` sin evidencia sellada real (`oncoprecision-lab truth-matrix`).

## Instalación y uso

```bash
pip install -e .[dev]            # requiere Python ≥ 3.10; núcleo: numpy, scipy, pydicom
pytest                           # 106 pruebas (~2 min)
oncoprecision-lab demo --workdir ./run          # protocolo completo sintético → ./run/reports/RUN_REPORT.md
oncoprecision-lab truth-matrix                  # estado por módulo (3 ejes)
oncoprecision-lab routes                        # compatibilidad fuente × tarea declarada
oncoprecision-lab audit --dir <DICOM> --out audit.json --approval-ref <ID aprobación> --salt <sal local ≥16>
```

`audit` (para el hospital) lee solo metadatos técnicos y QC, exige referencia de aprobación y sal local, y **no escribe píxeles
ni PHI**; incluye una autocomprobación que aborta si un identificador original aparece en el informe.

## Arquitectura (cuatro planos → módulos)

| Plano | Módulos (`src/oncoprecision_lab/`) |
|---|---|
| **Control** | `governance` (perfiles de fuente, compatibilidad, **routing fail-closed**, protocolo congelado, **test sellado**), `contracts`, `splits`, `registry` |
| **Datos** | `dicomio` (representación canónica, padding, PHI, escala px/mm), `storage` (caché acotada SHA-256/LRU/leases + archivo durable), `annotations` (cobertura y supervisión) |
| **Cómputo de investigación** | `qc`, `features` (NVCE, 23 features), `stability`, `patterns` (FCM, atlas por dominio), `anatomy`, `supervised`, `composition` (BCQE B0–B3), `measurements` (MLLE), `detection`, `pathology` (LBSCR) |
| **Evidencia** | `evaluation` (FROC, bootstrap por paciente, pareado, Holm, calibración), `evidence` (OCEW solo lectura), `status`, `reporting`, `experiments`, `pipeline` |

## Las tres líneas

- **Línea I** (`pipeline.characterize_image` → `ImageCharacterizationBundle`): QC con abstención → anatomía candidata →
  BCQE → patrones (atlas train-only por dominio) → features por región → mediciones 2D con incertidumbre. Sin embeddings opacos.
- **Línea II** (`detection.FullFieldDetector`): el detector **siempre** recibe el campo completo; los canales de Línea I
  (`A1` anatomía, `A2` patrones, `A3` composición, `A4` combinación) son contexto auxiliar con **fallback a raw**. Solo los canales
  que pasan su gate entran al contraste confirmatorio y al test sellado.
- **Línea III** (`pathology`): cadena paciente→…→informe con certeza, revisión y evidencia; etiquetas por lesión sin propagación;
  la cohorte exportada queda marcada `LBSCR_ONLY` y no puede alimentar detector, atlas ni BCQE.

## Invariantes (cada una tiene prueba)

Aislamiento por fuente/tarea · fail-closed · UNKNOWN ≠ negativo · campo completo · ajuste solo con train · test sellado de un solo
uso por hash de protocolo · un solo registro · píxel ≠ mm · patrón ≠ región ≠ tejido · trazabilidad · estado honesto.
Ver `docs/FAILURE_MODE_COVERAGE.md` (30 escenarios de fallo → mecanismo → prueba).

## Documentos

- `docs/REPO_RECONCILIATION.md` — cómo integrar con el repositorio real **sin duplicar** infraestructura (EXTEND/ADAPT/REUSE por módulo).
- `docs/FAILURE_MODE_COVERAGE.md` — cobertura de los 30 escenarios de fallo.
- `docs/HOSPITAL_VALIDATION_HANDOFF.md` — requisitos y fases para la validación interna en hospital.
- `examples/` — reporte de referencia de una ejecución sintética (`RUN_REPORT.md`, `run_report.json`, `TRUTH_MATRIX.md`).

## Limitaciones conocidas (declaradas, no ocultas)

1. **Solo datos sintéticos.** Nada de lo aquí ejecutado informa sobre rendimiento clínico.
2. **Sin acceso al repositorio real:** este paquete es un sistema de referencia autónomo; U-Net/nnU-Net/Faster R-CNN del repo se conectan por
   puertos (`ExternalSegmenterPort`, `DetectorPort`) y **no están incluidos**.
3. **ROI/pectoral heurísticos** (prototipo): Dice de mama ≈0.88 y pectoral ≈0.78 en sintético; sin validación experta.
4. **Conformidad IBSI no verificada** (hay hook para valores de referencia); features `PROXY` (ruido) no son magnitudes físicas.
5. **Teselado**: la inferencia por teselas actual pierde candidatos en bordes (sens. 0.88 vs 1.00); no adoptar sin validar con solapes mayores.
6. **Control negativo de patrones**: destruye estructura conjunta pero conserva marginales (condición necesaria, no suficiente).
7. **En la ejecución de referencia el canal de patrones (A2) NO superó su gate** y quedó fuera del test sellado, como exige el protocolo.
8. DICOM: solo sin comprimir/sintéticos probados; DBT/multiframe se rechazan; sin transfer syntaxes comprimidas verificadas.
9. El registro local y la caché son implementaciones de referencia; en producción rige el Experiment Registry y `streaming_assets.py` del repositorio.
