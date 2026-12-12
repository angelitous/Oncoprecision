# ADR-0014 — IEC W_in / W_out mammography DQE equation path

- **Status:** Accepted for an initial research implementation
- **Date:** 2026-12-12
- **Scope:** Phase 3 — Quantitative Self-Testing / Phantom QA
- **Related:** ADR-0006 through ADR-0013; the STP, NPS, NPS-series, MTF and IEC-DQE modules

## Context

The existing research DQE module uses the NNPS-based equation published by Marshall et al. (2011). The IEC mammography formulation described in IEC 62220-1-2 and in Dobrzyńska et al. (2022) uses:

\[
DQE(u,v)=MTF^2(u,v)\frac{W_{in}(u,v)}{W_{out}(u,v)}
\]

where \(W_{in}=SNR_{in}^{2}K_{AD}\) and \(W_{out}=NPS_{out}\). The output NPS must be calculated from images after inverse signal-transfer conversion to photon-fluence-equivalent data. A separate STP inverse-conversion module and seven-level NPS series now provide the engineering inputs; the remaining step is to connect those inputs to measured directional MTF and detector-plane K_AD.

## Decision

1. Keep the NNPS-based research DQE module separate. Do not label its equation as the IEC W_in/W_out formula.
2. Add an independent IEC-DQE pathway using the W_in/W_out equation.
3. Require a calibrated STP result with a positive response slope, R² ≥0.99, beam-quality-specific externally supplied SNR-in-squared, first-HVL measurement and source references.
4. Apply that same inverse STP conversion to each For Processing flat-field NPS image and both For Processing MTF edge images. Reject already-linearized images to prevent double conversion.
5. Require all seven measured NPS levels (1/8, 1/4, 1/2, 1, 2, 4, 8 × reference), unchanged detector calibration state, flat-field correction and processing/linearization provenance. Any offset-only recalibration exception blocks DQE.
6. Require separate horizontal and vertical directional MTF measurements. Both must use distinct source images and the 1× reference acquisition setting, and each MTF normal must align with its assigned NPS frequency axis.
7. Require a traceable, detector-plane K_AD reading for each NPS exposure level, explicitly linked to the exact NPS exposure and acquisition references, with one consistent dosimeter calibration, measurement position and geometry-correction method.
8. Calculate \(W_{in}=SNR_{in}^{2}K_{AD}\) and \(DQE=MTF^2W_{in}/NPS_{out}\). Use absolute output NPS, not NNPS.
9. Interpolate MTF only inside the measured MTF frequency range; omit non-positive W_out bins and bins outside the overlap. Do not extrapolate or clip DQE above unity.
10. Accept frequency-dependent uncertainty vectors for MTF and W_out and propagate them with SNR-in-squared/K_AD uncertainties by RSS only under explicit referenced independence attestation.
11. Export 14 curves: seven exposure levels × two directional horizontal/vertical one-dimensional axis cuts from the 2D NPS. Do not claim a complete two-dimensional DQE map.
12. Keep medical-physicist review, equipment acceptance and IEC conformity decisions separate from the calculated measurements.

## Alternatives considered

- Substitute the NNPS-based equation for W_in/W_out: rejected; it is a distinct published formulation and must remain separately named.
- Infer SNR-in-squared or incident photon fluence from DICOM kVp/filter labels: rejected; spectrum/beam-quality inputs are externally referenced.
- Use a single reference-exposure NPS for all seven levels: rejected; output NPS varies with exposure.
- Use console feedback as K_AD: rejected; detector-plane K_AD is a separate calibrated dosimeter measurement.
- Calculate a 2D DQE surface from a one-dimensional MTF edge measurement: rejected. The current MTF and NPS axis profiles support directional 1D cuts only.
- Automatically bridge a detector recalibration exception: rejected because MTF equivalence across calibration states is not established.
- Clip DQE above unity: rejected; preserve the result and flag for investigation.
- Claim full IEC conformity after implementing the equation: rejected; physical metrology, acquisition, test-object, uncertainty and independent standard validation remain.

## Consequences and limitations

- Implemented: inverse-STP NPS and MTF conversion, seven-level W_out NPS, two directional MTF inputs, seven K_AD inputs, W_in/W_out calculation, per-frequency uncertainty propagation, source traceability, review warnings and synthetic integration tests.
- Not implemented: full 2D DQE, full IEC clause-by-clause conformity, physical DQE accuracy validation, complete GUM uncertainty/covariance, DQE repeatability/reproducibility, acceptance criteria, clinical use or regulatory certification.
- The code path implements the published equation and input relationships but is an engineering research implementation; no claim of IEC certification/conformity is made.

## Revisit triggers

Revisit after physical end-to-end acquisition using a qualified mammography detector, traceable beam-quality/spectrum measurements, STP response calibration, seven-level flat fields, orthogonal test-edge images and detector-plane K_AD measurements. Compare curves and uncertainty with an independent qualified reference method under physicist review.
