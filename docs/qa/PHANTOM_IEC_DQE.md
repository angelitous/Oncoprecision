# IEC W_in / W_out mammography DQE equation path

## Scope and equation

This module connects the IEC signal-transfer (STP) inverse conversion, output-noise analysis, two orthogonal presampling MTF measurements and traceable detector-plane air kerma.

The equation used is:

\[
DQE(u,v)=MTF^2(u,v)\frac{W_{in}(u,v)}{W_{out}(u,v)}
\]

with:

\[
W_{in}=SNR_{in}^{2}\,K_{AD}
\qquad\text{and}\qquad
W_{out}=NPS_{out}
\]

The distinction from the NNPS-based research formulation is explicit: this path uses **absolute output NPS after inverse signal-transfer conversion**, not NNPS in the denominator. The implementation follows the published W_in/W_out equation path described for IEC 62220-1-2 and the related mammography software literature. It does **not** claim a complete IEC 62220-1-2 conformance assessment.

## Required inputs

### 1. Signal-transfer calibration and SNR input noise

A calibrated STP result is required. It records the source image series, detector calibration state, flat-field correction, pipeline, beam quality, first HVL and SNR-in-squared calculation.

The STP calibration fits mean pixel value against detector-plane incident air kerma. The implementation requires a positive response slope and the R² gate of at least 0.99 before inverse conversion is enabled.

The inverse-conversion relation is:

\[
I_{\Phi} =
\frac{PV-A}{B}\;SNR_{in}^{2}
\]

where \(A\) and \(B\) are the fitted offset and response slope and \(SNR_{in}^{2}\) is supplied from a separately documented beam-quality-specific calculation. The code does not infer SNR-in-squared or photon fluence from kVp, mAs, vendor labels or DICOM metadata.

NPS flat-field images and both MTF edge images must be raw For Processing inputs and must use the same STP calibration, detector calibration state, flat-field correction and image-processing pipeline. Already-linearized input is rejected to prevent double conversion.

### 2. Output NPS

Each of the seven exposure levels has its own flat-field NPS series. The STP inverse conversion is applied to every source image before the NPS is calculated. Each level preserves source image references/hashes, detector calibration, pipeline, linearization reference, exposure-setting reference, incident-air-kerma source and environmental record.

The seven measured levels are:

\[
\frac18,\;\frac14,\;\frac12,\;1,\;2,\;4,\;8
\]

times the reference incident-air-kerma level.

The single-level NPS engine returns a 2D NPS and its horizontal/vertical axis profiles. The current DQE implementation combines each directional MTF with the corresponding one-dimensional axis profile. It therefore emits **14 one-dimensional DQE curves** (seven levels × two detector-axis directions). These are horizontal/vertical axial cuts from the measured 2D noise spectrum, not a full two-dimensional DQE(u,v) surface.

Only positive, finite W_out values within the overlapping MTF frequency range are evaluated. Zero/negative output-noise bins and bins outside the MTF measurement range are omitted, not extrapolated or replaced. The code retains the count of input, valid and omitted frequency bins.

### 3. Presampling MTF

Two distinct edge images are required:
- one MTF with its normal aligned to the horizontal detector-frequency axis;
- one MTF with its normal aligned to the vertical detector-frequency axis.

Both are transformed using the same STP calibration as the NPS images. The module checks image identity/hash, detector and beam-quality signature, detector-calibration/flat-field/pipeline provenance, physical pixel spacing, tool geometry, reference acquisition setting, measured frequency range and directional Nyquist.

MTF is interpolated onto each measured NPS profile grid only within the common frequency interval. No extrapolation is used.

### 4. Detector-plane kerma

For each of the seven NPS exposure levels, a separate K_AD reading is required. Each record must:
- originate from a calibrated dosimeter;
- have a unique measurement reference;
- identify the exact NPS exposure level and acquisition-setting reference;
- document detector-plane position and geometry correction;
- include a relative standard uncertainty and source reference.

The measured K_AD is checked against the seven-level reference and against the air-kerma value associated with the NPS images using the study-declared tolerance. The software performs no dosimeter calibration or geometry correction itself.

## Uncertainty propagation

The implementation accepts externally justified, frequency-specific relative standard uncertainties for horizontal/vertical MTF and W_out, plus the STP SNR-in-squared and K_AD relative standard uncertainties.

Two mutually exclusive modes are supported:

### Independence-attested RSS mode

Under an explicit, referenced independence attestation it propagates the relative standard uncertainty by first-order root-sum-of-squares:

\[
u_r(DQE)=
\sqrt{
(2u_r(MTF))^2+
u_r(SNR_{in}^{2})^2+
u_r(K_{AD})^2+
u_r(NPS_{out})^2
}
\]

This preserves the original v1 workflow. An independence attestation is evidence supplied by the study owner; software does not infer independence because inputs originate from separate files or modules.

### Frequency-specific covariance mode

A study may instead supply one correlation matrix for every exposure level, direction and NPS frequency bin: 7 levels × 2 directions = 14 records. Each record carries:
- The exact exposure multiplier and HORIZONTAL/VERTICAL axis.
- The exact frequency vector from the matching NPS output profile.
- One 4×4 Pearson correlation matrix for each frequency bin.
- A source reference to the uncertainty/covariance budget.

The fixed component order is:

