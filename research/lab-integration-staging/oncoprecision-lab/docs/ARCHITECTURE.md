# Arquitectura (PROPUESTA — contrato v1)

```
 fuente real ──► DatasetAdapter ──► DatasetSnapshot (contrato canónico, sin perder semántica de origen)
                                         │
                      DomainValidator ◄──┘   13 comprobaciones → EvidenceRecord (por release exacto)
                            │
        DatasetSourceProfile (expectativas) + evidencia ──► CompatibilityEngine ──► ALLOW / ALLOW_WITH_RESTRICTIONS / BLOCK
                                                                  │  (por dataset × release × tarea × configuración)
                                                           Router → ExecutionTicket → ExecutionGuard (hace cumplir restricciones)
                                                                  │
              CharacterizationPipeline | DetectionPipeline | PathologyPipeline  ──► EnginePort (tus motores)
                                                                  │
                                              ExperimentManifest ──► auditoría de reproducibilidad + auditoría de fuga
```

## Decisiones de diseño

1. **Federado, no universal.** Cada fuente conserva su identidad; los ids canónicos llevan namespace (`dataset/kind/id`).
   Dos fuentes con el mismo identificador nunca se fusionan.
2. **El perfil es una expectativa, nunca evidencia.** `DatasetSourceProfile` declara lo que se *espera* de la fuente;
   solo `EvidenceRecord` (resultado de una comprobación sobre un snapshot real) satisface un requisito.
3. **Falla cerrado.** Sin evidencia VERIFIED, el requisito no se cumple. Una evidencia FAILED se reporta como `EVIDENCE_FAILED`.
4. **Ligado al release exacto.** El release debe estar en `reference_releases` del perfil (tú lo registras tras verificar) y toda la
   evidencia debe pertenecer a ese release; si no, `RELEASE_NOT_REGISTERED` / `STALE_EVIDENCE`.
5. **Las restricciones son datos ejecutables.** `ExecutionRequest` declara lo que una etapa va a hacer y `ExecutionGuard` lo
   contrasta con las restricciones **antes** de llamar al motor. Una aserción en el código (`assert set(_HANDLERS) == set(RestrictionCode)`) impide
   añadir una restricción sin su comprobador.
6. **Tres líneas, tres experimentos.** `ExperimentContext` y `ExperimentManifest` rechazan mezclar pathways.
7. **Estados explícitos.** `UNKNOWN`, `UNAVAILABLE`, `NOT_ANNOTATED`, `EXPLICIT_NEGATIVE`, `NOT_VERIFIED` son miembros de enum; no hay booleanos que los confundan.
8. **Solo stdlib en runtime.** Sin dependencias nuevas; `pydicom` queda como extra opcional (no usado aún) porque la lectura de píxeles pertenece a tus motores.

## Reglas por tarea (qué exige cada una)

| Tarea | Reglas |
|---|---|
| `DICOM_AIME`, `QC` | release, integridad, conformidad DICOM |
| `ANATOMY` | + modalidad (FFDM nativo), anatomía |
| `BCQE`, `NVCE`, `MLLE` | + espaciado físico (si incompleto → `NO_PHYSICAL_UNITS`) |
| `FCM` | + identidad, split, duplicados, atlas por dataset, atlas solo con TRAIN, sin TEST en optimización |
| `ASSOCIATION_EVAL` | release, integridad, modalidad, identidad, split, duplicados, **alcance de etiquetas resuelto**, sin afirmaciones de patología |
| `DETECTION_TRAIN` | características base + identidad/split/duplicados + **cajas** + geometría válida + dominio + sin TEST en optimización |
| `DETECTION_EVAL` | igual, con `TEST_SEALED` (protocolo congelado) y estratificación por dominio |
| `SEGMENTATION_VALIDATION` | contornos/máscaras + geometría válida + `EVALUATION_ONLY` |
| `PATHOLOGY_CONCORDANCE` | + patología con **vínculo verificado** (todas las filas), `LBSCR_ONLY`, dominio completo |

## Matriz objetivo de la estrategia vs. comportamiento del motor

La estrategia describía una política objetivo; el motor decide con evidencia y es **más estricto** donde la evidencia aún no existe:

| Caso | Estrategia | Motor (con las salvaguardas de este paquete) |
|---|---|---|
| Mammo-MX QC | ALLOW | `ALLOW_WITH_RESTRICTIONS(DICOM_CONFORMANCE_AUDIT_REQUIRED)` hasta que verifiques conformidad DICOM y pongas `dicom_conformance: CONFORMANT` en el perfil |
| Mammo-MX BCQE/FCM | Condicional | Condicional (espaciado por imagen, split por paciente) |
| Mammo-MX detección supervisada / patología | BLOCK | BLOCK (`ANNOTATION_CAPABILITY_UNAVAILABLE`, `PATHOLOGY_CAPABILITY_UNAVAILABLE`) |
| VinDr detección | Permitido con restricciones | `ALLOW_WITH_RESTRICTIONS` (negativos solo explícitos, split publicado a nivel examen, test sellado) |
| VinDr patología | BLOCK | BLOCK |
| CMMD patología | Principal candidata | BLOCK hasta auditar el vínculo de **todos** los registros; luego `ALLOW_WITH_RESTRICTIONS(LBSCR_ONLY)`. Auditoría parcial: usar `restrict_to_verified` (cohorte explícita, con lista de excluidos) |
| CBIS-DDSM Línea I | Separada | `SEPARATE_DOMAIN_PROCESSING` |
| INbreast segmentación | Validación | `EVALUATION_ONLY` |
