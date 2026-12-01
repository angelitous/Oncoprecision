# ONCOCORE — STATE

**Repo:** `angelitous/Oncoprecision`  
**Rama de trabajo:** `sprint/S0`  
**Main de referencia:** `6f6d5ea23a8f8b743bd290093bdd06d3be37287f`  
**Producto:** PROTOTIPO DE INVESTIGACIÓN — NO ES DISPOSITIVO MÉDICO — NO PARA USO CLÍNICO.

## Gate status

| Gate / issue | Estado | Evidencia actual | Próxima condición |
|---|---|---|---|
| G01 S0 Baseline | INCOMPLETE | Inventario y análisis estático; no ejecución aislada | Checkout/sandbox, cuarentena física, suite heredada ejecutada |
| D1 Embedded sources | VERIFIED_STATIC / aceptación INCOMPLETE | 10 blobs Python + 5 inclusiones ZIP (4 artefactos únicos) identificados y hasheados | Extraer a cuarentena y luego a fuente versionada |
| D2 Decoder gate | FAIL | `decoder_gate: PASS` asignado sin derivarlo de fallos | Test que inyecta fallo; estado FAIL/INCOMPLETE |
| D3 Version | FAIL | Paquete 0.1.3 declara 0.1.2 | pyproject como única fuente + test |
| D4 DICOM reader | FAIL | Más de una estrategia de reconocimiento | Lector central y pruebas de cuatro casos |
| D5 Tests | INCOMPLETE | Tests sintéticos presentes; suite no ejecutada | Ejecución en sandbox y fixtures DICOM desidentificados |
| D6 Native resolution | FAIL | Arrays de resultado solo a escala de procesamiento | Conservar nativo y marcar escala de cada operación |
| D7 Multiframe | PARTIAL PASS | `load_dicom` rechaza NumberOfFrames distinto de 1 | Test de rechazo en todas las rutas |
| G12 Training authorization | BLOCKED | No existe autorización escrita | No entrenar hasta autorización expresa en esta conversación |

## Riesgos S0/S1

1. D2 invalida el reporte del decoder y bloquea la confianza en gates técnicos.
2. La única fuente rastreada es un notebook de 551,204 bytes que mezcla módulos, ZIP y celdas ejecutables.
3. Los resultados de procesamiento pueden perder detalles por downsampling; no hay ruta nativa para microcalcificaciones/lesiones pequeñas.
4. Los reportes pueden conservar rutas absolutas del runtime.
5. No se ejecutó revisión dinámica ni suite; no afirmar PASS de tests.

## Afirmaciones permitidas

- VERIFIED_STATIC: estructura e implementación del contenido recuperado, incluidas las discrepancias D2/D3/D4/D6.
- VERIFIED_DIRECT: estado del repositorio GitHub, ramas/tags/releases y hashes comunicados en `docs/00_baseline.md`.
- UNVERIFIED: ejecución, precisión, robustez, sensibilidad, generalización, calibración y valor clínico.
- E0/E1/E2/E3: no se ha establecido ningún nivel E1, E2 o E3.
- No es dispositivo médico. No uso clínico.

## Cola inmediata

1. Terminar G01 en un sandbox local sin red ni Drive: materializar cuarentena, reproducir dependencias y ejecutar tests heredados.
2. Corregir D2 en sprint/S1 antes de cualquier refactor o reemplazo.
3. Capturar golden tests del legado antes de reemplazar componentes.
4. Implementar D3/D4/D6/D7 en S1 con equivalencia y tolerancias predefinidas.
5. Solicitar `B0.zip` y `Metadata.csv` para revisar estructura y encabezados, sin descargar los 74.6 GB completos.
6. Mantener G12 bloqueado: no entrenar, fine-tunear ni generar datos sintéticos para entrenamiento.

## Reglas de ciclo

- Branch `sprint/Sx`; no escribir en `main`; no force-push.
- Commits atómicos; PR para revisión; el merge es del propietario.
- No PASS por omisión.
- Pre-registro antes de calcular métricas y unidad de análisis paciente (si la llave no se valida, declarar examen).
- Conservar negativos y resultados inconclusos.
- El notebook seguirá siendo interfaz de investigación; fuente canónica futura en `src/oncoprecision/`.
