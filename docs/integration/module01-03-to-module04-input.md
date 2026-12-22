# Module 01–03 → Module 04 integration boundary

**Contract:** `OP-TC04-UPSTREAM-INPUT` v1.0.0  
**Runtime adapter:** `bcqe/integration.py`  
**Status:** normalized, validated adapter contract; upstream service clients are not yet connected.

## Why this boundary exists

TC04 consumes validated research inputs. It does not own the dataset catalogue, DICOM decoder, image-QC adjudication, breast ROI authority, or lesion detection. This boundary prevents the B0 standalone pilot from being mistaken for a fully integrated image pipeline.

## Module contracts

| Producer | Supplies to TC04 | TC04 validation |
|---|---|---|
| 01 — Data Intelligence & Dataset Foundation | dataset/version, access basis, dataset-manifest hash, patient-group-manifest hash and declared partition, pseudonymous subject/study grouping | schema, non-empty access basis, content hash; identifiers are SHA-256-shaped pseudonyms |
| 02 — Image Intelligence & Validation | decoded 2D mammogram, image hash, laterality/view, QC state/reasons, breast ROI/hash/provenance, pectoral status, pixel spacing, preprocessing hash | exact image/ROI geometry, array hashes, finite numeric pixels, binary non-empty ROI, accepted QC state, MLO pectoral gate and physical-spacing gate |
| 03 — Detection Intelligence | optional candidate identity, source-image hash, verification state and 2D geometry | candidate must bind to the same source image; bounding boxes must be inside image coordinates; mask references cannot escape the artifact root |

The wire/transport protocol is intentionally unspecified. A future service client must adapt its response to the normalized manifest; this repository does not guess HTTP endpoints or claim direct live connections.

## Input manifest and execution

The normalized envelope is defined in `schemas/tc04-upstream-input.v1.schema.json`. It contains no patient names, original ImageIDs, or source filenames.

The validated in-memory adapter is used as follows:

```python
from bcqe.integration import validate_tc04_input_bundle

validated = validate_tc04_input_bundle(
    manifest=module_adapter_manifest,
    pixel_array=decoded_pixel_array,
    breast_roi_mask=validated_breast_roi,
    allow_qc_warning=False,
    require_physical_geometry=False,
)
result_input = validated.result_input_fields()
```

Array digests are calculated over canonical shape + dtype metadata and contiguous array bytes. ROI masks are normalized to uint8 0/1 before hashing. The caller must compute these digests with `bcqe.integration.array_sha256` when producing the manifest.

### Fail-closed rules

- `PASS` is accepted; `WARNING` requires an explicit opt-in and non-empty reason codes.
- `REVIEW_REQUIRED`, `ABSTAIN`, and `FAIL` never enter the automatic TC04 path.
- MLO inputs require pectoral exclusion to be recorded as `EXCLUDED` or `NOT_APPLICABLE` by Module 02.
- Physical mm/mm² measurements require validated row/column PixelSpacing and a source tag.
- Candidate references must bind to the same source-image SHA-256. Unverified candidate state is preserved, never upgraded.
- Bboxes must remain within the source image geometry. Mask references are relative and confined; their bytes still require an artifact resolver and hash verification before measurement.

## Current integration status

- Module 01–03 normalized schema and TC04 consumer adapter: implemented and covered by synthetic contract tests.
- Live clients/servers for Modules 01, 02 and 03: not present in the inspected base revision; not claimed.
- Existing AIME/Mammo-MX B0 pilot: standalone exploratory ingestion path. It records `image_qc_status=NOT_RUN`, derives an automatic ROI, and flags MLO pectoral review. It does **not** pass the strict Module 02 gate above.
- Production/integrated TC04 execution: blocked until upstream modules supply this manifest and the image/ROI arrays and the applicable G0–G6 governance gates are closed.

This separation is deliberate: a passing adapter test proves the interface contract, not integration with an unimplemented upstream service and not clinical validity.
