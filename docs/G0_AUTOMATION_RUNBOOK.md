# OncoPrecision G0 — runbook operativo

## Ejecución normal

Después de integrar el PR de automatización en sprint/S0, abre el checkout local actualizado y ejecuta una sola vez:

    scripts\Close-G0.bat

El lanzador valida Git, actualiza la rama mediante fast-forward y llama al orquestador. No utiliza PowerShell ni ejecuta el notebook original. La consola conserva la salida y el orquestador escribe un log en %LOCALAPPDATA%\OncoPrecision\G0\logs.

## Intervención manual indispensable

### 1. No existe almacenamiento externo

Salida esperada:

    MANUAL_REQUIRED=CONNECT_EXTERNAL_STORAGE
    G0_GATE=INCOMPLETE

Conecta un disco USB/IEEE1394/SD elegible con al menos 128 MiB libres y vuelve a ejecutar el mismo BAT. No copies archivos ni elijas rutas manualmente. Si hay varios discos compatibles, la consola muestra una lista breve y solicita un solo número.

El sistema no acepta rutas del mismo disco, red, volúmenes compuestos o dispositivos sin identidad física verificable.

### 2. Expulsión del respaldo

Después de un respaldo validado se indica:

    MANUAL_REQUIRED=SAFE_EJECT_AND_DISCONNECT

Utiliza la opción de Windows para expulsar de forma segura el dispositivo. Cuando Windows confirme la expulsión y la unidad ya no esté montada, presiona Enter en la consola. Si la unidad continúa montada, el respaldo permanece INCOMPLETE. Los archivos y hashes ya escritos se conservan.

### 3. Windows Sandbox no está habilitado

Si Windows Sandbox está deshabilitado, el sistema no cambia características de Windows ni reinicia el equipo por su cuenta. Habilita la característica desde Activar o desactivar las características de Windows o desde DISM en una consola administrativa y reinicia cuando Windows lo solicite. Después vuelve a ejecutar el BAT.

Windows Sandbox requiere una edición compatible y virtualización disponible. En Windows Home, si el backend no existe, el sistema se detiene; no usa Docker ni WSL como sustituto.

## Reanudación

Vuelve a ejecutar scripts\Close-G0.bat después de resolver el bloqueo. El orquestador reutiliza la cuarentena y hashes que coincidan. No elimina una cuarentena previa ni sustituye archivos recuperados por contenido diferente.

Estado local: %LOCALAPPDATA%\OncoPrecision\G0\state.json  
Evidencia local: %LOCALAPPDATA%\OncoPrecision\G0\evidence\  
Logs locales: %LOCALAPPDATA%\OncoPrecision\G0\logs\

No adjuntes informes que contengan rutas locales a GitHub. La evidencia permanece fuera del repositorio.

## Códigos de salida

| Código | Significado |
|---:|---|
| 0 | G0 PASS y tag remoto G0 verificado |
| 10 | INCOMPLETE; intervención o dependencia pendiente |
| 20 | FAIL; discrepancia crítica o ejecución fallida |

## Límites

No se descarga Mammo-MX. No se ejecuta el notebook ni entrenamiento. No se modifican datos de investigación. CI no puede acreditar la existencia de un disco USB físico ni un Windows Sandbox local.
