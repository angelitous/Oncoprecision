# ADR 0001 — Adaptadores federados con contrato canónico
**Estado:** propuesto. **Decisión:** un adaptador por fuente que devuelve entidades canónicas con namespace; no hay `DataLoader` universal.
**Motivo:** las fuentes difieren en alcance de etiquetas, anotaciones y patología; uniformar la estructura de acceso sin uniformar la evidencia.
**Consecuencia:** un lector sin soporte devuelve `UNAVAILABLE`/`UNKNOWN`, nunca una lista vacía.
