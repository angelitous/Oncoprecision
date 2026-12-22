# Mammography spatial resolution — slanted-edge MTF

## Protocol source and objective

IAEA Human Health Series No. 47, §4.2.11 describes a high-contrast spatial-resolution test and recommends quantitative modulation transfer function (MTF) measurement over subjective line-pair scoring for digital systems.

The IAEA procedure specifies a high-attenuation metal edge, approximately 0.1 mm thick, 45 mm above the breast support; the edge is angled approximately 2–5 degrees relative to the chest-wall edge. The acquisition is manual, with exposure factors similar to those used for a clinical image of the average breast. The equipment list includes 45 mm PMMA slabs and MTF evaluation software.

The IAEA analysis workflow obtains the line-spread function (LSF) from the slanted-edge transition by differentiation, Fourier transforms the LSF and plots the result against spatial frequency. It records the frequencies at which MTF falls below 50% and 20%, and during commissioning records MTF at 2.5, 5 and 7.5 cycles/mm. Frequencies at 50% and 20% are compared with model-specific manufacturer specifications; the three fixed-frequency values are compared with the equipment's own baseline. The handbook states that these values should not differ from baseline by more than 10%. These criteria are not hard-coded as universal system pass/fail thresholds.

## Input contract

The engine analyzes one acquisition and one directional edge ROI. It requires:

- A conventional 2D Digital Mammography X-Ray Image Storage **For Processing** SOP Class object, not the For Presentation SOP Class, a derived image or a multiframe object.
- The original source image reference and SHA-256, scanner profile, phantom and edge-tool references, exposure-setting reference and image-processing pipeline identifier.
- An externally linearized detector-signal matrix and the source reference/version for the inverse detector-response procedure. No linearization, DICOM Modality LUT, VOI LUT, MONOCHROME1 inversion, normalization or display transform is applied inside this engine.
- Positive detector-plane ImagerPixelSpacing in row/column order. PixelSpacing is available only through an explicit opt-in fallback and causes review.
- A reviewed rectangular ROI enclosing one high-contrast edge, an explicit profile-search axis, and operator review of edge location and orientation.
- Operator confirmation of the 45 mm test geometry and manual exposure factors representative of an average breast.

The tool material, attenuator thickness, PMMA-equivalent thickness and tool height above the breast support are retained as acquisition context. An operator attestation is not a substitute for an independently verified tool certificate or physical measurement.

## Analysis chain

1. Estimate low/high signal levels from the lower/upper 10th and 90th percentiles of the reviewed ROI.
2. Determine subpixel edge crossings on image profiles and fit a straight edge in detector-plane millimetres.
3. Calculate the edge angle relative to the operator-reviewed chest-wall axis. IAEA's approximate 2–5 degree set-up interval is a procedure review condition, not a detector acceptance tolerance.
4. Calculate each pixel's signed perpendicular distance from the fitted edge in physical millimetres. Reverse the distance sign when needed so that the ESF increases with distance.
5. Bin signal values at an oversampled interval determined from the normal-direction pixel pitch and the configured oversampling factor.
6. Apply weighted isotonic monotonic regression to the binned ESF. Report the RMS adjustment so a reviewer can see how much the sampled signal was altered.
7. Differentiate the constrained ESF with a central finite difference to obtain the LSF.
8. Compute the magnitude of the LSF FFT, normalize it to the zero-frequency value, and apply the finite-difference correction.
9. Restrict the returned curve to the directional detector Nyquist frequency. Interpolate MTF50, MTF20 and MTF values at 2.5, 5 and 7.5 cycles/mm only when those frequencies fall inside the measured range.

The oversampled ESF / LSF / FFT workflow and finite-difference correction are informed by published digital mammography software implementing IEC-style MTF processing. The engine is an initial research implementation; it does not claim full IEC 62220-1-2 compliance. It uses an operator-selected ROI and a global percentile threshold, so the edge fit and ESF shape must be reviewed.

## Output and QA integration

The result preserves the source image reference/hash, linearization reference, processing-pipeline ID, exposure-setting reference, ROI, spacing source, edge angle and fit residuals, profile coverage, ESF bin width, monotonic adjustment RMS, Nyquist frequency, sampled one-dimensional MTF curve and continuous MTF summary values. The reported spatial-frequency direction is the normal to the fitted edge.

The QA measurement adapter exports MTF50/MTF20 frequencies in cycles/mm and MTF-at-frequency values as dimensionless measurements to the separate Equipment QA layer. An equipment-QA registry still requires a separately authorized, model/software-scoped criterion and medical-physicist review/sign-off before acceptance.

## Explicit limitations

- The edge is one-dimensional and directional. A separate acquisition/ROI is needed to evaluate another orientation; the engine does not infer whole-detector spatial-resolution uniformity.
- The 45 mm geometry, edge-tool material/quality, technique and ROI are operator-confirmed rather than independently verified.
- The pixel array must already be linearized. The engine cannot validate the inverse response function or confirm that the source representation is appropriate.
- A high-contrast test edge, scatter, background gradients, image processing, tool fluorescence/material and noise can affect the measured MTF. The selected ROI and test tool must be appropriate and reviewed.
- The ESF monotonic constraint is a noise-control technique. The magnitude of its adjustment is reported but is not itself a validated uncertainty estimate.
- No metrological uncertainty budget, traceable edge-tool calibration, repeatability estimate, manufacturer threshold, baseline comparison, automatic PASS/FAIL, DQE, NPS, clinical diagnostic performance or regulatory certification is implemented.
- Synthetic edge images validate software behavior only; they do not validate the physical phantom, scanner, test object or clinical system.

## References

1. International Atomic Energy Agency. *Handbook of Basic Quality Control Tests for Diagnostic Radiology*. IAEA Human Health Series No. 47. Vienna: IAEA; 2023. §4.2.11, pp. 116–119. https://doi.org/10.61092/iaea.rhjo-8d0u
2. Dobrzyńska M, Wysocka-Rabin A, Fabiszewska E, et al. New Software for DQE Calculation in Digital Mammography Compliant with IEC 62220–1-2. *J Digit Imaging*. 2022;35:1069–1078. https://doi.org/10.1007/s10278-021-00546-y
3. Carton AK, Vandenbroucke D, Struye L, et al. Validation of MTF measurement for digital mammography quality control. *Med Phys*. 2005;32(6):1684–1695. https://doi.org/10.1118/1.1921667
