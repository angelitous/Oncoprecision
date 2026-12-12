# Mammography 2D noise power spectrum (NPS) and normalized NPS (NNPS)

## Purpose and method boundary

This module estimates the two-dimensional output noise power spectrum from repeated flat-field mammography acquisitions made at **one fixed exposure level**. It also reports horizontal and vertical one-dimensional profiles derived from the 2D NPS, and the normalized NPS (NNPS) when the mean linearized signal supports normalization.

The implementation is informed by IEC 62220-1-2:2007 and a published software implementation that describes the NPS calculation equation, image/ROI geometry, overlap and axis-profile averaging. It is not a declaration of full IEC conformity, a DQE calculation or an equipment acceptance test.

The distinction is important: NPS describes spatial-frequency-dependent noise. It is separate from the §4.2.9 response/noise analysis, which fits ROI variance (SD²) against exposure. NPS does not by itself yield DQE.

## Acquisition set and input contract

One call to \`analyze_mammography_nps\` represents one detector exposure level and requires at least two independent flat-field images. The images must be conventional 2D Digital Mammography X-Ray Image Storage **For Processing** SOP Class objects; For Presentation, DERIVED and multiframe images are rejected.

All images in a series must have identical dimensions, dtype, detector-plane spacing source and pixel spacing, detector/scanner identity fields, kVp, mAs, target/filter combination, exposure-control mode, pipeline and external linearization reference. The source image reference and SHA-256 must be unique per independent exposure.

The analysis requires:
- A source flat-field field of view of at least 100 mm × 100 mm for every image.
- A reviewed 50 mm × 50 mm analysis-region origin in detector pixel coordinates.
- Detector-plane \`ImagerPixelSpacing\` by default; \`PixelSpacing\` is accepted only through explicit opt-in and triggers review.
- An externally linearized detector-signal matrix and a retained inverse-response method reference/version. This module does not apply Modality LUT, VOI LUT, rescale, MONOCHROME1 inversion or display transforms.
- A fixed flat-field correction state and reference, detector calibration-state reference, acquisition settings reference, processing pipeline and environmental-condition record.
- Incident air kerma in µGy with a source type and reference for every exposure. ESAK is not silently treated as incident air kerma.
- A study-declared relative kerma tolerance for deciding whether all flat-field images represent the same exposure level. There is no universal default tolerance.

Air-kerma and exposure metadata are recorded and checked; no dosimeter calibration, geometry correction or kerma calculation is performed by this module.

## NPS calculation

The analysis region is 50 mm × 50 mm and is divided into 256 × 256 pixel sub-ROIs with 128 pixel (50%) overlap by default. A second-order 2D polynomial surface can be fitted over the complete analysis region and subtracted before sub-ROI extraction; this trend-removal operation is optional in the referenced method. The configured trend-removal choice is stored in the result.

For a square \(N \times N\) sub-ROI ensemble, the estimator is:

\[
NPS(u_n,v_k) =
\frac{\Delta x\,\Delta y}{M\,N^2}
\sum_{m=1}^{M}
\left|
\sum_{i=1}^{N}\sum_{j=1}^{N}
[I_m(x_i,y_j)-S_m(x_i,y_j)]
e^{-2\pi \mathrm{i}(u_n x_i+v_k y_j)}
\right|^2
\]

where \(M\) is the total number of sub-ROIs across the flat-field series, \(\Delta x\) and \(\Delta y\) are the physical detector pixel spacings, \(I_m\) is the linearized signal and \(S_m\) is the fitted trend surface (or zero when trend removal is disabled). The implementation uses an unnormalized 2D FFT and averages the periodograms over all sub-ROIs from all images in that exposure-level series.

The absolute NPS unit is the square of the declared linearized signal unit multiplied by mm². The code does not assume that a user-provided signal unit is photon fluence.

## One-dimensional profiles and NNPS

The two one-dimensional profiles are derived from the 2D NPS. Each profile averages 14 neighboring frequency bins around the corresponding axis, excluding the central axis itself, and retains the non-negative frequency side.

The normalized noise power spectrum is:

\[
NNPS(u,v)=\frac{NPS(u,v)}{\bar I^2}
\]

where \(\bar I\) is the mean linearized signal over the selected 50 mm × 50 mm analysis region. NNPS is omitted when that mean is zero, negative or numerically indistinguishable from zero. The absolute NPS curve is still retained where evaluable.

The published implementation used a total source-image pixel count of at least four million to provide adequate sampling. The code treats this as a configurable sampling reference and emits a review status when the configured minimum is not met; it is not a universal equipment performance threshold. Smaller-than-reference 256 × 256 sub-ROIs are permitted for synthetic tests and are marked for review.

## Output and interpretation

The result stores:
- The full 2D NPS and, when defined, 2D NNPS.
- Horizontal and vertical axis-averaged 1D profiles with spatial-frequency axes in cycles/mm.
- Signal and NPS units, mean signal and incident air-kerma statistics.
- Exposure-level, detector-calibration, flat-field-correction and operator references.
- Per-image hashes, artifact references, pipeline/linearization references, exposure-setting reference, kerma source and environment reference.
- Window dimensions, overlap, analysis ROI, pixel spacing source, number of images, source pixels and total sub-ROI count.

The Equipment QA acceptance registry remains separate. This analysis emits no generic pass/fail threshold and does not decide whether a detector is accepted.

## Multi-level exposure characterization and DQE

A complete seven-level exposure characterization is implemented as a separate orchestration layer in `nps_series.py`. It accepts seven independently computed NPS/NNPS results, one for each 1/8, 1/4, 1/2, 1, 2, 4 and 8 times the declared reference incident-air-kerma level. The orchestrator checks measured kerma ratios against the study-specific tolerance and holds the scanner/acquisition/processing/frequency-grid configuration constant.

The detector-calibration-state reference must remain unchanged, except for a referenced and explicitly attested offset-only event under an approved policy. The new state must persist after the event; a silent return to the old state is rejected. The module retains the seven separate curves and does not average them.

See [PHANTOM_NPS_SERIES.md](PHANTOM_NPS_SERIES.md) and [ADR-0012](../decisions/ADR-0012-seven-level-nps-series.md) for the orchestration contract and its tests.

DQE remains **not implemented**. It requires additional qualified inputs beyond seven NPS curves, including an incident photon-fluence spectrum, orientation-matched MTF, radiation-quality conditions and metrological traceability/uncertainty. The code does not infer photon fluence from air kerma or use detector signal as a substitute.


## Validation status

Synthetic tests cover:
- White-noise NPS normalization using known signal variance and pixel area.
- NNPS normalization by mean signal squared.
- Removal of a known second-order field trend.
- Anisotropic detector sampling and spatial-frequency axes.
- Fourteen-line horizontal/vertical averaging.
- Kerma level/source consistency, image and processing provenance, SOP class gates, image hashes, geometry, units and invalid-input abstention.
- JSON serialization without non-finite values.

These are software tests on synthetic arrays, not physical detector validation. A physical study still needs qualified flat-field acquisition, documented inverse response, verified correction state, traceable incident-air-kerma measurements and independent medical-physicist review.

## References

1. International Electrotechnical Commission. *IEC 62220-1-2:2007, Medical electrical equipment — Characteristics of digital X-ray imaging devices — Part 1-2: Determination of the detective quantum efficiency — Detectors used in mammography*. https://webstore.iec.ch/en/publication/6617
2. Dobrzyńska M, Wysocka-Rabin A, Fabiszewska E, et al. New Software for DQE Calculation in Digital Mammography Compliant with IEC 62220–1-2. *Journal of Digital Imaging*. 2022;35:1069–1078. https://doi.org/10.1007/s10278-021-00546-y
3. U.S. Food and Drug Administration. *Full Field Digital Mammography System — Class II Special Controls Guidance for Industry and FDA Staff*. Issued March 27, 2012; Section 8, Physical Laboratory Testing, including Noise Analysis and DQE. https://www.fda.gov/medical-devices/guidance-documents-medical-devices-and-radiation-emitting-products/full-field-digital-mammography-system-class-ii-special-controls-guidance-industry-and-fda-staff
