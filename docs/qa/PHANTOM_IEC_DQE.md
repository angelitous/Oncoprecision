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

## Uncertainty propagation — base IEC DQE API

This section documents the base `analyze_iec_mammography_dqe` pathway: first-order propagation using either externally attested independence or externally supplied per-frequency correlation matrices. It does not itself infer experimental correlations or run Monte Carlo. The separate paired repeat-block estimator and nonlinear empirical resampling implementation are documented in the section **Empirical shared-uncertainty characterization and Monte Carlo** below; it supplements this API and does not silently replace its externally supplied covariance inputs.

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

The base IEC DQE API does not perform a nonlinearity assessment. JCGM 100:2008/Amd.1:2026 addresses nonlinearity in measurement models; when first-order linearization is inadequate, propagation of distributions using JCGM 101:2008 or higher-order methods should be considered. The separate empirical engine below provides an observed-repeat-block Monte Carlo comparison, but it does not yet cover fixed Type B input distributions or a complete JCGM 101 evaluation.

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
- complete GUM uncertainty budget, including fixed Type B source models and effective coverage;
- physical repeatability and reproducibility results from real DQE acquisition blocks (the empirical software method is implemented, but no real blocks have yet been analyzed);
- manufacturer/model acceptance limits, automatic equipment PASS/FAIL, clinical diagnostic performance or regulatory certification.

Synthetic tests exercise the software chain and formula. They do not establish detector DQE accuracy or IEC conformity. A qualified medical physicist must review the acquisition conditions, calibration references, test objects, dosimetry, uncertainty sources and resulting curves before any equipment QA interpretation.


## Empirical shared-uncertainty characterization and Monte Carlo

Implemented in `src/oncoprecision/phantom/iec_empirical_uncertainty.py`.

### Experimental unit and paired design

The input is a set of complete, independently repeated measurement blocks. One block contains:
- One STP calibration with its own calibration reference, slope, intercept and fit (R^2).
- Two orthogonal presampling MTF measurements, each tied to that block's STP calibration.
- Seven independently acquired (NPS_{out}) exposure levels (1/8, 1/4, 1/2, 1, 2, 4 and 8 × reference), each with horizontal/vertical profiles and its exact detector-plane (K_{AD}) measurement.
- Image artifact references and SHA-256 values, acquisition settings, environmental reference, beam-quality/HVL references, detector-calibration state, flat-field-correction and processing-pipeline provenance.

The one STP calibration must be shared by both MTF directions and all seven NPS levels inside the block. Each block must have a distinct session, timestamp, STP calibration and source artifacts. The current estimator fixes facility, scanner, operator, phantom, protocol, beam quality/spectrum reference, dosimeter certificate, detector calibration state, flat-field correction, processing pipeline and detector-plane correction/position references across blocks. Incompatible scopes are rejected rather than pooled.

At least five independent blocks are required because a four-component sample covariance can only be full rank when the number of paired observations exceeds four. This is a mathematical floor, **not** a guarantee of statistical adequacy; the uncertainty of estimated correlations must be evaluated against the actual study design and number of repeats.

### STP calibration cross-correlation diagnostics

For every frequency bin, the result also reports paired Pearson correlations between the block-level STP response slope and each DQE component, and between the STP intercept and each component:
`MTF`, `SNR_in_squared`, `K_AD` and `NPS_out`. These are diagnostic dependence measures that make the shared calibration relationship visible. A coefficient is omitted when either variable has zero empirical variance; for example, a normalized MTF DC value cannot yield a Pearson correlation if it is exactly one in every block.

These STP-parameter correlations are **not added as extra DQE sensitivity terms**. The measured MTF and NPS values have already been derived using the block's shared STP calibration; adding slope/intercept again without an explicit measurement model would double-count their influence. Any future direct propagation of STP fit parameters must derive the dependency from the inverse-conversion equations and the raw acquisition model.

### Empirical relative covariance

For each exposure level, direction and frequency, the four paired measured components are:
[
(MTF,;SNR_{in}^{2},;K_{AD},;NPS_{out})
]

The estimator calculates the sample covariance of relative deviations from each component's block mean. It retains the full (4\times4) relative covariance matrix and computes Pearson correlations only when all four sample standard deviations are estimable.

