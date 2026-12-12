# Phantom response function and noise — IAEA HHS No. 47 §4.2.9

## Scope

This module evaluates the response function and noise characteristics of a mammography image acquisition system from an 8–10 exposure manual series with 45 mm PMMA. It has separate pathways for digital radiography (DR) and computed radiography (CR).

It is a quantitative analysis module, not an image-quality scorer, dosimeter, detector calibration system or equipment acceptance engine.

## Acquisition protocol and operator attestations

The IAEA procedure requires:

1. 45 mm PMMA on the breast support and a reviewed compression geometry.
2. Manual exposure mode.
3. Anode/filter combination and kVp corresponding to those selected by AEC for this setup.
4. An initial exposure using a fraction of the AEC mAs (example in the handbook: 10 mAs).
5. Increasing mAs by approximately 1.4–1.6 at each step, for eight to ten images, reaching approximately 200–300 mAs.
6. Recording exposure feedback and incident air kerma or ESAK for each exposure.
7. For CR, the same imaging plate and the same reading mode for the exposure series.

The image-analysis ROI is approximately 1 cm², centrally positioned 6 cm from the chest-wall edge. Identical ROI pixel coordinates are used for every image. Because image orientation and chest-wall direction are installation/projection dependent, ROI placement is explicitly operator-reviewed; the software does not infer this geometry automatically.

## Input contracts and traceability

Each exposure contains:
- Decoded, unmodified 2D pixels and non-identifying DICOM metadata.
- mAs and air kerma in µGy.
- Kerma source (calibrated dosimeter, console feedback or traceable calculation) and type (incident air kerma or ESAK).
- Separate references for the exposure setting and kerma reading.
- An internal artifact reference and SHA-256 of the source image.
- A stable processing-pipeline identifier.
- CR exposure index, plate reference and reading mode when applicable.

The series requires constant image dimensions, pixel dtype, photometric interpretation, detector-plane spacing, SOP Class, processing pipeline, kVp, anode and filter combination. A CR series additionally requires the same plate and reading mode.

The source pixel arrays and local paths are not serialized. Result records retain non-identifying artifact references and SHA-256 values.

## Response function

For DR, MPV is fitted against incident air kerma:

\[
MPV = A + Bx
\]

where \(A\) is the fitted offset, \(B\) is the slope and \(x\) is incident air kerma. Least-squares regression and \(R^2\) are reported.

For CR, the relationship between MPV and exposure may be linear or logarithmic and may use incident air kerma or mAs. The user must provide the selected quantity, linear/log transform and manufacturer documentation reference. No transfer function is guessed or selected automatically.

The IAEA Eq. (9) per-exposure response quantities are retained as:

\[
COV_i = \frac{MPV_i-A}{x_i}
\]

OncoPrecision additionally reports the sample coefficient of variation across these per-exposure values as a descriptive engineering summary (response_index_cv_percent). The source's Eq. (9) convention and this aggregate summary should be reviewed with a medical physicist before applying any local tolerance; neither drives an automatic acceptance decision.

## Noise evaluation

The ROI sample standard deviation is squared to obtain variance:

\[
\sigma_i^2 = SD_i^2
\]

The evaluator fits:

\[
SD^2 = a + bx
\]

- DR: \(x\) is mAs or incident air kerma.
- CR: \(x\) is the reciprocal of mAs or incident air kerma.

The selected axis is explicit. For CR, the supplied pixel matrices must already have been normalized according to the cited manufacturer procedure; the software does not apply an unknown normalization transform.

## Fit and review outputs

The result contains per-exposure MPV, SD, variance, mAs, kerma provenance, exposure index (CR), response x, noise x, and Eq. (9) response index. It contains both response and noise fit intercepts, slopes and \(R^2\), along with the fixed ROI rectangle and calculated area.

The continuous numerical metrics can be converted into QAMeasurement objects and attached to an EquipmentQARecord. The independent Equipment QA registry still requires authorized criteria and medical-physicist review before a record can become ACCEPTED.

The IAEA handbook reports reference values of \(R^2 \geq 0.95\) or \(R^2 \geq 0.99\) and response-function COV below 10%. These are documented source references only. No such tolerance is embedded as a platform-wide default or automatically interpreted as a pass/fail threshold.

## CR-specific safeguards

- Manufacturer reference is required for response axis and linear/log relationship.
- Pixel normalization must be declared and accompanied by a normalization reference.
- The CR exposure index is preserved per exposure.
- The same CR plate and reading mode must be used across the series.
- Noise x uses the reciprocal of the chosen mAs/kerma parameter.

## Deliberate exclusions and limitations

- No air-kerma measurement or dosimeter calibration is calculated.
- Console feedback is preserved as console feedback, not relabeled as independent dosimetry.
- ESAK and incident air kerma remain explicitly distinguished.
- No automatic MONOCHROME1 inversion, rescale, VOI, image normalization or flat-field correction occurs in this module.
- Vendor processing and pixel-value semantics affect MPV/SD and must remain stable across the series.
- No dose, HVL, AEC accuracy, MTF, DQE, detector calibration or clinical diagnostic-quality metrics are computed.
- The module does not assign equipment PASS/FAIL, baselines, test periodicity or corrective actions.
- Synthetic data prove implementation behaviour only. A paired 45 mm PMMA phantom series and physicist reference evaluation are still required to validate method agreement and repeatability.

## References

- IAEA Human Health Series No. 47 (2023), §4.2.9, Response function and noise evaluation: [Handbook of Basic Quality Control Tests for Diagnostic Radiology](https://www-pub.iaea.org/MTCD/Publications/PDF/PUB2021_web.pdf).
