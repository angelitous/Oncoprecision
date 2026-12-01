# Adquisición automática de Mammo-MX

**Estado:** herramienta de adquisición; no constituye validación clínica.  
**Uso previsto:** investigación. **NO ES DISPOSITIVO MÉDICO — NO PARA USO CLÍNICO.**

## Qué hace

\`scripts/acquire_mammo_mx.py\` conecta directamente con el registro público de Zenodo **17740027** y:

1. Verifica el ID, DOI, versión y licencia antes de descargar.
2. Selecciona solamente \`B0.zip\` y \`Metadata.csv\`; no descarga los 74.6 GB completos.
3. Comprueba los MD5 publicados por Zenodo y calcula SHA-256 local.
4. Reanuda archivos parciales con HTTP Range cuando el servidor lo permite.
5. Valida el CSV, exige \`ImageID\` único y no imprime identificadores.
6. Comprueba CRC del ZIP, rechaza rutas inseguras/symlinks y extrae candidatos DICOM.
7. Genera un manifiesto local sin rutas absolutas ni filas de pacientes.
8. Guarda los datos fuera del repositorio Git, en una carpeta persistente del sistema operativo.

Fuente: [Zenodo record 17740027](https://zenodo.org/records/17740027)  
DOI: [10.5281/zenodo.17740027](https://doi.org/10.5281/zenodo.17740027)  
Licencia declarada en el registro: CC BY 4.0.

## Ejecución

En Windows, puedes hacer doble clic en `scripts/Download-MammoMX.bat`. También puedes ejecutarlo desde la raíz del repositorio con PowerShell:

\`\`\`powershell
py -3 scripts/acquire_mammo_mx.py
\`\`\`

No hay que descargar ni arrastrar archivos manualmente. El script adquiere B0 y Metadata y extrae el piloto.

Destino predeterminado en Windows:

\`\`\`text
%LOCALAPPDATA%\\OncoPrecision\\datasets\\mammo_mx\\17740027
\`\`\`

Para usar otro disco:

\`\`\`powershell
$env:ONCOPRECISION_DATA_ROOT = "D:\\OncoPrecisionData\\MammoMX"
py -3 scripts/acquire_mammo_mx.py
\`\`\`

La ruta de datos debe permanecer fuera del repositorio. El programa lo rechaza si se configura dentro del checkout.

## Archivos locales esperados

\`\`\`text
MammoMX/
├── B0.zip
├── Metadata.csv
├── mammo_mx_acquisition_manifest.json
└── dicom/
    └── B0/
        └── ... candidatos DICOM extraídos ...
\`\`\`

El manifiesto contiene hashes, conteos y procedencia; no contiene los valores de \`ImageID\`, edades ni filas del CSV.

## Alcance y límites

- El scope por defecto es B0 + Metadata; no inicia descarga del resto de cohortes.
- MD5 se utiliza para comprobar la integridad contra el checksum publicado por Zenodo; SHA-256 se conserva como huella local fuerte.
- La detección de candidatos DICOM se basa en preámbulo DICOM o extensión reconocida. La lectura de headers con pydicom y la prueba de decodificación de PixelData pertenecen al siguiente gate; no se declaran aquí.
- La adquisición no entrena modelos, no genera datos sintéticos y no produce resultados clínicos.
- Los DICOM y Metadata nunca se guardan en Git ni en artefactos de CI.
- La disponibilidad de la fuente externa depende de Zenodo y de la conexión de red del equipo donde se ejecute.

## Pruebas locales offline

\`\`\`powershell
py -3 -m unittest discover -s tests -p "test_mammo_mx_acquisition.py" -v
\`\`\`

Las pruebas usan CSV/ZIP sintéticos y no contactan Zenodo.
