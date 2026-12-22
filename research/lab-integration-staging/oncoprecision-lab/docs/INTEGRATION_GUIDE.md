# Guía de integración con tu repositorio real

Orden recomendado (una rebanada vertical a la vez; no actives todo junto):

## 0. Reconciliación (Fase 0) — obligatoria antes de copiar código
```bash
python scripts/phase0_inventory.py /ruta/a/tu/repo --out PHASE0_INVENTORY.json --run-tests
```
Revisa `merge_collisions` (directorios que ya existen), `components` (qué se **observó por nombre**; `UNKNOWN` ≠ inexistente) y `tests.run`.
Lee tu `docs/REPO_RECONCILIATION.md`. Si algo choca con esta propuesta, **gana tu repo** (jerarquía de fuentes de verdad de la directiva).

## 1. Copiar y probar en aislamiento
Copia el paquete y ejecuta `pytest` **dentro de tu repo**. Deben pasar las 151 pruebas nuevas y tus pruebas existentes deben seguir igual (regresión).

## 2. Verificar cada adaptador contra la release real
```bash
python -m oncoprecision_lab.cli inspect-columns --dataset mammo_mx --root /datos/mammo_mx --release <release> --metadata-csv <archivo.csv>
```
Si `missing_required` no está vacío, mapea columnas con `--overrides '{"patient_id": "ID_Paciente", ...}'`. Checklist por fuente:

| Fuente | Verificar con la release real |
|---|---|
| Mammo-MX | nombres de columnas; si BI-RADS/densidad son por imagen o por mama (`--options '{"birads_scope":"BREAST"}'`); si hay columna de estudio; espaciado de píxel por imagen; que **no** existan cajas verificadas |
| VinDr-Mammo | nombres de columnas de los dos CSV; plantilla de ruta (`image_path_template`, por defecto `images/{study_id}/{image_id}.dicom`); semántica BI-RADS 1/2/3-5 de la tabla de localización; que no exista id de paciente |
| CMMD | exportar el clínico de XLSX a CSV; nombres de columnas; construir y auditar `linkage_audit_csv` (paciente, lateralidad, relación temporal, espécimen) |
| CBIS-DDSM | nombres de columnas de los `*_case_description_*.csv`; resolver ids múltiples de DICOM a participante real (`alternate_source_ids`) |
| INbreast | estructura real de los XML (se asume plist OsiriX: `Images[0].ROIs[*].Name/Point_px`); ruta de imágenes |

Cuando hayas verificado los supuestos de una release, regístrala (`--register-release` o `registry.add_reference_release`).
Hasta entonces el motor devuelve `RELEASE_NOT_REGISTERED` para todo. Eso es intencional.

## 3. Envolver tus motores como puertos
No modifiques los algoritmos. Escribe un adaptador delgado por motor:

```python
from oncoprecision_lab.integration.ports import EngineRequest, EngineResult
from oncoprecision_lab.experiments.manifest import ArtifactRecord
from oncoprecision_lab.foundation.hashing import sha256_file

class BCQEPort:
    name, version = "bcqe", "2.3.1"          # versión REAL del motor
    def __init__(self, engine, out_dir): self.engine, self.out_dir = engine, out_dir
    def run(self, request: EngineRequest) -> EngineResult:
        # request.images son ImageRecord canónicos; traduce a la entrada de TU motor
        paths = [self.root / i.original_file for i in request.images]
        out = self.engine.run(paths, **request.config)          # <- tu API real
        return EngineResult(task=request.task, engine_name=self.name, engine_version=self.version,
                            artifacts=(ArtifactRecord(name="bcqe_features", sha256=sha256_file(out), kind="features",
                                                      source_dataset_ids=(request.dataset_id,), produced_by=request.task),))
```
Respeta `request.restrictions` (p. ej. no reportes mm si está `NO_PHYSICAL_UNITS`) y devuelve en `abstentions` las imágenes que el motor no midió.

## 4. Ejecutar la primera rebanada: caracterización con Mammo-MX
1. `ingest` → revisa `validation_report.json` y la matriz.
2. `generate_patient_splits(snapshot, seed)` (solo con identidad de paciente real) y **vuelve a validar**.
3. `CharacterizationPipeline(...).run(ports, ...)`; después `audit_manifest` y `audit_leakage` sobre el manifiesto.

## 5. Segunda rebanada: detección con VinDr
`DetectionPipeline(...).run({ContextChannel.RAW: det_raw, ...}, protocol=EvaluationProtocol(...), ...)`.
El protocolo (hash) debe congelarse **antes** de abrir el test. VinDr agrupa por examen: usa el split publicado.

## 6. No habilites aún
INbreast, CBIS-DDSM y CMMD: hasta completar su checklist y su evidencia. Línea III solo con vínculo auditado y cohorte `LBSCR_ONLY`.

## Fuera de alcance de este paquete (pendiente de tu repo)
Lectura real de DICOM/píxeles, hashes perceptuales sobre píxeles reales (`dhash` recibe una rejilla ya decodificada),
descarga por bloques de Mammo-MX (74,6 GB), CI propio, y las firmas reales de tus motores.
