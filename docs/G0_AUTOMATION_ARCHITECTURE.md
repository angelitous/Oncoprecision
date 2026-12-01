# OncoPrecision G0 — arquitectura de automatización

**Versión:** 1.0.0  
**Ámbito:** cierre G0 local y reproducible en Windows.  
**Producto:** PROTOTIPO DE INVESTIGACIÓN — NO ES DISPOSITIVO MÉDICO — NO PARA USO CLÍNICO.

## 1. Flujo de control

El único punto de entrada es scripts/Close-G0.bat. Actualiza únicamente sprint/S0 mediante fast-forward, valida el checkout y ejecuta scripts/g0_orchestrator.py.

El orquestador conserva scripts/close_g0.py como motor de extracción estática. No duplica el parser, los límites ZIP ni la validación SHA-256.

1. Descubrimiento de Windows, Python, Git, unidades y Windows Sandbox.
2. Validación del repositorio, remoto, rama, HEAD y worktree.
3. Lectura del notebook desde el blob Git, no desde una copia de trabajo afectada por CRLF.
4. Extracción estática y validación del manifiesto forense.
5. Persistencia idempotente de la cuarentena en %LOCALAPPDATA%\OncoPrecision\quarantine\S0.
6. Selección de almacenamiento externo mediante identidad de volumen y disco físico.
7. Bundle Git, lectura posterior de hashes, git bundle verify y restauración de prueba.
8. Expulsión segura y desconexión física confirmadas antes de declarar backup offline.
9. Ejecución de pruebas autorizadas en Windows Sandbox con networking deshabilitado.
10. Evidencia local, evaluación fail-closed y tag anotado G0 solo después de aceptación PASS.

## 2. Componentes

| Módulo | Responsabilidad |
|---|---|
| close_g0.py | Extracción estática existente, validación de origen y cuarentena |
| g0_windows_storage.py | DeviceIoControl, volumen, extents y descriptor físico |
| g0_backup.py | Selección de USB, bundle, hashes y restauración |
| g0_sandbox.py | Preflight estático, runtime estándar y Windows Sandbox |
| g0_evidence.py | Informes JSON locales y SHA256SUMS |
| g0_acceptance.py | Controles obligatorios, estado G0 y tag |
| g0_orchestrator.py | Lock, estado persistente, secuencia y reanudación |

Los módulos usan la biblioteca estándar de Python. No requieren PowerShell.

## 3. Identidad física del respaldo

En Windows se consultan GetVolumePathNameW, GetVolumeNameForVolumeMountPointW, GetDriveTypeW, IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, IOCTL_STORAGE_QUERY_PROPERTY y GetDiskFreeSpaceExW.

La implementación identifica los discos físicos que sostienen el volumen y obtiene bus, fabricante, producto y número de serie. La identidad persistida es un SHA-256; no se publica el número de serie.

Se rechazan los discos del sistema o del repositorio, volúmenes de red, volúmenes multi-disco, buses no externos e identidades físicas desconocidas. La detección no presupone que E:\ sea externo. Un SSD conectado por USB puede presentarse como unidad fija y solo se acepta cuando el bus, el extent y el identificador físico son verificables.

## 4. Bundle y restauración

El destino se selecciona automáticamente cuando existe un único volumen elegible. Si existen varios, se solicita una sola selección numérica. Si no existe ninguno, el proceso se detiene con MANUAL_REQUIRED=CONNECT_EXTERNAL_STORAGE.

El respaldo guarda el notebook original, manifiesto forense, cuarentena y bundle de sprint/S0. Cada archivo se vuelve a leer después de cerrar y se compara su SHA-256. El bundle se valida y se clona en un directorio temporal para comprobar que recupera sprint/S0 y el commit esperado.

OFFLINE_BACKUP=PASS requiere también expulsión segura confirmada y volumen ausente. Antes de ambas condiciones, el estado es INCOMPLETE.

## 5. Sandbox

El único backend implementado es Windows Sandbox. El archivo .wsb establece:

- Networking deshabilitado.
- vGPU, clipboard, audio, video e impresoras deshabilitados.
- Código/cuarentena y runtime estándar de Python montados en modo lectura.
- Una carpeta de salida exclusiva, inicialmente vacía y escribible.

El runtime se prepara copiando el intérprete y biblioteca estándar; no se monta el perfil de usuario ni site-packages personales. Los imports externos no provisionados se registran como omitidos y nunca cuentan como aprobados.

El resultado del guest se trata como dato no confiable. El host comprueba el identificador de ejecución, el hash de configuración y el JSON de salida. La configuración Windows Sandbox es el control principal de aislamiento; la ausencia de ruta IPv4 por defecto en el guest es evidencia adicional. Si no llega un resultado válido o existe ruta por defecto, el gate no pasa.

No hay fallback a Docker, WSL, carpetas temporales o CI. GitHub Actions verifica el código y los mocks; no acredita un disco USB físico ni el aislamiento local.

## 6. Persistencia y recuperación

Estado: %LOCALAPPDATA%\OncoPrecision\G0\state.json.

El estado se asocia al commit y a la versión del orquestador. Cada etapa conserva estado y timestamp. Si cambia el commit, la ejecución anterior se archiva en history; no se borra la cuarentena ni un respaldo previo.

Los archivos con el mismo hash se reutilizan. Los destinos con contenido diferente no se sobrescriben.

## 7. Límites de seguridad

- El notebook original nunca se ejecuta.
- La extracción usa tokenización, ast.literal_eval, validación de bytes y ZIP.
- Ningún código heredado se ejecuta en el host Windows.
- El sandbox no recibe red, perfiles personales ni unidades del usuario.
- No se descargan datasets, DICOM, Mammo-MX ni dependencias desde Internet durante G0.
- No se entrena ni se generan datos sintéticos.
- Un test omitido por dependencia ausente mantiene G0 en INCOMPLETE.
- Una discrepancia de hash, un test fallido o evidencia contradictoria impiden crear el tag.

## 8. Integración Git

La implementación se desarrolla en sprint/G0-automation y se propone mediante PR hacia sprint/S0. No modifica main, no hace force-push, no fusiona el PR ni crea el tag durante la implementación.

El tag anotado G0 solo se crea cuando la aceptación local es PASS, el checkout está limpio y el commit coincide exactamente con el verificado.
