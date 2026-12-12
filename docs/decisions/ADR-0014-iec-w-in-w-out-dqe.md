# ADR-0014 — IEC W_in / W_out mammography DQE equation path

- **Status:** Accepted for an initial research implementation
- **Date:** 2026-12-12
- **Scope:** Phase 3 — Quantitative Self-Testing / Phantom QA
- **Related:** ADR-0006 through ADR-0013; the STP, NPS, NPS-series, MTF and IEC-DQE modules
- **Uncertainty extension:** first-order GUM relative covariance support, added 2026-12-12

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
13. Support two mutually exclusive uncertainty paths: explicit referenced independence with first-order RSS, or 14 per-exposure/per-direction covariance records with one 4×4 correlation matrix per output frequency bin.
14. Define covariance component order as MTF, SNR_in², K_AD and NPS_out and propagate using the first-order log-sensitivity vector g=(2,1,1,-1): \(u_r^2(DQE)=g^TDRDg\). The denominator sign is applied through g, not by altering the input correlation matrix.
15. Validate each correlation matrix for finite entries, bounds, symmetry, unit diagonal and positive semidefiniteness; bind it to the exact NPS frequency grid and preserve the uncertainty source reference and matrix in each DQE curve.
16. Retain marginal uncertainty components and signed covariance contribution in the curve result. Do not infer correlations from shared calibration or module lineage.


## Alternatives considered

- Substitute the NNPS-based equation for W_in/W_out: rejected; it is a distinct published formulation and must remain separately named.
- Infer SNR-in-squared or incident photon fluence from DICOM kVp/filter labels: rejected; spectrum/beam-quality inputs are externally referenced.
- Use a single reference-exposure NPS for all seven levels: rejected; output NPS varies with exposure.
- Use console feedback as K_AD: rejected; detector-plane K_AD is a separate calibrated dosimeter measurement.
- Calculate a 2D DQE surface from a one-dimensional MTF edge measurement: rejected. The current MTF and NPS axis profiles support directional 1D cuts only.
- Automatically bridge a detector recalibration exception: rejected because MTF equivalence across calibration states is not established.
- Clip DQE above unity: rejected; preserve the result and flag for investigation.
- Assume all DQE inputs are independent by default: rejected; retain RSS only when there is an explicit referenced attestation, and otherwise accept externally supported per-frequency correlation matrices.
- Claim full IEC conformity after implementing the equation: rejected; physical metrology, acquisition, test-object, uncertainty and independent standard validation remain.

## Consequences and limitations

- Implemented: inverse-STP NPS and MTF conversion, seven-level W_out NPS, two directional MTF inputs, seven K_AD inputs, W_in/W_out calculation, first-order GUM covariance matrices (or explicit independence-attested RSS), component-level uncertainty retention, source traceability, review warnings and synthetic integration tests.
- Not implemented: full 2D DQE, full IEC clause-by-clause conformity, physical DQE accuracy validation, empirical covariance estimation, cross-frequency/cross-exposure covariance, degrees-of-freedom/effective coverage analysis, complete GUM uncertainty budget, Monte Carlo or higher-order propagation, DQE repeatability/reproducibility, acceptance criteria, clinical use or regulatory certification.
- The code path implements the published equation and input relationships but is an engineering research implementation; no claim of IEC certification/conformity is made.


## Decision update — empirical shared covariance and nonlinear propagation

17. Add a distinct empirical uncertainty engine at `src/oncoprecision/phantom/iec_empirical_uncertainty.py`; do not overload the existing externally supplied per-frequency Pearson-matrix API.
18. Treat one complete repeat acquisition as the experimental unit. Each block must own one unique STP calibration and use it for both orthogonal MTF acquisitions and all seven NPS levels. K_AD and NPS inputs remain linked to exact exposure/acquisition-setting references.
19. Require distinct independent sessions, unique STP calibration references and unique source artifacts across blocks. Hold facility/scanner/operator/phantom/protocol, beam quality, processing, detector-calibration and dosimeter-calibration scope fixed; reject mixed scopes rather than pooling them.
20. Estimate the per-frequency (4\times4) covariance of relative deviations for ((MTF,SNR_{in}^{2},K_{AD},NPS_{out})). Preserve covariance matrices when a component has zero variance; omit its Pearson correlation rather than manufacturing a coefficient.
21. Perform empirical Monte Carlo by resampling a complete block index once per realization and reusing it across every frequency, direction and exposure level. Evaluate the exact nonlinear W_in/W_out equation for each realization. Report empirical repeat-block distribution summaries and compare Monte Carlo relative standard uncertainty with first-order (g=(2,1,1,-1)) propagation.
22. Do not label empirical 2.5th/97.5th percentiles as GUM coverage intervals. The empirical discrete resampling distribution does not substitute for Type B probability distributions or a complete JCGM 101/GUM evaluation.
23. The first-order-versus-Monte-Carlo decision threshold is optional but, when used, must be study-declared. Without a declared threshold the engine reports the comparison as not assessed.
24. Explicitly disclose that fixed shared Type B sources (for example, common dosimeter certificate uncertainty, detector calibration state and common processing references) are not estimable from repeat-block variation and must be modeled separately.
25. Keep the DQE dimensionality unchanged: the empirical method analyzes the existing fourteen 1D axial curves and does not infer (DQE(u,v)).

26. Report paired frequency-specific Pearson diagnostics between each block's STP slope/intercept and the four DQE inputs. These correlations expose shared-calibration dependence but are diagnostic only; they are not added as extra DQE sensitivity terms because the MTF/NPS outputs already include the calibration transformation. Omit undefined coefficients when either variable has zero empirical variance.

### Metrological references for empirical Monte Carlo

- JCGM 100:2008/Amd.1:2026, *Nonlinearity in measurement models*, listed in the current BIPM Guides in Metrology catalogue: https://doi.org/10.59161/PPDI3267.
- JCGM 101:2008, *Propagation of distributions using a Monte Carlo method*: https://www.bipm.org/en/doi/10.59161/jcgm101-2008.
- JCGM GUM-1:2023 §5.4: propagation of distributions uses PDFs for input quantities; where inputs are correlated, a joint PDF is required.

The empirical complete-block resampling engine is motivated by these references but is narrower than a full JCGM 101 evaluation because it uses the observed repeat-block distribution and does not yet assign PDFs to fixed common Type B sources.

### Consequences of this update

- Implemented: typed complete-block input contract, STP/MTF/NPS/K_AD provenance checks, repeat-block Type A covariance, zero-variance correlation abstention, paired empirical Monte Carlo, deterministic seed/draw count, first-order comparison and synthetic tests.
- Not established: any empirical covariance from real detector acquisitions, adequacy of a physical repeat design, Type B probability distributions, common-source calibration bias, full cross-frequency/exposure covariance matrices, complete GUM coverage evaluation, physical DQE accuracy, full IEC conformity or clinical/equipment acceptance.
- The minimum five-block rule is an algebraic non-singularity floor, not a target sample size or validation criterion.

## Revisit triggers

Revisit after physical end-to-end acquisition using a qualified mammography detector, traceable beam-quality/spectrum measurements, STP response calibration, seven-level flat fields, orthogonal test-edge images and detector-plane K_AD measurements. Compare curves and uncertainty with an independent qualified reference method under physicist review.
