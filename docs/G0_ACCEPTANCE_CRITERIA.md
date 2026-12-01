# OncoPrecision G0 — criterios de aceptación

G0 se evalúa como una conjunción de controles. No se permite convertir omisiones en PASS.

| Control | Condición PASS |
|---|---|
| source_integrity | Blob Git coincide en tamaño y SHA-256 con el manifiesto forense |
| static_extraction | Extractor existente termina con STATIC_EXTRACTION_PASS |
| quarantine_persisted | Todos los módulos, ZIP y miembros existen y sus hashes vuelven a coincidir |
| backup_physical_independence | Un solo disco externo identificado por volumen, extents, bus y serial; no es disco del sistema/repositorio |
| backup_content_integrity | Todos los archivos del manifiesto pasan read-after-write SHA-256 |
| backup_git_bundle | git bundle verify termina correctamente |
| backup_restore_test | Clon temporal del bundle recupera sprint/S0 y el commit esperado |
| backup_ejected | Expulsión segura confirmada y volumen ya no montado |
| sandbox_real | Windows Sandbox se lanzó y cerró con resultado asociado a la configuración de esta ejecución |
| sandbox_network_isolation | Networking deshabilitado en WSB y el guest no observa ruta IPv4 por defecto |
| sandbox_host_filesystem_isolation | Solo se montan input/runtime read-only y output exclusivo de ejecución |
| legacy_tests | Al menos un test se ejecuta; todos pasan y no hay tests omitidos |
| evidence_complete | Ocho informes JSON y SHA256SUMS.txt se escriben y verifican |
| git_integrity | sprint/S0, remoto esperado, commit identificado y worktree limpio |

## Estados

- PASS: todos los controles son verdaderos y no hay fallos críticos.
- INCOMPLETE: falta hardware, configuración, dependencia o evidencia. No se crea tag.
- FAIL: hash contradictorio, test fallido, aislamiento de red fallido o evidencia contradictoria. No se crea tag.

## Tag de cierre

El tag anotado G0 solo se crea y publica después de G0 PASS. El código comprueba que el tag no apunte a otro commit, no fuerza referencias y verifica el tag remoto. Si el push no puede verificarse, el estado del tag permanece INCOMPLETE y se puede reintentar sin sobrescribirlo.