At zero frequency the MTF curve is normalized to (MTF(0)=1). If this produces zero empirical variance, its Pearson correlation is undefined. The estimator preserves the valid covariance matrix (including the zero-variance row/column) and returns no correlation matrix for that bin. It does not replace undefined values with zero, identity or an independence assumption.

### Empirical Monte Carlo and first-order comparison

Each Monte Carlo realization selects one complete observed block with replacement. **The same block index is used for every frequency, both directions and all seven exposure levels**, retaining the observed shared-STP and cross-output dependencies. The exact nonlinear equation is evaluated for each selected block:
[
DQE=MTF^{2}\frac{SNR_{in}^{2}K_{AD}}{NPS_{out}}
]

The output contains the empirical Monte Carlo mean and standard uncertainty, median and 2.5th/97.5th percentiles, first-order relative uncertainty from (g=(2,1,1,-1)), the relative difference between first-order and Monte Carlo uncertainty, and the shift between the mean of the nonlinear DQE distribution and DQE evaluated at component means.

A first-order comparison tolerance is optional and must be declared by the study. Without a declared tolerance the comparison is reported as `NOT_ASSESSED`; the platform does not introduce a universal acceptance threshold. The empirical 2.5th/97.5th percentiles are repeat-block quantiles, **not** a GUM 95% coverage interval.

### Boundaries and pending evidence

- This is Type A characterization of the observed repeated-block variability; the platform does not create an experimental result until real, traceable blocks are supplied.
- Sources held fixed across all blocks (including the dosimeter calibration certificate, detector calibration state, flat-field correction and processing references) do not vary in this design. Their common Type B uncertainty, certificate bias and calibration drift are not estimated by repeatability and need a separately justified uncertainty model.
- The resampling distribution is an empirical discrete joint distribution. It preserves the paired block dependencies but is not a complete JCGM 101 evaluation of Type B input PDFs or a complete GUM budget.
- A larger and justified repeat design is required to establish useful covariance precision; five is only the minimum algebraic design gate.
- This analysis remains limited to fourteen one-dimensional axial DQE curves. It does not construct a full (DQE(u,v)) surface.
- Synthetic tests validate software behavior, not physical metrology, detector DQE accuracy, IEC conformity, clinical performance or equipment acceptance.

The Monte Carlo approach is motivated by the BIPM/JCGM framework for propagation of input distributions when first-order linearization may be inadequate. JCGM 101:2008 specifies propagation through a measurement model from assigned input PDFs; JCGM GUM-1:2023 states that correlated inputs require a joint PDF. The empirical block-resampling implementation is a deliberately narrower Type A approximation supported by observed repeated blocks; it is not a complete JCGM 101 evaluation, and separate probability models are required for fixed Type B sources. The current BIPM catalogue also lists JCGM 100:2008/Amd.1:2026, *Nonlinearity in measurement models*. This implementation references that guidance but does not claim conformity or a complete GUM uncertainty evaluation.

## Prospective repeat-study workflow

The empirical covariance engine is complemented by a prospective block-count planner, strict manifest loader and CLI workflow.

### Independent block acquisition requirements

- Each repeat block is one independent session and one Monte Carlo resampling unit.
- Each block requires a distinct STP calibration with at least three distinct source calibration artifacts and SHA-256 hashes. That STP calibration is shared by the block's two orthogonal MTF acquisitions and all seven NPS levels.
- Each block must record its measured first-HVL value and unique evidence reference. The study configuration must declare a reference first-HVL value (mm Al) and relative tolerance before analysis; values outside the band cause abstention.
- The two MTF acquisitions and seven NPS/K_AD acquisitions carry sequence indices 1–9. These must be unique and gap-free. The actual sequence can be randomized or counterbalanced by the acquisition protocol; it is never inferred from exposure multiplier.
- Five independent blocks remain only the algebraic full-rank floor for four covariance components, not a target sample size.

### Sample-size planner

