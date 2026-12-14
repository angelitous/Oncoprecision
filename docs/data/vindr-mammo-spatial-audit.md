# VinDr-Mammo spatial annotation audit (research-only)

## Purpose and scope

VinDr-Mammo is a credentialed source candidate for **reader-annotated spatial localization**, not histopathology. The source describes 5,000 mammography examinations and 20,000 conventional FFDM images, with four standard views per examination. Its package contains breast-level_annotations.csv, finding_annotations.csv, metadata.csv and a DICOM image tree. The public annotation schema exposes encoded study_id and image_id values, but no verified longitudinal patient identifier. Do not treat the study/exam key as proof of patient-level identity or split isolation. See [PhysioNet VinDr-Mammo v1.0.0](https://physionet.org/content/vindr-mammo/1.0.0/) and the data descriptor in Scientific Data (2023): https://doi.org/10.1038/s41597-023-02100-7.

The adapter in src/oncoprecision/datasets/vindr_mammo.py performs source/annotation auditing only. It does **not** train a detector, generate FROC performance, claim pathology labels, or release test annotations.

## Reference semantics

finding_annotations.csv supplies reader boxes and finding categories. The source paper reports double reading with arbitration. BI-RADS 2 findings were not marked; only finding assessments BI-RADS 3, 4 and 5 were annotated by boxes. Therefore:

- an image with one or more audited source boxes is POSITIVE_READER_SPATIAL_ANNOTATION;
- no box plus an explicit breast-level BI-RADS 1 is retained as a **known-negative candidate**;
- no box plus BI-RADS 2, 3, 4 or 5 remains UNKNOWN_NO_SPATIAL_BOX and is never silently converted to negative;
- a finding box remains a reader-localization reference, not a pathology diagnosis. A single finding may be marked in more than one view, but the source did not capture a lesion-link identifier across views.

Box coordinates are preserved in source pixel coordinates. The adapter checks finite values, positive extent and image bounds but does not infer inclusive/exclusive edge semantics; this is recorded as an unresolved limitation until independently visually verified.

## Access and governance gates

Before running the audit, obtain the credentialed PhysioNet dataset access and sign the applicable Data Use Agreement. The source is under the PhysioNet Restricted Health Data License and DUA 1.5.0. The dataset publisher's ethics and de-identification process do not replace local institutional authorization or privacy review.

Create an AIME DatasetRecord with dataset_id=vindr-mammo and version=1.0.0; it must reach ACCEPTED after the responsible local review. Create a separate local DUA attestation document with exactly these fields:

~~~json
{
  "schema_version": "1.0",
  "dataset_id": "vindr-mammo",
  "dataset_version": "1.0.0",
  "access_verified": true,
  "dua_version": "1.5.0",
  "dua_evidence_reference": "local://approved-dua-evidence",
  "credential_evidence_reference": "local://credential-evidence",
  "verified_on": "YYYY-MM-DD",
  "verified_by_role": "reviewer role"
}
~~~

The evidence references must resolve to real local governance/access evidence. Do not set access_verified=true just to make the software proceed. The runner does not perform the PhysioNet credentialing process and cannot independently verify the legal authenticity of those documents.

The identity key must be at least 32 bytes and is read from ONCOPRECISION_VINDR_IDENTITY_KEY. It is never accepted as a command-line argument or emitted into reports. It HMAC-pseudonymizes study_id as an **exam grouping key**, not a patient ID. It does not remedy the absent longitudinal patient linkage.

## Expected local folder

~~~text
<DATA_ROOT>/
  breast-level_annotations.csv
  finding_annotations.csv
  metadata.csv
  dataset_record.local.json
  dua_attestation.local.json
  images/
    <study_id>/
      <image_id>.dicom
~~~

The directory is a local controlled copy of the credentialed source. Do not commit it to Git or attach it to public CI artifacts.

## Run the audit

From the repository root in PowerShell:

~~~powershell
$env:ONCOPRECISION_VINDR_IDENTITY_KEY = "<same private HMAC key used for this local research workspace>"
py -3 scripts/vindr_mammo.py audit --data-root "D:/OncoPrecisionData/VinDrMammo" --dataset-record "D:/OncoPrecisionData/VinDrMammo/dataset_record.local.json" --dua-attestation "D:/OncoPrecisionData/VinDrMammo/dua_attestation.local.json" --output-dir "D:/OncoPrecisionRuns/VinDrMammo-Spatial-Audit"
~~~

The audit reads and hashes DICOM headers only for the published training split. It counts rows labelled test but does not interpret their finding fields or open/hash their DICOM files while the pathway protocol is DRAFT. The resulting JSON contains train-only source/image hashes, HMAC study groups, coordinates, annotation categories, negative/unknown status and explicit dataset limitations. The raw source identifiers, absolute paths and HMAC key are not written to the report.

## Why this still cannot train a detector

The source schema provides study/exam identity, not an independently verified stable patient identifier. The adapter therefore reports:

- patient_identity_status=NOT_AVAILABLE_IN_PUBLIC_ANNOTATION_SCHEMA
- grouping_unit=STUDY_EXAM_NOT_VERIFIED_PATIENT
- detector_training_eligible=false

The task remains PARTIAL_NOT_EXECUTABLE in the multi-pathway orchestrator even if the audit succeeds. Detector training needs a documented patient-level linkage source (or a protocol that explicitly justifies and limits exam-level inference), a patient-grouped partition, an audited known-negative policy, the required source/DUA/local governance evidence, a detector adapter, and a frozen protocol before test access. No model is trained by this command.

### Source references

- PhysioNet, [VinDr-Mammo v1.0.0](https://physionet.org/content/vindr-mammo/1.0.0/): files, access conditions, BI-RADS annotation scope and dataset split.
- Pham et al., VinDr-Mammo: A large-scale benchmark dataset for computer-aided diagnosis in full-field digital mammography, Scientific Data (2023), https://doi.org/10.1038/s41597-023-02100-7.
