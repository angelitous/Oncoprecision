# Source retrieval and audit policy

## Purpose

The Research OS separates source identity, reviewed content, license/DUA terms and authority to use patient data. A public URL/DOI does not prove clinical truth, license sufficiency or local permission.

## Current source audit

The machine-readable ledger docs/research/registry/source_audit_registry.json links each external source to an evidence ID. Records include canonical reference/identifier, version/date, publisher domain, review depth, retrieval state, rights status, claim scope and limitations.

Seed entries are marked BROWSER_REVIEWED_NO_RAW_HASH with null content digest because exact publisher response bytes were not fetched and preserved. This avoids inventing a byte hash. The bounded retriever can calculate an exact response hash for future metadata pages, but does not retain the page body.

## Dataset-specific interpretation

- Mammo-MX: Zenodo metadata lists CC BY 4.0 and DICOM/BI-RADS/density labels. This is not local institutional authorization or pixel-privacy clearance. The 2026 evaluation paper describes biopsy only for a subset of high-risk cases; non-biopsied lower-risk cases cannot be treated as pathology-negative.
- VinDr-Mammo: reader double-read/arbitrated boxes support localization research under its credentialed DUA. PhysioNet terms prohibit re-identification and sharing access; the paper states pathology ground truth is absent. Missing annotations are not automatically known negatives.
- CBIS-DDSM: useful only as a secondary legacy benchmark after case-level license/annotation audit; digitized film differs from native FFDM.
- Physics standards: DICOM defines image-object semantics; IAEA HHS No. 47 describes advisory conventional mammography QC methods; IEC 62220-1-2 describes a mammography detector DQE method; JCGM addresses uncertainty propagation. References do not prove physical accuracy of this software.



## Source-specific dataset findings (reviewed 2026-12-14)

The source records below are **metadata/evidence review**, not dataset ingestion, raw-file hashing, AIME admission or legal advice. Seed source records remain BROWSER_REVIEWED_NO_RAW_HASH; their source_content_sha256 is intentionally null because the exact publisher response bytes were not retained.

### Mammo-MX — Zenodo v1.0.0

Primary source: https://zenodo.org/records/17740027 — DOI 10.5281/zenodo.17740027.

The record identifies 3,368 patients and 13,659 mammography examinations from Jalisco screening campaigns (2023–2024), stored as DICOM. The release contains Metadata.csv, six BI-RADS archive groups B0/B1/B3/B4/B5/B6 and seven B2 parts; the record size is 74.6 GB. File naming embeds a six-digit patient key, laterality, CC/MLO view, BI-RADS B0–B6 and density D1–D4. DICOM headers include technical acquisition parameters such as source-to-patient distance, mAs, compression force, relative X-ray exposure, entrance dose and exposure time. The Zenodo record lists CC BY 4.0.

**Permitted research role (subject to local AIME):** reader-density agreement/classification and exploratory unsupervised composition experiments. D1–D4 remain reader-density labels, not pixel tissue masks. BI-RADS B0–B6 is a separate assessment field. The study-level six-digit key must be pseudonymized locally before patient grouping; do not copy it into Git. The record's CC BY 4.0 statement does not replace local privacy, institutional authorization, permitted-purpose and data-handling review.

### VinDr-Mammo — PhysioNet v1.0.0

Primary sources: https://physionet.org/content/vindr-mammo/1.0.0/ and https://www.nature.com/articles/s41597-023-02100-7 — DOI 10.13026/br2v-7517 / 10.1038/s41597-023-02100-7.

The release describes 5,000 four-view examinations (20,000 DICOM images), breast-level_annotations.csv, finding_annotations.csv, and metadata.csv. The annotation schema exposes study_id, series_id, image ID, laterality, view, breast BI-RADS/density and finding bounding boxes. The publication describes independent double reading and third-reader arbitration for disagreements. The official PhysioNet page labels the dataset **Restricted Access**: registered users must sign the project-specific Restricted Health Data Use Agreement 1.5.0. This is not the distinct PhysioNet Credentialed access category.

**Permitted research role (subject to signed DUA and local AIME):** reader-localization box research after source-specific annotation and negative-policy audit. The source publication states pathology-confirmed ground truth is absent. study_id is an exam/study identifier, not proof of longitudinal patient identity; no cross-study patient split may be created from it. An absent box is not a known negative, and BI-RADS 2 without a box remains UNKNOWN. The current VinDr detector adapter therefore stays PARTIAL_NOT_EXECUTABLE.

### CBIS-DDSM — TCIA

Primary sources: https://www.cancerimagingarchive.net/collection/cbis-ddsm/ and https://www.cancerimagingarchive.net/data-usage-policies-and-restrictions/ — DOI 10.7937/K9/TCIA.2016.7O02S9CY. TCIA public-access information records CC BY 3.0 terms.

