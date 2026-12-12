# ADR-0002 — Plataforma bimotor, tesis doble y despliegue híbrido

- **Estado:** ACEPTADA por decisión explícita del fundador; implementación condicionada a gates.
- **Fecha:** 2026-12-11.
- **Contexto:** el proyecto necesita desarrollar una tesis científicamente defendible y una infraestructura reutilizable para una futura empresa. El repositorio heredado contiene un notebook exportado con módulos y paquetes embebidos; S0 registró defectos y controles pendientes.
- **Decisiones:**
  1. Tesis: desarrollar detección/localización de hallazgos y clasificación de malignidad como tareas distintas, con referencias distintas. La detección requiere anotaciones espaciales; malignidad requiere linkage histopatológico verificable.
  2. Producto: dos motores compartidos por una infraestructura común: Detection Intelligence y Validation & Assurance Intelligence.
  3. Mercado: México es el primer entorno de colaboración y validación; interoperabilidad y arquitectura preparadas para expansión internacional.
  4. Despliegue: híbrido, con inferencia local y plano de gestión opcional; PHI/imágenes no se exportan por defecto.
  5. Estrategia tecnológica: reutilizar pydicom, PyTorch, MONAI y baselines de segmentación/detección; desarrollar como propiedad del producto la caracterización de dominio, integridad ROI, QC transversal, trazabilidad y evaluación risk-aware.
  6. Preservación: no modificar main ni sustituir el notebook legado; S0 se mantiene como base hasta cerrar G0.
- **Consecuencias:**
  - La tesis puede generar evidencia y modelos que alimenten la plataforma, pero no es equivalente a validación clínica.
  - El motor de aseguramiento no puede inferir que no existe cáncer por ausencia de alertas; detecta condiciones de riesgo, no garantiza cero falsos negativos.
  - Se requieren datasets con anotación espacial para detección y datos patológicos enlazados para malignidad; BI-RADS no se interpreta como histopatología.
  - La evaluación se divide por paciente y conserva un test externo congelado.
  - La primera demo será exclusivamente de investigación y no tomará decisiones clínicas.
- **Dependencias/gates:** G0 sigue INCOMPLETE; S1 de implementación está condicionado a la cuarentena local, backup y sandbox descritos en `docs/forensics/g0-extraction.md`. G1–G6 deben completarse antes de iniciar entrenamiento según `docs/STATE.md`. La decisión estratégica no elimina esos gates.
- **Alternativas rechazadas:** detector único con ROI como filtro obligatorio; un clasificador BI-RADS presentado como malignidad; aprendizaje automático no supervisado en producción; despliegue cloud-first con PHI; reconstruir desde cero el código legado antes de comprobar equivalencia.
