# G0 — Sellado estático y cuarentena

**Estado:** automatización implementada; ejecución completa de G0 pendiente.  
**Producto:** PROTOTIPO DE INVESTIGACIÓN — NO ES DISPOSITIVO MÉDICO — NO PARA USO CLÍNICO.

## Garantías del procedimiento

scripts/close_g0.py:

1. Verifica el SHA-256 y tamaño del notebook original contra docs/forensics/embedded_artifacts_manifest.json.
2. Tokeniza el archivo y evalúa únicamente el literal EMBEDDED_FILES mediante ast.literal_eval; no exige que el export completo sea sintaxis Python válida ni ejecuta eval, exec, importlib o el notebook.
3. Decodifica el diccionario literal EMBEDDED_FILES y verifica cada módulo por tamaño y SHA-256.
4. Encuentra las inclusiones ZIP embebidas y exige que su multiplicidad/hash coincida con el manifiesto.
5. Comprueba CRC, rutas relativas, enlaces simbólicos, miembros cifrados y límites de tamaño.
6. Extrae los miembros a una cuarentena fuera del checkout y genera g0_quarantine_manifest.json.
7. No sobrescribe archivos de cuarentena que ya existan con bytes distintos.

El contenido extraído sigue siendo código no confiable. La cuarentena no equivale a aprobación para ejecutarlo.

## Ejecución local en Windows

Desde un checkout actualizado a sprint/S0, doble clic en scripts/Close-G0.bat. El lanzador usa únicamente comandos de Windows CMD, Git y Python; no invoca PowerShell ni modifica la política de ejecución. Valida el remoto, permite únicamente la eliminación local esperada del antiguo Close-G0.ps1 puesto en cuarentena, sincroniza sprint/S0 mediante fast-forward, restaura el notebook desde el blob Git y ejecuta el sellador. Rechaza otros cambios locales y no hace stash, reset ni sobrescribe archivos. También se puede ejecutar:

    py -3 scripts/close_g0.py

La salida persistente predeterminada es:

    %LOCALAPPDATA%\OncoPrecision\quarantine\S0

El notebook original está marcado `-text` en `.gitattributes` porque su SHA-256 se valida sobre bytes exactos. Después del `pull --ff-only`, el lanzador fuerza su reescritura desde el blob del índice con `git -c core.autocrlf=false -c core.eol=lf checkout-index --force`; después compara `Get-FileHash -Algorithm SHA256` con el hash del manifiesto y aborta antes de extraer si no coincide. Se usa `checkout-index --force` porque `git restore` puede no reescribir un archivo CRLF que Git considera limpio tras normalizarlo. El contenido original no se transforma.

La extracción solo usa la biblioteca estándar de Python y no necesita conexión de red, Colab, Drive ni descargar datos. El lanzador sí utiliza Git para actualizar el código fuente.

## Copia externa del repositorio

Con un disco externo conectado, ejecutar:

    py -3 scripts/close_g0.py --backup-root "E:\OncoPrecisionBackups"

El proceso exige:
- Checkout limpio, sin cambios pendientes.
- Rama actual sprint/S0.
- Destino fuera del repositorio.
- Bundle Git creado y validado por git bundle verify.

La copia guarda el notebook original, el manifiesto forense, la cuarentena y el bundle Git. No elimina ni modifica los archivos del checkout. No selecciona ni formatea dispositivos.

## Validación automatizada en GitHub Actions

.github/workflows/s0-integrity.yml ejecuta:
- tests/test_g0_sealing.py.
- tests/test_mammo_mx_acquisition.py.
- Nueva extracción de módulos y ZIP en un directorio temporal.
- Comprobación de que no se rastreen DICOM, B0.zip o Metadata.csv.

El job no ejecuta el código heredado, no descarga Mammo-MX y no carga datos clínicos. El runner de GitHub Actions conserva su conectividad administrada; no se presenta como sandbox sin red. El workflow conserva además un artefacto privado temporal de cuarentena con retención de 14 días; no sustituye el backup offline.

## Resultado de GitHub Actions

Run 46565142685 terminó en PASS el 2026-12-01 UTC. Ejecutó 5 pruebas de sellado y 7 del conector, verificó la extracción y hashes del notebook original (SHA-256 496e22a7683c36bac10d4a7cf369594dc377c8116d9331c487c342e59ac1ca52), y comprobó que no existan datos de investigación versionados. La cuarentena fue efímera del runner, no una copia local persistente.

## Qué falta para G0 PASS

| Control | Estado |
|---|---|
| Fuente original y SHA-256 inventariados | VERIFIED_STATIC |
| Extractor léxico/literal sin ejecución | PASS en Actions run 46565142685; 11 entradas Python (10 no vacías + inicializador vacío) y 5 inclusiones ZIP/4 únicos; los 52 módulos Python contenidos en ZIP pasan ast.parse |
| Pruebas del extractor | PASS: 6/6 pruebas G0 en Actions run 46565142685 |
| CI de S0 | PASS: 6/6 G0 + 7/7 Mammo-MX; extracción estática, sintaxis 52/52 y control de datos en Git PASS |
| Cuarentena persistente materializada en el equipo | PENDING |
| Bundle Git verificado en almacenamiento externo | PENDING |
| Suite heredada ejecutada en sandbox sin red/Drive | PENDING |
| Tag de sello G0 creado y verificado | PENDING |

No ejecutar el notebook original en el host. La suite heredada se ejecutará únicamente después de preparar un sandbox real y confirmar sus dependencias disponibles sin acceso de red.
