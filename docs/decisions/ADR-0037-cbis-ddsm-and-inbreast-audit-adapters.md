# ADR-0037 — CBIS-DDSM and INbreast source-audit adapters

**Status:** Accepted for source-audit implementation; task training remains blocked  
**Date:** 2026-12-14

## Context

The unified dataset catalog listed CBIS-DDSM and INbreast but had no source-specific importer. A generic DICOM reader is not sufficient: CBIS-DDSM has four case-description CSV roles and multiple DICOM representations per finding, while INbreast stores expert annotations in OsiriX property-list XML. Both have source-specific identity and annotation semantics that must be preserved before canonical spatial tasks may consume them.

## Decision

1. Implement a shared source-adapter safety layer for external-only data paths, safe relative-path resolution, symlink/traversal rejection, DICOM header checks, CSV normalization, source SHA-256 and privacy-minimized patient crosswalk lookup.
2. Implement a CBIS-DDSM source import index over mass/calcification train/test CSVs, full mammogram DICOMs, cropped DICOMs and ROI-mask DICOMs. Preserve the ROI mask pixel-grid bounding geometry and never infer a full-mammogram coordinate transform from crop equality alone.
3. Reconcile the CBIS crop/mask CSV columns only when exactly one file is demonstrably binary (two unique pixel values including zero) and the other is not. Record any role correction. Reject ambiguous role assignment rather than guess.
4. Require all three referenced CBIS DICOM PatientIDs (full, crop and ROI mask) to map through an externally prepared participant-to-DICOM crosswalk to the same patient-group HMAC. The adapter validates shape and mapping consistency but does not generate or authenticate the crosswalk or its key provenance.
5. Implement an INbreast OsiriX plist parser for the published NumberOfROIs / ROIs / Name / NumberOfPoints / Point_px structure. Retain source vertices unchanged, check declared counts and image-grid bounds, ignore Center as a geometry source, and preserve anatomy contours separately from lesion findings.
6. Pair INbreast XML and DICOM by exact stem or one unique DICOM basename beginning with the XML stem plus an underscore or hyphen. Reject missing or ambiguous mappings. Images without a matched XML annotation remain UNKNOWN, not KNOWN_NEGATIVE.
7. Do not let either importer emit canonical spatial or adjudicated-mask manifests. CBIS ROIs may not be converted to canonical reader-adjudicated boxes/masks without source semantics and transforms; a single INbreast XML contour is not dual-reader adjudication.
8. Register both profiles as IMPLEMENTED_AUDIT_ONLY. The catalog must continue to block task execution, and an unpinned/unknown release must be blocked even if a DatasetRecord repeats the same unpinned string.
9. Expose the audit-only workflows through the oncoprecision-source CLI. Source data, raw IDs, crosswalks, output indexes, DUA evidence and key material remain outside Git.

## Source-specific behavior

### CBIS-DDSM
- Requires exactly four CSV roles: mass_train, mass_test, calc_train and calc_test.
- Resolves all source paths under an external data root and verifies files exist without symlinks or traversal.
- Reads full/cropped/ROI-mask DICOM metadata and ROI pixels; verifies modality, dimensions, lateral view consistency and participant crosswalk agreement.
- Reconciles crop/mask path-column swaps only from binary pixel evidence and records the decision.
- Retains source pathology and assessment values as source annotations only; lesion/specimen linkage is not assumed.
- Records ROI mask bounding coordinates only in ROI_MASK_DICOM_PIXEL_GRID. It does not promote them to full-image XYXY.

### INbreast
- Reads XML as an OsiriX plist, including Point_px vertex strings and NumberOfPoints.
- Supports exact or unique base-stem DICOM matching to accommodate source filenames with acquisition suffixes; ambiguity blocks import.
- Preserves lesion classes and pectoral muscle as separate annotation families.
- Coordinate origin, orientation and transform to DICOM pixel indexing remain unverified.
- XML absence or empty source ROI set is not a negative reference.
- Histopathology is not inferred from a dataset-level statement; exact lesion/specimen correspondence requires separate evidence.

## Validation

Synthetic tests cover:
- CBIS four-role CSV ingestion, DICOM headers and pixels, external patient HMAC mapping, missing/conflicting crosswalks, safe paths, binary role reconciliation, ambiguous role rejection and ROI-grid preservation.
- INbreast plist Point_px parsing, declared ROI and vertex counts, polygon bounds, exact/prefix mapping, ambiguous mapping rejection, missing XML UNKNOWN semantics and anatomy-vs-lesion classification.
- Catalog regression: CBIS remains audit-only and INbreast remains blocked while the source release is unpinned, including when an AIME record repeats the unpinned version token.

Synthetic tests establish software contract behavior only. Real-cohort import, source rights, patient crosswalk validity, annotation reference validity, model performance and clinical authorization are not claimed.

## References

- TCIA, CBIS-DDSM collection: https://www.cancerimagingarchive.net/collection/cbis-ddsm/
- Moreira et al., INbreast: Toward a Full-field Digital Mammographic Database, Academic Radiology 19(2), 2012, DOI: 10.1016/j.acra.2011.09.014.
- INbreast OsiriX XML parser example: https://github.com/itzortzis/INBreast_XML_parser
- Mammography Datasets for Neural Networks—Survey: https://doi.org/10.3390/jimaging9050095