\[
(MTF,\;SNR_{in}^{2},\;K_{AD},\;NPS_{out})
\]

For the measurement model \(DQE=MTF^2\,SNR_{in}^{2}\,K_{AD}/NPS_{out}\), the relative log-sensitivity vector is \(g=(2,1,1,-1)\). If \(D\) is the diagonal matrix of marginal relative standard uncertainties and \(R\) is the correlation matrix of the input estimates, the first-order law of propagation is:

\[
u_r^2(DQE)=g^TDRDg
\]

The negative sensitivity for \(NPS_{out}\) is applied to the sensitivity vector, not embedded in the input correlation matrix. The implementation validates every per-bin matrix for finite elements, coefficient bounds [-1,1], symmetry, unit diagonal and positive semidefiniteness. The frequency axis must match the NPS profile exactly; missing, duplicated, malformed or unsupported records cause abstention.

The result retains the marginal component uncertainties, the selected correlation matrix at every valid output frequency, covariance contribution to relative variance and the source reference. Positive/negative covariance terms can increase or decrease the combined variance; the complete matrix must be positive semidefinite and the final combined variance non-negative.

### Scope and limitations

Both modes use first-order linearized uncertainty propagation. Neither estimates the covariance matrices from the raw acquisitions; the correlation inputs and their evidence references must be supplied by the study/physicist. The independence mode remains an explicit assumption, never a silent default.

The covariance mode models within-frequency covariance among the four inputs at each exposure/direction. It does **not** model cross-frequency covariance, cross-exposure covariance, shared calibration covariance across the 14 curves, degrees of freedom, probability distributions or a complete uncertainty budget. The reported coverage factor does not by itself establish a coverage probability or effective degrees of freedom.

The method does not perform a nonlinearity assessment. JCGM 100:2008/Amd.1:2026 states that when nonlinearity is significant, Monte Carlo propagation under JCGM 101:2008 or higher-order Taylor terms should be considered. Physical covariance characterization and an appropriate non-linear propagation study remain separate validation work.

This is not a complete GUM uncertainty evaluation. The uncertainties are evidence inputs supplied by the study operator/physicist; the program does not derive the frequency-dependent MTF or W_out uncertainty internally.

## Input restrictions and review controls

- A seven-level NPS result with every prescribed multiplier exactly once is required.
- The 1× NPS result must match the declared reference exposure level and reference detector-plane kerma.
- NPS and MTF must use one scanner profile, beam-quality/detector signature, STP calibration, detector-calibration state, flat-field correction state and image pipeline.
- An offset-only detector recalibration exception in the NPS series blocks DQE; equivalence of MTF across changed calibration states has not been demonstrated.
- The horizontal and vertical MTF acquisitions must use distinct source images but the same declared 1× reference acquisition setting and common test-tool geometry.
- W_out must be measured with the same inverse signal-transfer calibration and must use the dimensionally consistent photon-fluence NPS unit.
- DQE values above unity are retained, not clipped, and cause a review warning.

## Current implementation boundary

Implemented:
- raw For Processing NPS image inverse conversion via the selected STP calibration;
- raw For Processing MTF image inverse conversion using that same STP calibration;
- seven-level NPS consistency, calibration and source-image provenance checks;
- horizontal/vertical MTF assignment and measured-frequency alignment;
- seven detector-plane K_AD measurements linked to exact NPS exposure/acquisition identifiers;
- W_in/W_out equation calculation, positive finite W_out handling, no-extrapolation rule and uncertainty propagation;
- serialization of 14 directional curves and their provenance.

Not implemented or not physically established:
- a full two-dimensional DQE(u,v) map (the current product is 1D horizontal/vertical axial cuts);
- independent validation of the full IEC 62220-1-2 acquisition and analysis sequence;
- physical test-object, spectrum, SNR-in-squared, inverse response and detector calibration validation;
- complete GUM uncertainty budget/covariance modelling;
- repeatability and reproducibility of the full DQE workflow;
- manufacturer/model acceptance limits, automatic equipment PASS/FAIL, clinical diagnostic performance or regulatory certification.

Synthetic tests exercise the software chain and formula. They do not establish detector DQE accuracy or IEC conformity. A qualified medical physicist must review the acquisition conditions, calibration references, test objects, dosimetry, uncertainty sources and resulting curves before any equipment QA interpretation.

## References

1. International Electrotechnical Commission. *IEC 62220-1-2:2007 — Medical electrical equipment — Characteristics of digital X-ray imaging devices — Part 1-2: Determination of the detective quantum efficiency — Detectors used in mammography*. https://webstore.iec.ch/en/publication/6617
2. Dobrzyńska M, Wysocka-Rabin A, Fabiszewska E, et al. New Software for DQE Calculation in Digital Mammography Compliant with IEC 62220–1-2. *Journal of Digital Imaging*. 2022;35:1069–1078. https://doi.org/10.1007/s10278-021-00546-y
3. U.S. Food and Drug Administration. *Full Field Digital Mammography System — Class II Special Controls Guidance for Industry and FDA Staff*. Issued March 27, 2012; §8, Physical Laboratory Testing. https://www.fda.gov/medical-devices/guidance-documents-medical-devices-and-radiation-emitting-products/full-field-digital-mammography-system-class-ii-special-controls-guidance-industry-and-fda-staff
