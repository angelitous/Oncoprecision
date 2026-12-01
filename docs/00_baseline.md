# OncoPrecision — S0 baseline

**Estado del sprint:** INCOMPLETE  
**Ámbito:** inventario y revisión estática del repositorio conectado; no se ejecutó código heredado.  
**Advertencia de producto:** PROTOTIPO DE INVESTIGACIÓN — NO ES DISPOSITIVO MÉDICO — NO PARA USO CLÍNICO.

## 1. Snapshot del repositorio

| Campo | Valor | Evidencia |
|---|---|---|
| Repositorio | `angelitous/Oncoprecision` (privado) | VERIFIED_DIRECT: lectura de metadatos GitHub |
| Rama por defecto | `main` | VERIFIED_DIRECT |
| HEAD de main al iniciar S0 | `6f6d5ea23a8f8b743bd290093bdd06d3be37287f` | VERIFIED_DIRECT |
| Tree de main | `47a3647940822154c2befb5ec648972dbe9825b2` | VERIFIED_DIRECT |
| Commit raíz | 1, sin padres | VERIFIED_DIRECT |
| Archivos rastreados en main | 1: `oncoprecision_arp_aime_colab_v0_2.py` | VERIFIED_DIRECT |
| Tamaño del archivo | 551,204 bytes UTF-8; 2,683 líneas | VERIFIED_STATIC sobre contenido recuperado |
| Git blob SHA | `a52c17ed61b3a0fe6a52b478e9bff9e4715d7d53` | VERIFIED_DIRECT |
| SHA-256 del contenido | `496e22a7683c36bac10d4a7cf369594dc377c8116d9331c487c342e59ac1ca52` | VERIFIED_DIRECT: SHA-256 calculado; vector de control `abc` coincide |
| Ramas antes de S0 | Solo `main` | VERIFIED_DIRECT: búsqueda de ramas |
| Tags / releases | Ninguno devuelto | VERIFIED_DIRECT |

La rama `sprint/S0` se creó durante este sprint desde el HEAD indicado. `main` no fue modificado.

## 2. Línea de código encontrada y decisión provisional

El único archivo raíz contiene un notebook exportado a Python. Dentro de él se encontraron:

- 11 rutas Python incrustadas (10 no vacías y bcqe/__init__.py vacío) como Base64: AIME, app Gradio, BCQE, entorno, NVCE/MLLE, descargador y cuatro pruebas.
- Cinco inclusiones ZIP que corresponden a cuatro artefactos únicos: MVP 0.1.0, MVP 0.1.1 (incluido dos veces con SHA-256 idéntico), MVP 0.1.2 y MVP 0.1.3.
- El paquete más reciente empaquetado es `OncoPrecision_MVP_v0_1_3`; su `oncoprecision/__init__.py` declara `__version__ = "0.1.2"`.
- El archivo también contiene celdas de preflight, reparación/decodificación DICOM, ejecución AIME/BCQE y ejecución de paquetes históricos.

**Decisión provisional:** usar el paquete incrustado `OncoPrecision_MVP_v0_1_3` como candidato de baseline del motor, junto con los módulos AIME/BCQE incrustados como baseline de ingesta/interfaz. Esta combinación queda congelada como legado de referencia; no es todavía una release reproducible ni se declara versión activa de producto. La versión declarada 0.1.2 frente al payload 0.1.3 impide asignar una versión formal hasta corregir D3 en S1.

No se encontró una rama, tag, release o árbol de archivos V2.x/V28–V38 en el repositorio conectado al momento del inventario. Esto no descarta otros repositorios o copias locales no conectadas. Véase ADR-0001.

## 3. Hallazgos del backlog