\`oncoprecision plan-iec-dqe-repeat-study\` uses a Fisher-z confidence-interval precision approximation for prespecified Pearson correlations, with optional Bonferroni family-wise error control across curve × frequency-bin × component-pair comparisons.

Examples at 95% family-wise confidence and target absolute correlation CI half-width 0.20:
- One prespecified condition and six component pairs: 173 independent blocks.
- Fourteen axial curves × 128 frequency bins × six pairs: 514 independent blocks.

These are approximate precision-design examples assuming independent blocks and approximately bivariate-normal pairs. They are not a power calculation for detecting a specified non-zero correlation or a universal sample-size recommendation. Prespecify the inferential family and primary endpoint before collecting confirmatory blocks.

### Manifest and execution

- JSON schema: \`schemas/iec-dqe-repeat-study.schema.json\`, schema version 1.
- Strict loader: \`load_iec_dqe_repeat_manifest\`; rejects duplicate keys, unknown/missing fields and unsupported schema versions; records SHA-256 of the exact input manifest bytes.
- Planner CLI:

~~~powershell
oncoprecision plan-iec-dqe-repeat-study --study-id "IEC-DQE-PRIMARY-01" --target-correlation-half-width 0.20 --confidence-level 0.95 --curve-count 1 --frequency-bins-per-curve 1 --familywise-error-control --output-json "study-design.json"
~~~

- Analysis CLI:

~~~powershell
oncoprecision analyze-iec-dqe-repeat-study --manifest "iec-dqe-repeat-study.json" --output-dir "analysis-output"
~~~

The analysis writes \`iec_dqe_empirical_uncertainty.json\` with the exact input-manifest SHA-256 and structured analysis output. Exit code 0 means empirical software estimates were emitted; exit code 2 means the protocol or provenance gate abstained. This is not an equipment acceptance or clinical decision.

### Acquisition-order and beam-quality controls

The acquisition protocol is documented in [IEC DQE Repeatability Protocol](IEC_DQE_REPEATABILITY_PROTOCOL.md). It requires a study-declared HVL reference/tolerance, unique references and hashes for STP source acquisitions, and explicit randomized/counterbalanced acquisition-order indices. It rejects mixed beam-quality/operating scopes rather than pooling them. The design decision is recorded in [ADR-0015 — IEC DQE repeat-study design](../decisions/ADR-0015-iec-dqe-repeat-study-design.md).


## References

4. Joint Committee for Guides in Metrology (JCGM). *JCGM 100:2008/Amd.1:2026 — Evaluation of measurement data — Guide to the expression of uncertainty in measurement. Amendment 1: Nonlinearity in measurement models*. BIPM catalogue: https://www.bipm.org/en/web/guest/publications/guides ; DOI: https://doi.org/10.59161/PPDI3267
5. Joint Committee for Guides in Metrology (JCGM). *JCGM 101:2008 — Evaluation of measurement data — Supplement 1 to the GUM: Propagation of distributions using a Monte Carlo method*. BIPM: https://www.bipm.org/en/doi/10.59161/jcgm101-2008
6. Joint Committee for Guides in Metrology (JCGM). *JCGM GUM-1:2023 — Guide to the expression of uncertainty in measurement, Part 1: Introduction*. §5.4, including joint PDFs for correlated input quantities. https://www.bipm.org/en/committees/jc/jcgm/publications

1. International Electrotechnical Commission. *IEC 62220-1-2:2007 — Medical electrical equipment — Characteristics of digital X-ray imaging devices — Part 1-2: Determination of the detective quantum efficiency — Detectors used in mammography*. https://webstore.iec.ch/en/publication/6617
2. Dobrzyńska M, Wysocka-Rabin A, Fabiszewska E, et al. New Software for DQE Calculation in Digital Mammography Compliant with IEC 62220–1-2. *Journal of Digital Imaging*. 2022;35:1069–1078. https://doi.org/10.1007/s10278-021-00546-y
3. U.S. Food and Drug Administration. *Full Field Digital Mammography System — Class II Special Controls Guidance for Industry and FDA Staff*. Issued March 27, 2012; §8, Physical Laboratory Testing. https://www.fda.gov/medical-devices/guidance-documents-medical-devices-and-radiation-emitting-products/full-field-digital-mammography-system-class-ii-special-controls-guidance-industry-and-fda-staff
