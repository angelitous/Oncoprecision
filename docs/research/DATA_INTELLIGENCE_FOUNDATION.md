# Data Intelligence & Dataset Foundation

## Purpose

The unified data catalog is the admission and discovery layer above the existing AIME intake, source-specific adapters, canonical annotation manifests and task compatibility registry. It does not replace those systems or download datasets.

The decision path is intentionally fail-closed:

1. Resolve the dataset source profile and pinned source/release.
2. Verify the dataset-to-task pair in `task_dataset_compatibility.json`.
3. Require a source-specific adapter that can produce the target task's canonical representation.
4. Require an accepted AIME `DatasetRecord` covering rights, authorization, consent/ethics and de-identification.
5. Require every source- and task-specific evidence gate as the literal boolean `true`.
6. Only then return `READY_FOR_TASK_ADAPTER` (or `EXPLORATORY_ONLY` where that is the declared scope).

A source listed as a candidate is not automatically usable. A ready data gate is not proof of model performance or clinical authorization.

## Current source disposition

| Dataset | Source and access | Annotation/reference semantics | Adapter disposition |
|---|---|---|---|
| Mammo-MX | Zenodo 17740027; public record; CC BY 4.0 recorded | BI-RADS assessment B0-B6 and density D1-D4 are separate image-level reader labels. No pixel tissue masks. Biopsy evidence is a subset only. | Existing source audit supports density and exploratory composition routes after complete admission and patient split gates. |
| VinDr-Mammo | PhysioNet v1.0.0; restricted access; registered users must sign the dataset DUA; Restricted Health Data License 1.5.0 | Reader-localized findings/boxes are not pathology. Missing finding annotations remain UNKNOWN unless explicit negative evidence exists. | Existing adapter is audit-only for task execution because the public study/exam linkage does not establish longitudinal patient identity. |
| CBIS-DDSM | TCIA collection v1 (updated 2017-09-14); NBIA Data Retriever; collection files list CC BY 3.0 | Digitized-film DICOM, mass/calcification ROI and cropped series, bounding boxes, and selected training pathology fields. TCIA reports 1,566 participants but 6,671 DICOM PatientIDs; the participant crosswalk is mandatory. Original ROI locations are not precise contours for every finding type. | Source-specific importer and annotation adapter not implemented; blocked from training. |
| INbreast | Dataset published by Hospital de São João; exact release/access workflow and written reuse terms require confirmation; no specific license identified in the reviewed literature | 410 full-resolution FFDM DICOM images with OsiriX XML polygon annotations for mass, calcification, asymmetry and distortion; not tissue-component masks. Coordinate and image-to-case mapping must be verified. | Source-specific importer and XML adapter not implemented; blocked from training. |
| Local expert masks | Requires local institutional authorization | Whole-breast, pectoral, tissue-component and lesion annotations are distinct targets. | Existing canonical mask-artifact pipeline can validate supplied adjudicated mask artifacts; it does not create them. |
| Phantom repeat blocks | Requires approved physical protocol and traceable acquisition | Independent acquisition-block measurements, not patient-image labels. | Physical QA workflow; not an ML training dataset. |

## Semantics that must not be merged

- BI-RADS assessment, BI-RADS density, lesion boxes, lesion contours, lesion masks, whole-breast masks, pectoral masks, tissue-component masks and histopathology are different references.
- `POSITIVE`, `KNOWN_NEGATIVE` and `UNKNOWN` are separate spatial annotation states. Missing boxes do not create background labels.
- A case-level pathology value cannot be copied onto every lesion without exact lesion/specimen linkage.
- A digitized-film image is not an interchangeable native-FFDM sample. Keep the domain explicit in splits and evaluation.
- Study ID, series ID or image ID is not a verified patient identifier unless the source documentation and mapping prove it.
- For CBIS-DDSM, resolve the participant crosswalk before patient-level HMAC grouping. Splitting on its DICOM PatientID can leak a participant across folds.

## Import and preparation order

The current AIME directory intake performs file hashing, exact-content duplicate accounting, pseudonymous hierarchy generation, DICOM technical inspection and governance reporting. Source-specific adapters then reconcile labels/annotations to image records. The canonical spatial and mask manifests validate annotation states, evidence hashes, coordinates/artifacts and patient-group HMACs.

The required preparation order is:

`source inventory → rights/access review → AIME admission → DICOM/image audit → source annotation audit → patient identity reconciliation → patient split → crops/tiles/augmentation → task adapter`

No crop, tile, patch, resampling cache or augmentation may be generated before patient-level partitions are frozen. Derived artefacts must retain the parent image hash, transform/version, parameters and inverse spatial mapping. Keep research data, crosswalks, keys and run artifacts outside Git.

## Commands

Install the project in editable mode and run the catalog:

```powershell
py -3 -m pip install -e ".[dev]"
oncoprecision-data catalog
```

Evaluate a specific task/dataset pair. The dataset record is a JSON serialization of an AIME `DatasetRecord`; evidence keys must have boolean values, and only literal `true` satisfies a gate.

```powershell
oncoprecision-data eligibility `
  --task bcqe-reader-density-agreement `
  --dataset mammo-mx-17740027 `
  --dataset-record "D:/OncoPrecisionData/registry/mammo-mx-17740027.json" `
  --evidence-json "D:/OncoPrecisionData/registry/mammo-mx-evidence.json"
```