| ID | Estado | Evidencia / interpretación |
|---|---|---|
| D1 | VERIFIED_STATIC; aceptación INCOMPLETE | Los módulos y ZIP sí están incrustados en el notebook; no hay fuente única en `main`. Los blobs se decodificaron y examinaron en memoria, sin ejecutarlos. No se pudo escribirlos a un filesystem de cuarentena ni ejecutar instalación editable. |
| D2 | VERIFIED_STATIC — FAIL | En la línea 931 el reporte final asigna literalmente `"decoder_gate": "PASS"`. Antes, los fallos de las pruebas de decodificación se capturan en `decoder_reports`; si hay fallos, se escribe un reporte parcial, pero el flujo continúa y el objeto final vuelve a declarar PASS. |
| D3 | VERIFIED_STATIC — FAIL | El payload de carpeta MVP 0.1.3 declara `__version__ = "0.1.2"`. Hay versiones independientes en los ZIP, no una fuente central de versión. |
| D4 | VERIFIED_STATIC — FAIL | Hay estrategias distintas: el cargador BCQE reconoce sufijos o comprueba `data[:4] == b"DICM"`; AIME/MVP inspeccionan el marcador en el desplazamiento 128 y algunas rutas hacen fallback a sufijos/metadatos. No existe lector único. |
| D5 | INCOMPLETE | Se encontraron pruebas unitarias/sintéticas en los paquetes; no se ejecutó pytest ni unittest. No se encontró fixture DICOM real en los árboles de prueba examinados. |
| D6 | VERIFIED_STATIC — FAIL | La configuración limita el lado de procesamiento a 1,100 píxeles; el pipeline guarda arrays de la representación procesada, no una matriz nativa paralela. El DICOM original no se modifica y su ruta/hash se conservan, pero no hay ruta nativa para análisis de detalle/lesión. PixelSpacing y factores de escala se usan para determinadas medidas físicas. |
| D7 | VERIFIED_STATIC — PARTIAL PASS | `load_dicom` rechaza explícitamente `NumberOfFrames != 1`; no se encontró prueba adversarial dedicada que asegure el rechazo en todas las rutas de ingesta. |

## 4. Hallazgos adicionales relevantes

- No hay `pyproject.toml`, layout `src/`, workflow CI ni estructura de paquetes rastreada en el árbol raíz de `main`.
- No se encontró implementación de FastAPI, APIRouter, FHIR, DICOM-SR, JWT, ONNX Runtime, PyTorch, TensorFlow, ResNet50, Attention Gates, SR-GAN, BRCA1 o TP53 en los módulos fuente recuperados. La única referencia a FastAPI está en una lista de comprobación de dependencias; GLCM aparece como extensión/comentario, no como implementación radiomics encontrada.
- Los tests del paquete 0.1.3 cubren funciones con phantoms y arrays sintéticos; no sustituyen validación con DICOM reales ni anotaciones clínicas.
- Los resultados/manifest pueden incluir `source_path`, `image_output_dir` y referencias absolutas de `/content`; deben normalizarse antes de exportar.
- Un barrido limitado a formatos conocidos de claves (PEM, GitHub token, AWS access key, Google API key, Slack token y JWT literal) no encontró coincidencias en el código recuperado. Esto **no** equivale a una revisión exhaustiva de secretos o PHI.
- No aparecen las skills `oncoprecision-recovery-pathway` ni `oncoprecision-living-lab`; tampoco se encontró `argus-code-sentinel` o `aegis-forge` en las herramientas/skills disponibles.

## 5. Método y límites de S0

1. Se consultaron metadatos, ramas, tags, releases, commits y árbol recursivo del repositorio privado mediante la conexión GitHub del usuario.
2. Se recuperó el archivo raíz y se realizó análisis estático.
3. Se decodificaron Base64 y ZIP en memoria para inventariar rutas, tamaños y SHA-256 de módulos/artefactos; **no se importó ni ejecutó el contenido**.
4. Se validó la implementación local de SHA-256 con el vector conocido `SHA256("abc")`.
5. No se clonó el repositorio en un sandbox local aislado; no se creó un directorio físico de cuarentena; no se ejecutaron pruebas, ruff, mypy, cobertura ni `pip install -e .`.
6. No se inspeccionaron encabezados de Mammo-MX: `B0.zip` y `Metadata.csv` no fueron aportados en esta sesión.
7. No se entrenó ni afinó ningún modelo. G7 permanece sin autorización.

## 6. Gate G0

**INCOMPLETE — no PASS.** La automatización de extracción estática se añadió después de este baseline; su ejecución quedó confirmada en GitHub Actions run 46565142685: 6/6 pruebas G0, 7/7 pruebas Mammo-MX, extracción estática PASS, sintaxis válida para 52 módulos Python de ZIP y ausencia de datos de investigación versionados. No sustituye el sandbox local.

Condiciones pendientes:
- Reproducir el checkout en sandbox aislado y ejecutar el conjunto de pruebas heredado sin red ni Drive.
- Persistir los blobs decodificados en cuarentena local y verificar los SHA-256 contra `docs/forensics/embedded_artifacts_manifest.json`.
- Obtener salida real de pytest/unittest y documentar dependencias/entorno.
- Resolver D2 antes de permitir cualquier gate de decodificación como criterio de aceptación.
- Los datos B0/Metadata se reservan para la inspección de encabezados y el sprint de datos; no se descargó el dataset completo.

## 7. Afirmaciones permitidas hoy

