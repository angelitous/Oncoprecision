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
| VinDr-Mammo | PhysioNet v1.0.0; restricted access; registered user must sign the dataset DUA; Restricted Health Data License 1.5.0 | Reader-localized findings/boxes are not pathology. Missing finding annotations remain UNKNOWN unless explicit negative evidence exists. | Existing adapter is audit-only for task execution because the public study/exam linkage does not establish longitudinal patient identity. |
| CBIS-DDSM | TCIA collection; NBIA manifest/metadata download; collection files list CC BY 3.0 | Digitized-film images; mass/calcification ROI, masks/boxes and selected training pathology fields. Participant-level crosswalk is essential because multiple DICOM PatientIDs can represent one participant. | Source-specific importer and annotation adapter not implemented; blocked from training. |
| INbreast | Research access described in publication; explicit dataset license not identified in published review | DICOM and OsiriX XML lesion contours; not a tissue-component mask. Coordinate and image-to-case mapping must be verified. | Source-specific importer and XML adapter not implemented; blocked from training. |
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

This foundation does not yet complete CBIS-DDSM or INbreast ingestion. Their source-specific importers, participant/case crosswalk audits, annotation parsers and representative real-data tests remain required before either source can be used for task training. VinDr-Mammo remains audit-only until a legitimate patient-level linkage strategy is demonstrated. No real clinical cohort is admitted by the synthetic tests.
