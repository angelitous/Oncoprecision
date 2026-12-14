# Image Intelligence & Validation

**Scope:** research-only image ingestion, engineering QC, anatomical reference generation and
physics QA primitives.  
**Product status:** prototype for research; not a medical device; not for clinical use.

## 1. Pipeline contract

The module accepts one two-dimensional mammography frame and returns:

1. The immutable native decoded pixel matrix, technical DICOM metadata and source SHA-256.
2. A policy-scoped image-QC report with explicit warnings and failures.
3. A heuristic breast-field mask and a review-only pectoral candidate for MLO projections.
4. Traceable measurement objects and independent phantom-QA functions for uniformity, response,
   noise power spectrum (NPS), slanted-edge modulation transfer function (MTF) and DQE.
5. An evidence class on every image-derived result: SYNTHETIC, REAL_IMAGE_UNVERIFIED_PHYSICS
   or DERIVED.

The DICOM file format does not by itself imply real-world evidence: synthetic DICOM fixtures are
explicitly marked SYNTHETIC by their test provenance policy. The package does not train a model,
modify the source image, infer pathology or assess diagnostic adequacy. It does not export patient
or study identifiers.

## 2. DICOM ingestion and decoder gate

The centralized reader validates modality, SOP identifiers, dimensions, samples per pixel,
photometric interpretation, transfer syntax, frame count, stored bit depth and decoded matrix
shape. It supports single-frame, single-sample MONOCHROME1/MONOCHROME2 MG objects. Files without a
Part 10 preamble can be parsed only through the explicit compatibility policy and are marked with
a warning. Multi-frame, color, unknown-transfer-syntax and failed pixel decodes are rejected.

Native stored pixel values are retained. VOI LUT, windowing, rescale and MONOCHROME1 display
inversion are not applied. The reader does not silently resize or normalize pixels. DICOM
PixelSpacing is preserved as reported, but it is not treated as phantom-verified calibration.

The current 2D reader intentionally blocks DBT and other multi-frame objects. A future DBT adapter
must have its own geometry, frame-order, reconstruction and per-frame validation contract.

## 3. Image QC

The initial QC policy checks matrix dimensions, robust P95-P5 dynamic range, exact integer endpoint
saturation and a local-median isolated-outlier screening fraction. It also exposes signal
descriptors and relevant exposure metadata availability.

These are engineering screening descriptors, not universal mammography acceptance thresholds.
The isolated-outlier statistic is texture-sensitive. Pixel percentiles cannot independently
establish detector exposure, underexposure, overexposure, contrast-to-noise ratio or diagnostic
acceptability. Exposure classification remains NOT_ASSESSED unless a separate calibrated
protocol is implemented.

Thresholds live in an immutable policy object and are included in the result. A status of PASS
means only that the configured software checks did not fail; it is not a clinical PASS.

## 4. Anatomical ROI

Breast-field segmentation uses an Otsu foreground threshold, largest connected component,
morphological closing and hole filling. The result includes the mask, bounding box, centroid and,
when spacing is present, a pixel-spacing-derived area.

This is a baseline heuristic, not a trained or externally validated anatomical segmentation model.
The result is always HEURISTIC_REQUIRES_REVIEW.

For MLO views, the engine may return a geometric posterior-superior pectoral candidate when a
single posterior edge can be inferred from the mask. That output is explicitly
CANDIDATE_REVIEW_REQUIRED, is never subtracted from the breast mask, and is not a
pectoralis-muscle segmentation. CC views do not run this candidate step. Cases without enough
orientation evidence return unavailable.

## 5. Physics and phantom QA

The functions are deliberately separate so an experiment can bind a named phantom, acquisition,
ROI, calibration record and protocol before interpreting results.

- Uniformity: five-ROI corner/center flat-field signal spread.
- Detector response: ordinary least-squares slope of mean signal against supplied exposure values.
- NPS: window-corrected 2D periodogram and radial average, with physical frequencies only when
  pixel spacing in millimetres is supplied.
- MTF: oversampled slanted-edge estimate from a phantom edge ROI. This implementation is a
  candidate algorithm and has not yet been cross-validated against a reference implementation.
- DQE: calculated only when calibrated incident quanta per square millimetre are explicitly
  supplied. No conversion from DICOM mAs, kVp or exposure metadata to incident fluence is made.

No physical acceptance thresholds are hard-coded. A protocol-specific QA gate still needs phantom
model and serial, detector mode, geometry, target/filter, kVp, mAs, air kerma, repeat acquisitions,
ROI coordinates, calibration certificate and uncertainty budget. NPS, MTF and DQE must use
consistent detector state, beam quality and normalization.

## 6. Uncertainty and provenance

First-order uncertainty propagation combines independent standard uncertainty components by
root-sum-square after applying sensitivity coefficients. Expanded uncertainty defaults to k=2 and
is reported separately. Correlated inputs require a covariance-aware extension and are not silently
treated as independent.

Each image carries a SHA-256 of the source DICOM and a pixel-matrix fingerprint. Derived result
identities must include the input fingerprint, policy/configuration and code version when added to
the experiment registry. Patient identifiers, accession numbers, private tags and absolute local
paths are not included.

## 7. Evidence classes and validation gates

| Evidence class | Meaning | Permitted claim |
|---|---|---|
| SYNTHETIC | Generated fixtures or mathematical phantoms | Software behavior and deterministic regression only |
| REAL_IMAGE_UNVERIFIED_PHYSICS | DICOM pixels decoded from a real source | Parser and image-pipeline behavior on that file only |
| DERIVED | Result created from an upstream image/measurement | Traceability to the supplied parent result |

Synthetic and real-image tests must never be pooled into one validation score. A successful DICOM
decode does not establish correctness of the acquisition chain, phantom calibration or clinical use.

### Required acceptance sequence

1. Synthetic fixtures: decoder adversarial cases, constant and saturated fields, known masks,
   flat-field uniformity, response linearity, noisy fields, slanted-edge MTF and uncertainty math.
2. De-identified real DICOM: verify source licence, provenance and checksum; confirm the expected
   modality and matrix; compare decoded stored pixel values to an independent DICOM implementation;
   inspect photometric interpretation, rescale, spacing and orientation with a qualified reviewer.
3. Annotation-backed ROI: lock patient-level splits, acquire independent expert masks, measure
   Dice/IoU and boundary distance, stratify by view/laterality/manufacturer and report uncertainty.
4. Physical QA: acquire real phantom series on the target mammography system with traceable
   dosimetry and calibrated geometry; repeat exposures; compare uniformity, response, NPS, MTF and
   DQE with the phantom protocol and its reference method.
5. Reproducibility: run in a clean pinned environment, preserve manifests and hashes, and reproduce
   results from source data without manual image edits.

At present, tests in this module use synthetic fixtures only. No real DICOM acquisition, phantom
acquisition, physical validation, expert ROI agreement or clinical validation is claimed.

## 8. Known limits and next gates

- Decoder coverage is limited to single-frame 2D MG MONOCHROME1/MONOCHROME2 and transfer syntaxes
  supported by the installed pydicom codecs.
- No DBT, enhanced multiframe, color, lossy-compression quality assessment or vendor private-tag
  interpretation.
- No validated exposure index, detector response calibration, MTF reference comparison or DQE
  calibration protocol.
- The breast and pectoral outputs remain review-required heuristics.
- No real-image acceptance gate is complete until Mammo-MX or another legally accessible dataset is
  acquired, checksummed and independently inspected.
- No detector physics validation is possible until real phantom acquisitions and traceable
  calibration evidence exist.