- VERIFIED_STATIC: el repositorio conectado contiene un único notebook Python en `main`, con módulos y ZIP incrustados.
- VERIFIED_STATIC: hay un asignador de PASS incondicional para `decoder_gate`.
- VERIFIED_STATIC: el payload MVP 0.1.3 tiene una discrepancia de versión interna.
- VERIFIED_STATIC: el MVP rechaza multiframe en la ruta `load_dicom` y reduce las imágenes para procesamiento.
- UNVERIFIED: que la suite pase, que el pipeline ejecute end-to-end, que DICOM reales se procesen correctamente o que cualquier componente tenga validez E1/E2/E3.
- Prohibido afirmar rendimiento clínico o uso clínico.

**Resultado del sprint:** inventario estático completado; G0 sigue INCOMPLETE por falta de ejecución aislada y persistencia física de cuarentena.


## 8. Conexión automatizada con Mammo-MX — cambio añadido durante S0

- Fuente: [Zenodo record 17740027](https://zenodo.org/records/17740027), versión publicada v1.0.0, DOI 10.5281/zenodo.17740027, licencia CC BY 4.0.
- Archivos del piloto: B0.zip (117,775,647 bytes; MD5 ab939d1fd5151d5962f933d61046a9ab) y Metadata.csv (MD5 aad9a12b988a684df831ec1338ed616f).
- La página de Zenodo declara 74.6 GB para el dataset completo; se limita el scope de adquisición a B0 + Metadata, no a la cohorte completa.
- Se añadió scripts/acquire_mammo_mx.py: cliente estándar de Python, consulta el API oficial, verifica record/DOI/licencia/versión, valida MD5 del registro, calcula SHA-256 local, soporta reanudación HTTP Range, comprueba espacio libre, valida el CSV y extrae DICOM candidatos con controles de rutas y symlinks.
- El destino predeterminado es un directorio persistente del sistema operativo fuera del repositorio. Se añadió .gitignore defensivo para ZIP, DICOM, Metadata, parciales y salidas locales.
- Se añadieron pruebas offline en tests/test_mammo_mx_acquisition.py. No se han ejecutado todavía; solo están escritas.
- Se verificó documentalmente el esquema de Metadata.csv: contiene ImageID, lateralidad, proyección, BI-RADS, densidad, edad y parámetros de adquisición. Por eso el CSV y DICOM deben permanecer fuera de Git y los logs no deben imprimir identificadores.
- Instrucción para un checkout local en Windows: doble clic en scripts/Download-MammoMX.bat (alternativa: py -3 scripts/acquire_mammo_mx.py). No requiere descarga manual ni arrastrar archivos; descarga B0 + Metadata automáticamente.

**Estado de ejecución:** UNVERIFIED. No se completó la descarga en el entorno de esta sesión y no se afirma que los datos estén presentes localmente. La nueva herramienta no sustituye todavía la ingesta legacy ni cierra G0. El flujo AIME incrustado ya invoca su descargador para B0 + Metadata al ejecutar el piloto, pero ese flujo legacy usa /content y sigue pendiente de extracción/equivalencia en S1.

Fuentes documentales: [Zenodo dataset](https://zenodo.org/records/17740027), [Zenodo REST API](https://developers.zenodo.org/).


## 9. Automatización añadida para G0

Se añadieron después del inventario inicial:

- `scripts/close_g0.py`: tokeniza el contenido original y evalúa únicamente el literal `EMBEDDED_FILES` y los ZIP embebidos, compara bytes/tamaños/SHA-256 con el manifiesto forense y verifica CRC, rutas y hashes de cada miembro.
- La salida se escribe en una cuarentena persistente fuera del checkout. Los archivos existentes con contenido diferente no se sobrescriben.
- `tests/test_g0_sealing.py`: prueba el sellado estático, la detección de cambios del original, ZIP traversal, salidas dentro del repositorio y la protección contra sobrescritura.
- `.github/workflows/s0-integrity.yml`: ejecuta las pruebas del sellador y del conector Mammo-MX y valida de nuevo las 11 rutas (10 no vacías y un inicializador vacío) y las 5 inclusiones ZIP en un directorio temporal del runner. El workflow no descarga datos ni ejecuta módulos heredados; el runner de GitHub Actions no se considera un sandbox desconectado de red.
- `scripts/Close-G0.bat`: lanzador Windows. Para crear el bundle Git offline, ejecutar con `--backup-root` apuntando a un disco externo; exige checkout limpio y rama `sprint/S0`.

**Límite:** workflow CI confirmado PASS (run 46565142685, 2026-12-01 UTC); la cuarentena persistente local, el bundle offline, la suite histórica en sandbox y el tag no están confirmados. Por tanto G0 continúa INCOMPLETE.
