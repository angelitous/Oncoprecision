# ADR 0004 — Sin dependencias nuevas en runtime
**Estado:** propuesto. **Decisión:** solo biblioteca estándar; `pytest` en desarrollo; `pydicom` como extra opcional.
**Motivo:** la directiva exige justificar cada librería frente al stack existente (desconocido aquí). Perfiles en JSON (no YAML) para no depender de PyYAML.
**Revisar:** al reconciliar con tu repo, sustituir por tus utilidades equivalentes si ya existen.
