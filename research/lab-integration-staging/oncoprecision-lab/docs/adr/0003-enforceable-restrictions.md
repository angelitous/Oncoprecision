# ADR 0003 — Restricciones ejecutables
**Estado:** propuesto. **Decisión:** cada `RestrictionCode` tiene un comprobador sobre `ExecutionRequest`; una aserción de importación lo exige.
**Motivo:** "condicional" sin mecanismo de cumplimiento es consejo, no control.
**Consecuencia:** los pipelines declaran lo que harán antes de invocar el motor; el motor nunca se llama si hay violaciones.