The collection is a curated subset of DDSM, whose underlying mammography is digitized screen-film. CBIS images were decompressed and converted to DICOM; that file-format conversion does not make the acquisition native FFDM. TCIA reports 1,566 actual participants and 10,239 images, represented by 6,671 DICOM PatientIDs. Several DICOM PatientIDs can refer to one participant, so the verified participant crosswalk is mandatory before patient-level partitioning. The source describes ROI/localization annotations and selected training pathology metadata; broad location ROIs are not precise contours for every finding.

**Permitted research role (subject to case-level audit):** secondary legacy detection/localization and carefully selected pathology research. Each pathology reference must map to the exact lesion, image and participant/specimen; participant-level pathology must not be copied to all findings. Domain shift from digitized film must be reported and not hidden in aggregate performance.

### CBIS-DDSM metadata adapter (implemented 2026-12-14)

The adapter `oncoprecision.datasets.cbis_ddsm.audit_cbis_ddsm_metadata` and `scripts/cbis_ddsm.py` now validate the four TCIA case-description tables (mass/calcification × train/test), hash the exact CSV files, derive keyed participant HMACs from the source participant token and check participant overlap across source train/test tables. Source-test annotation/pathology fields are not parsed and no DICOM, crop or ROI-mask bytes are opened.

This is explicitly **METADATA_AUDIT_ONLY**. It does not prove the participant-to-DICOM PatientID crosswalk, DICOM file/pixel integrity, ROI coordinate semantics, precise reader contour truth or lesion-to-specimen pathology linkage. It therefore does not make CBIS-DDSM training-eligible. The film-derived acquisition domain remains separate from native FFDM.

### INbreast OsiriX XML audit adapter (implemented 2026-12-14)

The metadata-only adapter `oncoprecision.datasets.inbreast.audit_inbreast_xml_metadata` and CLI `scripts/inbreast.py` validate the source OsiriX/Plist structure, declared ROI counts, finding types and `Point_px` arrays, and hash the XML/SOP identifiers without persisting raw image identifiers. It does not open DICOM pixels, rasterize masks or infer coordinate orientation.

The source paper reports 115 cases and 410 FFDM images with specialist XML contours; the reviewed FAIR paper reports no specific dataset licence terms. Thus the adapter status is `IMPLEMENTED_METADATA_AUDIT_ONLY`, but training remains blocked until written rights/authorization, source-release pinning, XML-to-DICOM SOP mapping, patient-level follow-up grouping, pixel-grid coordinate semantics, known-negative policy and exact lesion/specimen linkage are independently verified. `Center` is not used as a coordinate source.

### INbreast — original dataset publication and FAIR review

Primary sources: https://pubmed.ncbi.nlm.nih.gov/22078258/ and https://www.nature.com/articles/s41597-023-02430-6 — DOI 10.1016/j.acra.2011.09.014 and 10.1038/s41597-023-02430-6.

The original publication describes 115 cases and 410 full-field digital mammography images in DICOM, with specialist contours supplied in XML. The FAIR review reports polygonal OsiriX XML annotations for masses, calcifications, asymmetries and architectural distortions, and states that the authors did not provide specific licensing terms.

**Permitted research role (candidate only):** spatial localization and potential contour-segmentation audit after DICOM/XML coordinate semantics, participant linkage and exact image mapping are verified. The review's statement that data were made available to researchers and commercial vendors is not a standard license or permission to redistribute. Obtain written rights-holder terms before commercial training/deployment; no malignancy endpoint is admitted without exact lesion/specimen linkage.

### Admission rule remains unchanged

A source's public availability, DUA version, license label or paper does not itself create an AIME ACCEPTED record. Each local intake must still bind exact source version/files, rights evidence, patient/linkage semantics, privacy/de-identification review, institutional authorization, permitted research purpose and task-specific reference standard. No patient image, identifier, archive or DUA credential is stored in Git.

## Controlled metadata retrieval

    oncoprecision research retrieve-source --url https://pubmed.ncbi.nlm.nih.gov/42813998/ --output-json .oncoprecision/source-metadata.json

The command requires HTTPS and a publisher-domain allowlist, checks redirect targets, limits response to 2 MiB and accepts only HTML/JSON/XML/text metadata. It refuses PDFs, DICOM, images and bulk dataset content. It records the exact fetched response SHA-256 but does not retain the body. Retrieval is not full-text or dataset ingestion.

A human reviewer must reconcile canonical identifier, source claim/scope, version/date, rights state, review depth and limitations into the registries. Retrieval never self-certifies evidence or automatically admits data.
