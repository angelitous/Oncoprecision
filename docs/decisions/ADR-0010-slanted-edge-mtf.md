# ADR-0010 — Slanted-edge MTF extractor for mammography

- **Status:** Accepted for an initial research implementation
- **Date:** 2026-12-12
- **Scope:** Phase 3 — Quantitative Self-Testing / Phantom QA
- **Related:** ADR-0006 through ADR-0009; src/oncoprecision/phantom/mtf.py

## Context

IAEA HHS No. 47 §4.2.11 describes a high-contrast edge tool placed 45 mm above the breast support, angled approximately 2–5 degrees relative to the chest-wall edge, with manual exposure factors similar to an average-breast clinical image. The analysis differentiates the edge transition to obtain an LSF, Fourier transforms it and records MTF50/MTF20 frequencies and MTF values at 2.5, 5 and 7.5 cycles/mm. MTF50/20 are model-specific manufacturer comparisons; the three fixed-frequency values are compared against a commissioning baseline.

Published digital mammography work describes oversampled ESF construction from a slanted edge, central finite-difference differentiation, FFT normalization at zero frequency, and correction for the discrete derivative. Validation literature demonstrates that edge MTF estimates can be biased by how the LSF is truncated/windowed and by edge-tool properties; a monotonic ESF constraint was reported not to introduce the same systematic underestimation as several alternative noise-reduction methods.

## Decision

1. Implement a one-image, one-edge-ROI, one-direction MTF extractor.
2. Restrict the initial digital input route to the Digital Mammography X-Ray Image Storage — For Processing SOP Class; reject For Presentation and DERIVED image types. This reduces the chance of analyzing a display-processed derivative as the detector signal.
3. Require operator-reviewed edge location/orientation and a source artifact reference/hash.
4. Require an externally linearized detector-signal matrix and retain the linearization method reference. Do not silently apply DICOM LUTs, VOI transforms, MONOCHROME1 inversion or pixel normalization.
5. Use detector-plane ImagerPixelSpacing by default; PixelSpacing fallback is explicit and generates review.
6. Fit a subpixel straight edge in detector-plane physical coordinates; calculate a signed perpendicular distance for every ROI pixel.
7. Build an oversampled ESF from the signed distances, apply weighted isotonic monotonic regression and report its RMS adjustment.
8. Obtain the LSF by central finite difference, calculate the FFT magnitude, normalize to DC and apply a finite-difference derivative correction.
9. Report the directional MTF curve through detector Nyquist, MTF50/20 and MTF at 2.5/5/7.5 cycles/mm only if those frequencies are measured.
10. Retain image, tool, acquisition, pipeline, linearization, ROI, spacing, angle and fit provenance.
11. Transfer continuous metrics to Equipment QA only. No manufacturer threshold, baseline, tolerance or acceptance decision is created by this extractor.

## Alternatives considered

- Use subjective bar-pattern scoring as the primary digital method: not selected because IAEA recommends a quantitative MTF tool for digital systems. A bar-pattern path remains a separate future option.
- Label the extractor IEC 62220-1-2 compliant: rejected. The current implementation is informed by the IAEA test and published IEC-style edge processing but is not a validated full standard implementation.
- Run inverse response / LUT linearization inside this module: rejected because the correct inverse function is equipment-specific and must be externally supplied, versioned and reviewed.
- Add a generic threshold for MTF50, MTF20 or MTF values: rejected because IAEA refers to model-specific manufacturer specifications and equipment-specific commissioning baselines.
- Report DQE or NPS from the same image: deferred; those require separate radiation-quality, kerma, image-series and noise-analysis protocols.

## Consequences and limitations

- Implemented: input contract, external linearization provenance, operator-reviewed ROI, physical edge fit, oversampled ESF, weighted monotonic adjustment, LSF/FFT MTF, MTF50/20 and fixed-frequency interpolation, directional Nyquist truncation, QA measurement adapter and synthetic Gaussian-PSF validation.
- Not implemented: second-direction acquisition orchestration, multi-position spatial-resolution uniformity, baseline storage/comparison, uncertainty budget, full IEC 62220-1-2 implementation, DQE, NPS, dosimetry, physical edge-tool calibration, real phantom validation or medical-physicist concordance.
- No clinical, regulatory or equipment acceptance claim is made.

## Revisit triggers

Revisit after obtaining physical mammography MTF edge images with tool certificate, source response-linearization data and independent physicist reference curves. Add additional orientations or full standard compliance only after the full procedure and input semantics have been confirmed.
