# Dataset source adapters — CBIS-DDSM and INbreast

## Scope

This implementation adds source-specific audit/import behavior, not a generic shortcut to model training. Both adapters are registered in the source catalog as IMPLEMENTED_AUDIT_ONLY.

The commands read local source files and produce privacy-minimized audit indexes outside the repository. They do not download datasets, create a valid participant identity crosswalk, authenticate rights/DUA or ethics records, generate canonical annotation manifests, train a model, or grant clinical authorization.

## Shared safety and provenance

The shared module rejects:
- data roots, input tables, crosswalks or output files inside the repository;
- absolute or traversal source paths and symlinked source files;
- non-MG DICOM, missing PatientID/SOPInstanceUID or invalid image dimensions;
- ambiguous normalized CSV headers, missing source columns and incomplete participant crosswalks.

Each file is SHA-256 hashed. Raw patient identifiers and source directory paths are used only in local joins and are not included in the returned source index; source path references are opaque SHA-256 digests of the relative path. The externally supplied patient-group HMAC must be 64 lowercase hexadecimal characters and must be consistent across all identifiers mapped to the same participant. This does not authenticate the custodian, HMAC secret, or real-world identity linkage.

## CBIS-DDSM

### Required source files

Provide four distinct CSVs from one pinned TCIA release:
- mass_case_description_train_set.csv
- mass_case_description_test_set.csv
- calc_case_description_train_set.csv
- calc_case_description_test_set.csv

The required columns are patient_id, left or right breast, image view, abnormality id, abnormality type, assessment, pathology, image file path, cropped image file path and ROI mask file path.

The data root must contain every referenced full image, crop and ROI-mask DICOM. The crosswalk CSV must contain:
- source_patient_id
- dicom_patient_id
- patient_group_hmac_sha256

Each row maps a source participant key and one DICOM PatientID to the same stable participant HMAC. Every referenced full, crop and mask PatientID must resolve and all three must agree.

### Crop and mask role reconciliation

Some distributed CBIS description tables have path-role issues. The importer inspects both candidate crop and ROI-mask pixel arrays:
- A mask candidate must have exactly two unique values, including zero.
- Exactly one of the two paths must satisfy that binary-mask rule.
- If the CSV columns are reversed, the adapter swaps the effective roles and records CROP_AND_MASK_COLUMNS_SWAPPED_BY_BINARY_PIXEL_EVIDENCE.
- If both or neither look like a binary mask, the importer stops with CBIS_CROP_MASK_ROLE_AMBIGUOUS.

This is a conservative source-role check, not proof that a binary image is an expert contour or that its mask semantics are clinically valid.

### Coordinates and labels

The source mask's foreground bounding box is recorded in ROI_MASK_DICOM_PIXEL_GRID. Crop and mask grid equality does not prove the crop's origin in the full mammogram. The importer separately evaluates whether the mask geometry matches the full image, the crop, or neither; it does not silently transform or promote the box. Source-relative paths are represented by SHA-256 digests so participant IDs embedded in directory names are not exposed.

Pathology and BI-RADS assessment are retained as source fields. They are not automatically attached to every lesion or every image as an adjudicated pathology reference. Exact lesion/image/participant/specimen linkage remains a separate evidence task.

### Command

```powershell
oncoprecision-source audit-cbis-ddsm `
  --data-root "D:/OncoPrecisionData/CBIS-DDSM" `
  --crosswalk "D:/OncoPrecisionData/private/cbis-patient-crosswalk.csv" `
  --mass-train-csv "D:/OncoPrecisionData/CBIS-DDSM/mass_case_description_train_set.csv" `
  --mass-test-csv "D:/OncoPrecisionData/CBIS-DDSM/mass_case_description_test_set.csv" `
  --calc-train-csv "D:/OncoPrecisionData/CBIS-DDSM/calc_case_description_train_set.csv" `
  --calc-test-csv "D:/OncoPrecisionData/CBIS-DDSM/calc_case_description_test_set.csv" `
  --output "D:/OncoPrecisionData/audit/cbis-ddsm-import-index.json"
```

## INbreast

### Required source files

Provide:
- A directory containing the source DICOM MG images.
- A directory containing the original OsiriX XML property-list annotation files.
- A crosswalk CSV with dicom_patient_id and patient_group_hmac_sha256.

### XML structure and parsing

The parser supports the source plist structure with Images, NumberOfROIs, ROIs, Name, NumberOfPoints and Point_px. The vertices are parsed as numeric x/y pairs and retained in their original order and values. The parser requires one source Images container per XML file and verifies both NumberOfROIs and each ROI's NumberOfPoints. Declared ROI and point counts must match the parsed records. Points outside the DICOM image grid are rejected.

The Center field is not used as a polygon or image coordinate. XML polygons are not rasterized or rounded and are not declared to have a verified coordinate origin or axis orientation. Pectoral muscle remains an anatomy contour; it is not relabeled as a lesion.

### DICOM/XML correspondence

The importer permits an exact filename stem, or a unique DICOM stem beginning with the XML case stem followed by an underscore or hyphen. This accommodates source distributions in which a DICOM filename has an additional acquisition token. More than one candidate is ambiguous and blocks the import. No XML may map to multiple DICOMs, and orphan XML files block the import.

An image without an XML contour remains UNKNOWN. It is never converted to KNOWN_NEGATIVE merely because a matching XML annotation is absent. DICOM and XML source paths are represented only by SHA-256 path digests in the output index.

### Command

```powershell
oncoprecision-source audit-inbreast `
  --dicom-dir "D:/OncoPrecisionData/INbreast/AllDICOMs" `
  --xml-dir "D:/OncoPrecisionData/INbreast/AllXML" `
  --crosswalk "D:/OncoPrecisionData/private/inbreast-patient-crosswalk.csv" `
  --output "D:/OncoPrecisionData/audit/inbreast-import-index.json"
```

### Current blockers

INbreast remains blocked by an unpinned local release, unresolved written reuse rights and unverified DICOM/XML coordinate semantics. The reviewed literature's description of histological confirmation does not establish the lesion-to-image-to-specimen mapping needed for pathology-supervised labels.

## Catalog and training boundary

CBIS-DDSM and INbreast profiles use IMPLEMENTED_AUDIT_ONLY. The catalog never treats an importer as a training adapter. An unpinned or UNKNOWN release is blocked even if an AIME record repeats the same unpinned version token.

Neither source importer currently produces:
- a canonical reader-adjudicated spatial detection manifest;
- a dual-reader adjudicated canonical mask manifest;
- a verified patient-level split;
- a training-ready task/dataset admission.

The source audit index is an intermediate provenance artifact. Canonical targets must be generated only after independent review of source semantics, annotation scope, patient linkage, rights, AIME admission, coordinate transforms and negative-label policy.

## Synthetic verification boundary

Automated tests use synthetic DICOM objects, CSV tables and plist/XML fixtures. They verify parsing, path safety, count reconciliation, source-role resolution and fail-closed behavior. They do not demonstrate that a real cohort is complete, legal to use, patient-linked, clinically representative, or suitable for a specific training task.

## External source references

- CBIS-DDSM on TCIA: https://www.cancerimagingarchive.net/collection/cbis-ddsm/
- INbreast primary publication DOI: https://doi.org/10.1016/j.acra.2011.09.014
- Public INbreast OsiriX parser example: https://github.com/itzortzis/INBreast_XML_parser
- Mammography dataset survey: https://doi.org/10.3390/jimaging9050095