An exit code of 0 means `READY_FOR_TASK_ADAPTER` or `EXPLORATORY_ONLY`. Exit code 2 means the request is blocked or still needs evidence. The JSON report provides the missing gates and the reason. This command does not download a dataset or authenticate external evidence.

Existing import commands remain authoritative for actual intake:

```powershell
oncoprecision intake --input-dir "D:/OncoPrecisionData/<dataset>" --dataset-record "D:/OncoPrecisionData/registry/<dataset>.json" --registry "D:/OncoPrecisionData/registry/datasets.json" --output-dir "D:/OncoPrecisionData/runs/<intake-run>" --identity-key-env ONCOPRECISION_IDENTITY_KEY
```

Use the source-specific Mammo-MX or VinDr-Mammo audit command/adapter before a task manifest is produced. Use the canonical spatial and mask commands to validate annotation manifests and create patient-group splits. Do not treat a generic DICOM intake report as annotation or task readiness.

## Acceptance evidence and known gaps

The catalog validates that every compatibility-registry dataset has exactly one source profile, each task/dataset pair resolves, and all use gates are fail-closed. Synthetic tests verify the software contract only.

CBIS-DDSM and INbreast now have source-specific audit/import adapters, but neither is training-ready. CBIS reconciles the four description CSV roles, referenced full/cropped/ROI-mask DICOMs and a custodian-prepared participant-to-DICOM crosswalk. ROI geometry is preserved on its own DICOM grid; the importer never projects a crop-grid bounding box to the full mammogram. INbreast pairs exact or unique base-stem DICOM/XML matching with suffixes, parses source OsiriX plist polygons and preserves their vertices without assuming coordinate origin or axis orientation; absent XML remains UNKNOWN, never KNOWN_NEGATIVE. Both emit privacy-minimized source audit indexes, not canonical spatial or mask manifests. Their catalog status is IMPLEMENTED_AUDIT_ONLY and training is blocked. INbreast is additionally blocked until a pinned release is verified. VinDr-Mammo remains audit-only until a legitimate patient-level linkage strategy is demonstrated. Synthetic fixtures test the software contract only; no real source cohort was imported, rights-admitted, or trained.


## Source-audit references

The source profile registry binds every external source to one or more reviewed records in `source_audit_registry.json` and checks that the profile's primary URL/identifier matches the source record. Browser-reviewed records explicitly have no raw-response digest; the catalog does not fabricate one.

CBIS-DDSM participant identity is a participant-level concept, not the DICOM `PatientID` value: TCIA documents 1,566 participants but 6,671 DICOM PatientIDs. The source page also cautions that original ROI annotations indicate general lesion position, not precise segmentation for every finding; mass ROI refinement does not establish a uniform calcification contour reference.

For INbreast, the reviewed literature describes 410 DICOM images and OsiriX XML polygons, and reports that the authors did not provide a specific license. The registry therefore keeps license/reuse terms unresolved pending written source confirmation. Do not infer commercial, derivative-work or redistribution rights from the dataset being described as freely accessible.

VinDr-Mammo's current v1.0.0 PhysioNet page says registered users must sign the project-specific DUA and identifies the Restricted Health Data License and DUA 1.5.0. The catalog records this as restricted registered-user access, not open or credentialed access. Its research/educational use scope is not an authorization for commercial deployment.

The catalog links source metadata but does not authenticate DUA signatures, legal terms, patient crosswalks, annotations or local ethics/authorization. These must be reviewed and evidenced independently.


## Source-specific importer audit commands

After source access and local authorization, place downloaded source files, crosswalks and output manifests outside the Git working tree. The supplied crosswalk must be custodian-reviewed and map raw DICOM PatientID values to stable, privacy-preserving patient-group HMAC-SHA256 values. The importer checks mapping consistency but cannot prove how the HMAC key was generated or whether the crosswalk is clinically correct.

CBIS-DDSM:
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

INbreast:
```powershell
oncoprecision-source audit-inbreast `
  --dicom-dir "D:/OncoPrecisionData/INbreast/AllDICOMs" `
  --xml-dir "D:/OncoPrecisionData/INbreast/AllXML" `
  --crosswalk "D:/OncoPrecisionData/private/inbreast-patient-crosswalk.csv" `
  --output "D:/OncoPrecisionData/audit/inbreast-import-index.json"
```

CBIS CSV paths are resolved relative to the data root and must correspond to files from one pinned TCIA release. The local crosswalk must contain source_patient_id, dicom_patient_id and patient_group_hmac_sha256. INbreast crosswalk headers are dicom_patient_id and patient_group_hmac_sha256. Raw IDs and original source files are not written into Git.

The importer output is deliberately not sufficient to create a canonical detector or segmentation manifest. CBIS source ROIs are not treated as precise reader-adjudicated contours; cropped and mask coordinate frames are not projected into the original image without a verified transform. INbreast OsiriX polygon origin/orientation must be reconciled against source DICOM samples before coordinates can enter canonical spatial contracts. Single-source XML contours are not dual-reader adjudicated masks. Pathology remains separately blocked until finding/image/patient/specimen linkage is verified.
