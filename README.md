# OncoPrecision Lab — capa de integración de datasets

Sistema **federado** de incorporación y ejecución de datasets de mamografía: cada fuente (Mammo-MX, VinDr-Mammo,
INbreast, CBIS-DDSM, CMMD) tiene su adaptador, sus contratos canónicos, su evidencia de validación y su decisión de
compatibilidad por tarea. **No es un laboratorio nuevo**: se monta sobre tus motores existentes (QC, AIME, anatomía,
BCQE, FCM, NVCE, MLLE, detector, registro de experimentos) a través de puertos, sin duplicarlos.

> **Estado honesto.** Todo lo de este paquete es **PROPUESTO** hasta que lo reconcilies con tu repositorio real.
> Se verificó con **151 pruebas sobre fixtures sintéticos** y **14/14 mutantes detectados** (ver
> `docs/IMPLEMENTATION_REPORT.md`). **Nunca se ejecutó contra tu repo ni contra datos reales**: los esquemas de
> columnas/XML de los adaptadores son supuestos (`implementation_level = SCHEMA_ASSUMPTION`) que debes comprobar con
> `inspect-columns` antes de confiar en un snapshot. Las pruebas demuestran comportamiento del software, no rendimiento científico.

## Qué garantiza (y cómo se comprueba)

| Regla científica | Dónde vive | Prueba |
|---|---|---|
| Una imagen sin anotación no es normal (`NOT_ANNOTATED` ≠ `EXPLICIT_NEGATIVE`) | `ImageRecord.localization_state`, adaptador VinDr | `test_vindr_localization_semantics` |
| BI-RADS no es histopatología | `LabelAssertion` rechaza origen histopatológico | `test_birads_is_not_histopathology` |
| Patología a nivel paciente ≠ a nivel lesión | `PathologyRecord`, `PathologyLinkage` | `test_patient_level_pathology_is_not_lesion_level` |
| Espaciado desconocido ⇒ prohibido reportar mm | `NO_PHYSICAL_UNITS` (ejecutable) | `test_unknown_pixel_spacing_forbids_millimetres` |
| Película digitalizada ≠ FFDM nativo | `SEPARATE_DOMAIN_PROCESSING` | `test_digitized_film_is_a_separate_domain` |
| Splits por paciente; sin paciente real, solo split publicado | `generate_patient_splits`, `USE_PUBLISHED_SPLIT_ONLY` | `test_split_generation_rules` |
| El test nunca entra a optimización | `NO_TEST_IN_OPTIMIZATION`, `audit_leakage` | `test_evaluation_data_cannot_reach_optimization` |
| Línea III no se activa sin vínculo auditado | `rule_pathology`, `LBSCR_ONLY` | `test_pathology_blocked_until_every_record_is_audited` |
| Las tres líneas no se mezclan | `ExperimentContext`, `ExperimentManifest` | `test_pathways_are_never_combined` |
| El motor falla cerrado (sin evidencia ⇒ BLOCK) | `CompatibilityEngine` | `test_no_evidence_means_block_everywhere` |
| Evidencia ligada al release exacto | `rule_release` | `test_stale_evidence_from_another_release_blocks` |

## Uso rápido

```bash
pip install -e ".[dev]"        # solo stdlib en runtime; pytest para desarrollo
pytest                          # 151 pruebas
python scripts/mutation_smoke.py   # rompe 14 salvaguardas una a una; todas deben ser detectadas

# 1) ¿cómo resuelven mis columnas reales?
python -m oncoprecision_lab.cli inspect-columns --dataset mammo_mx --root /datos/mammo_mx --release zenodo-17740027 --metadata-csv metadata.csv
# 2) ingesta + validación + matriz de compatibilidad
python -m oncoprecision_lab.cli ingest --dataset vindr_mammo --root /datos/vindr --release 1.0.0 --out ./out/vindr
```

Salidas de `ingest`: `DATASET_MANIFEST.json`, `DATASET_INVENTORY.json`, `snapshot_summary.json`,
`validation_report.json`, `DATASET_COMPATIBILITY_MATRIX.json`.

## Cómo subirlo a tu repositorio

1. **Antes de copiar nada**, en tu repo real: `python scripts/phase0_inventory.py . --out PHASE0_INVENTORY.json --run-tests`
   (inventario de Fase 0: rama, commit, cambios sin commitear, nombres de componentes, tests; detecta **colisiones de nombres**).
2. Copia los subpaquetes de `oncoprecision_lab/` (`foundation`, `canonical`, `dataset_registry`, `dataset_adapters`,
   `ingestion`, `domain_validation`, `compatibility`, `integration`, `evaluation`, `experiments`) y `cli.py`.
   **No sobrescribas tu `oncoprecision_lab/__init__.py`.** Si alguno de esos nombres ya existe, no lo mezcles a ciegas: revisa `docs/INTEGRATION_GUIDE.md`.
3. Copia `tests/`, `scripts/`, `docs/`. Fusiona `pyproject.toml` con el tuyo (el de aquí es autónomo).
4. Sigue `docs/INTEGRATION_GUIDE.md` para envolver tus motores reales en `EnginePort`.

## Mapa del paquete

```
foundation/        enums controlados, errores, hashing, serialización determinista, procedencia
canonical/         PatientRecord, StudyRecord, BreastRecord, AcquisitionRecord, ImageRecord, AnnotationRecord,
                   LabelAssertion, PathologyRecord, EvidenceRecord, DatasetSnapshot, field_specs
dataset_registry/  DatasetSourceProfile (+5 perfiles JSON), DatasetManifest, registro, versionado, inventario, splits
dataset_adapters/  base + tabular + mammo_mx, vindr_mammo, inbreast, cbis_ddsm, cmmd
ingestion/         ingesta de metadatos, anotaciones, patología (auditoría de vínculo), caché de imágenes acotada
domain_validation/ 13 comprobaciones que devuelven EvidenceRecord estructurado
compatibility/     reglas, CompatibilityEngine, matriz fuente×tarea, restricciones ejecutables, ExecutionGuard, Router
integration/       EnginePort/DetectorPort/ExternalSegmenterPort + pipelines (caracterización, detección, patología)
experiments/       ExperimentManifest, auditoría de reproducibilidad, auditoría de fuga, campañas
evaluation/        estratificación por dominio, validación externa, transferencia entre dominios
scripts/           phase0_inventory.py, generate_contract_docs.py, mutation_smoke.py
docs/              ARCHITECTURE, CONTRACTS (generado), INTEGRATION_GUIDE, IMPLEMENTATION_REPORT, adr/
```
