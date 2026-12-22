# INbreast OsiriX XML metadata audit

**Status:** metadata-only adapter implemented and synthetic-tested. This is not a DICOM importer, mask rasterizer, dataset licence grant or training-ready cohort.

## Why audit XML separately

The original INbreast publication describes a native full-field digital mammography dataset with specialist ROI annotations saved in XML. The public parser repository exposes an OsiriX property-list structure with image records, ROI arrays, finding names and Point_px polygon coordinate arrays. The XML structure can be inspected without opening the DICOM pixel data.

The reviewed FAIR literature reports 410 full-resolution DICOM images and associated XML polygon annotations, but does not identify a specific dataset licence. Do not infer reuse rights from a public download, research availability or third-party parser availability. Written terms and local authorization remain mandatory.

The source contains different annotation semantics: mass, calcification, cluster, asymmetry, architectural distortion, spiculated region and pectoral muscle. They must not be pooled into one mask target. Cluster and spiculated-region annotations may have more than one geometric representation in source literature and need a target-specific protocol. Pectoral muscle is view-specific (MLO), not a lesion.

## Run on Windows PowerShell

Prepare a local AIME DatasetRecord with dataset_id "inbreast". Keep the source release unpinned unless the exact downloaded release has been independently versioned and hashed. The example below is a metadata audit only:

~~~powershell
py -3 scripts/inbreast.py --data-root "D:/OncoPrecisionData/INbreast" --xml-directory "D:/OncoPrecisionData/INbreast/AllXML" --dataset-record "D:/OncoPrecisionData/governance/inbreast.dataset-record.json" --output-dir "D:/OncoPrecisionResults/INbreast-xml-audit"
~~~

The result is inbreast_xml_metadata_audit.json. Preserve the source release, AIME record, rights correspondence, XML acquisition manifest and audit report in the access-controlled research workspace. Do not place source files or identifiers in Git.

## What the adapter checks

- XML property-list root and Images record structure.
- NumberOfROIs against the actual ROIs array length.
- ROI finding name against the recognized source vocabulary.
- NumberOfPoints against the actual Point_px array length.
- At least three finite contour points per polygon.
- XML file SHA-256, point-array semantic digest and hashed SOPInstanceUID references.
- Duplicate SOPInstanceUID hashes across XML image records.
- Output path safety and XML entity declaration rejection.

It does not:
- open DICOM headers or pixels;
- establish XML filename-to-DICOM filename or SOPInstanceUID correspondence;
- infer patient or longitudinal follow-up identity;
- infer the x/y axis order, coordinate origin, orientation, inclusive/exclusive edge convention or relationship to DICOM Pixel Spacing;
- use the XML Center field;
- rasterize masks or claim pixel-level reference truth;
- establish negative cases from the absence of an XML polygon;
- promote source-level histology descriptions to lesion-image-participant-specimen pathology linkage.

The adapter writes training_eligible=false, xml_to_dicom_mapping_status=NOT_VERIFIED, source_patient_linkage_status=NOT_VERIFIED and coordinate_semantics_status=NOT_VERIFIED by design.

## Admission gates before any model

1. Obtain written dataset reuse/redistribution terms and local institutional authorization; register them in AIME. Without the rights gate, no research training.
2. Pin and hash the exact source release and the complete DICOM/XML inventory.
3. Verify XML-to-DICOM correspondence using DICOM SOPInstanceUID and source acquisition metadata; do not rely on basename matching alone.
4. Verify patient/follow-up grouping from authoritative case metadata. SOPInstanceUID and image IDs are not patient identifiers.
5. Compare Point_px against DICOM Image Orientation (Patient), Image Position (Patient), Rows, Columns and Pixel Spacing on a reviewed sample. Confirm axis order, origin, coordinate convention and polygon semantics before rasterization.
6. Have qualified readers review contour overlays and disagreement for each finding family independently.
7. Define source-specific negative/unknown semantics; absent XML annotation is not automatically a negative reference.
8. Verify pathology at exact lesion-image-participant-specimen level before any malignancy task.

Only after these gates pass may a source adapter emit the canonical spatial or adjudicated-mask manifests and a task-specific frozen Research OS protocol. The generic Faster R-CNN and U-Net trainers cannot bypass these source-specific requirements.
