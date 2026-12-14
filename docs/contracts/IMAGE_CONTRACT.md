# Image Contract — OncoPrecision

**ID:** ONCOPRECISION-IMAGE · **Version:** 1.0 · **Owner:** Block 02  
**Schema:** `schemas/contracts/v1/image.schema.json` · **Status:** reference specification

## Purpose and lineage

Represent one source image and one explicit pixel representation. The source asset is immutable; decoded and processed representations are new records linked to their parent. Pixel Data stays in controlled image/object storage. The contract carries opaque references, byte size and hashes, not pixel arrays.

Bind image ID, dataset ID/version, approved pseudonymous patient/exam linkage, source asset reference/hash/media type, original DICOM SOP Class and Transfer Syntax when applicable, representation ID/role, decoded-pixel hash and decoder/software version. A changed decode, VOI transform, inversion, normalization, crop, tile, resize or resample must not overwrite the source.

This contract does not expand AIME support. Unsupported SOP classes, DBT/multiframe and unverified codecs remain rejected/blocked under the current decoder policy.

## Representation semantics

Representation role: `NATIVE_FOR_PROCESSING`, `NATIVE_FOR_PRESENTATION`, `DERIVED_ANALYSIS`, `DERIVED_DISPLAY` or `UNKNOWN`. Never infer role from filename, pixel range or appearance.

Record rows/columns, samples per pixel, Bits Allocated/Stored/High Bit, signedness, photometric interpretation, decoded data type/hash, pixel spacing plus source tag and physical plane, orientation/position when valid, view/laterality with provenance, and acquisition facts only when known.

Missing spacing stays unknown. Do not substitute `PixelSpacing` for `ImagerPixelSpacing` or vice versa. State whether a value represents patient-object, detector or calibrated plane.

## Coordinate frame

Version 1.0 is conventional single-frame 2D mammography:
- origin upper-left; x increases right; y increases down;
- zero-based pixel indices;
- boxes use `[x_min, y_min, x_max, y_max]`, XYXY half-open (maxima exclusive);
- spatial outputs identify exact representation ID and dimensions.

Every crop/tile/resize/rotation/flip/affine transform records transform ID/type, parameter hash, input/output representations and frames, dimensions and invertibility. Detector results from tiles/crops must map back to source coordinates before matching/full-image metrics. Non-invertible outputs are not eligible for source-frame localization metrics.

## QC, anatomy and equipment QA

Keep distinct: DICOM decode status; per-image technical QC; anatomical ROI integrity; phantom/equipment QA. QC states are `PASS`, `WARNING`, `REVIEW_REQUIRED`, `ABSTAIN`, `NOT_ASSESSED`, with reason codes/evidence. A software QC pass is not clinical acceptability or equipment conformity.

ROI provides context, not a silent full-field detector exclusion. Candidates outside ROI must remain available and may trigger an ROI-discordance event.

## Privacy

Portable records must not include PatientName, PatientID, birth date, accession number, institution identifiers, raw Study/Series/SOP Instance UIDs or burned-in text. Protected identity mapping stays in the approved local identity service. Never log PHI-bearing headers, pixel arrays or absolute filesystem paths to CI.

## Example

~~~json
{
  "schema_version": "1.0", "contract_type": "IMAGE",
  "image_id": "img-example-0001", "dataset_id": "example-mammo-cohort", "dataset_version": "1.0.0",
  "source_asset": {"asset_ref": "controlled-asset-ref", "sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "byte_size": 123456, "media_type": "application/dicom"},
  "dicom": {"modality": "MG", "sop_class_uid": "1.2.840.10008.5.1.4.1.1.1.2", "transfer_syntax_uid": "1.2.840.10008.1.2.1", "view_position": "MLO", "laterality": "L"},
  "representation": {"representation_id": "img-example-native", "representation_role": "NATIVE_FOR_PROCESSING", "parent_representation_id": null, "rows": 4096, "columns": 3328, "samples_per_pixel": 1, "bits_allocated": 16, "bits_stored": 12, "high_bit": 11, "pixel_representation": "UNSIGNED", "photometric_interpretation": "MONOCHROME2", "decoded_dtype": "uint16", "decoded_pixel_sha256": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"},
  "coordinate_frame": {"frame_id": "img-example-frame", "coordinate_system": "IMAGE_PIXEL_XY", "origin": "UPPER_LEFT", "indexing": "ZERO_BASED", "box_convention": "XYXY_HALF_OPEN", "width": 3328, "height": 4096},
  "pixel_spacing": {"value_mm": [0.070, 0.070], "source_tag": "ImagerPixelSpacing", "measurement_plane": "DETECTOR"},
  "transformations": [], "quality": {"decode_status": "DECODED", "qc_status": "NOT_ASSESSED", "reason_codes": []},
  "created_at": "2026-12-14T00:00:00Z"
}
~~~

Illustrative only; not a real image or decoder validation record.

## Acceptance tests

Reject missing source hash/dataset version, derived representation without parent lineage, coordinate without exact frame/representation, invalid/out-of-bounds geometry, invalid physical spacing, non-invertible transform used for source evaluation, unsupported codec claimed decoded, or identifying metadata/absolute paths. Test MONOCHROME1/2, signed/unsigned pixels, native/derived roles, transform round trips and edge coordinates within current AIME support.
