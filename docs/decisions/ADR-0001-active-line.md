# ADR-0001 — Línea de código de referencia

- **Estado:** ACEPTADA COMO DECISIÓN PROVISIONAL DE BASELINE; no es release.
- **Fecha:** 2026-11-30.
- **Contexto:** el árbol conectado de `main` contiene un solo archivo Python exportado de Colab. El notebook integra fuentes Base64 para AIME/BCQE y payloads ZIP con paquetes MVP 0.1.0, 0.1.1, 0.1.2 y 0.1.3. No hay ramas/tags/releases alternativas en el repositorio inspeccionado.
- **Decisión:** congelar como baseline de comparación:
  1. `OncoPrecision_MVP_v0_1_3` para el motor de procesamiento.
  2. Los módulos AIME/BCQE incrustados en el notebook `oncoprecision_arp_aime_colab_v0_2.py` para ingesta, interfaz y piloto.
  3. Los artefactos 0.1.0–0.1.2 y la copia duplicada 0.1.1 se preservan como historial de comparación, no como línea activa.
- **Caveat de versión:** el `__init__.py` del ZIP llamado 0.1.3 declara `__version__ = "0.1.2"`. Hasta resolverlo no se declara versión semántica oficial ni se publica release.
- **No seleccionados:** no se encontró V2.x, V28–V38, FastAPI/FHIR/JWT/ONNX como implementación real, ni otra línea de código en las ramas/tags/releases accesibles de este repositorio. Esto no excluye repositorios externos o copias locales no conectadas.
- **Consecuencias:** el notebook y los payloads quedan congelados como legado; S1 los extraerá después de cuarentena/golden tests. No se reemplazará funcionalidad sin equivalencia demostrada.
- **Seguridad:** los blobs se tratan como contenido no confiable; no se ejecutan durante S0.
- **Uso previsto:** investigación y desarrollo exclusivamente; no diagnóstico, no uso clínico.
