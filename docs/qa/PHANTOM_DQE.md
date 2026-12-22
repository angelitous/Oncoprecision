# Mammography DQE — NNPS-based research formulation

## Scope and explicit method choice

This module calculates direction-specific detective quantum efficiency (DQE) at seven exposure levels using a published NNPS-based formulation:

\[
DQE(f)=\frac{MTF^2(f)}{q_0\,K_{AD}\,NNPS(f)}
\]

where:
- \(MTF(f)\) is the presampling modulation transfer function in the same detector direction as the NNPS profile.
- \(q_0\) is incident photon fluence per unit air kerma for the measured anode/filter/beam-quality spectrum.
- \(K_{AD}\) is incident air kerma measured or traceably corrected to the detector plane.
- \(NNPS(f)\) is normalized noise power spectrum at the matching exposure level and direction.

This is the NNPS-based formulation presented by Marshall et al. (2011), Eq. (2). It must **not** be described as the exact \(W_{in}/W_{out}\) equation in IEC 62220-1-2. Dobrzyńska et al. (2022) explicitly distinguish their exact IEC \(DQE=MTF^2(W_{in}/W_{out})\) calculation, with \(W_{out}=NPS_{out}\), from software implementations that use an NNPS-based equation.

OncoPrecision labels this implementation a **research DQE method using the published NNPS formulation**. It does not claim full IEC 62220-1-2 conformity or regulatory compliance.

## Inputs that must already exist

One calculation requires all of the following:

1. A measured seven-level mammography NPS series at exactly 1/8, 1/4, 1/2, 1, 2, 4 and 8 times a declared reference incident-air-kerma level. The 1× identity and acquisition invariants must already have passed the series module.
2. Two distinct presampling MTF edge acquisitions with artifact references and SHA-256 hashes. Both must use the same documented manual exposure-setting reference, phantom, edge tool and physical geometry. Their MTF normal directions must be aligned to the horizontal and vertical NNPS axes within the study-configured angular tolerance.
3. A spectrum-specific \(q_0\) value in photons/mm²/µGy. The value must come from a documented spectrum/fluence calculation and calibration record. It is not looked up from a generic kVp/filter table and is not inferred from DICOM metadata. The record includes a beam-quality reference, measured first HVL in mm Al and its measurement reference, plus manufacturer/model, kVp, anode/target and filter details.
4. Seven independent detector-plane \(K_{AD}\) records. Every record requires a calibrated-dosimeter source, measurement reference, dosimeter calibration reference, measurement-position reference, detector-plane geometry-correction method, and relative standard uncertainty. Console feedback is not accepted as detector-plane dosimetry.
5. A relative standard uncertainty vector for each directional MTF curve and each directional NNPS profile, with a source reference. The uncertainty arrays must align with their respective spatial-frequency grids.
6. An explicit, referenced attestation that the relative uncertainty components are independent before this module applies root-sum-of-squares propagation.

The q0 calibration beam quality must match the seven-level NPS acquisition: manufacturer/model, kVp, anode/target, filter type and filter material. The first-HVL value and beam-quality evidence references are preserved in the DQE result; the code does not infer HVL from kVp. DQE is blocked if the NPS series used an offset-only calibration exception, because matching MTF across calibration states has not been established.

## Direction and frequency handling

The module creates 14 independent curves: horizontal and vertical DQE at each of the seven exposure multipliers.

MTF is linearly interpolated onto the respective measured NNPS frequency axis only where the frequency lies within the MTF measurement range. It does not extrapolate. It does not rotate a curve to create another direction. A horizontal NNPS uses the presampling MTF whose edge normal is aligned horizontally; vertical NNPS uses the orthogonal direction.

Frequency bins with zero or non-positive NNPS are omitted rather than divided by zero. Non-finite/negative spectral values, frequency-axis mismatches, insufficient valid bins or MTF data beyond its declared directional Nyquist result in abstention. No smoothing, polynomial fitting, clipping or frequency extrapolation is performed.

DQE values greater than 1 are retained and flagged for review; they are not clipped to the interval [0,1]. Such results require investigation of spectrum, q0, detector-plane kerma, inverse response, MTF, NNPS and geometry.

## Uncertainty propagation

The current research implementation propagates externally supplied relative standard uncertainties as:

\[
u_{r,DQE}(f)=
\sqrt{
(2u_{r,MTF}(f))^2+
u_{r,q_0}^2+
u_{r,K_{AD}}^2+
u_{r,NNPS}(f)^2
}
\]

It then calculates standard uncertainty \(u_{DQE}=DQE\cdot u_{r,DQE}\) and expanded uncertainty \(U=k\,u_{DQE}\), using the configured coverage factor \(k\).

This is a first-order product/quotient propagation under an explicit independence attestation. It is **not** a complete GUM uncertainty budget: the code does not estimate covariance, derive NNPS uncertainty from ROI count, derive MTF uncertainty from edge sampling, or independently validate q0/KAD uncertainty. The source uncertainty records and the independence attestation must be reviewed by the responsible medical physicist/metrologist.

## Output and restrictions

Each curve preserves:
- Exposure multiplier and direction.
- Spatial-frequency values, interpolated MTF, measured NNPS and calculated DQE.
- q0, detector-plane KAD and input photon fluence \(q_0 K_{AD}\).
- Relative standard, standard and expanded uncertainty values and coverage factor.
- Number of available, valid and omitted frequency bins.

The serialized result also preserves scanner/beam-quality scope, NPS processing/linearization references, both MTF artifact references and SHA-256 hashes, q0 spectrum/calculation/calibration references, detector-plane kerma/dosimeter/geometry references and uncertainty independence reference.

The result is **not** an equipment PASS/FAIL, phantom acceptance decision, clinical performance score, regulatory certification or exact IEC 62220-1-2 result. Synthetic tests validate arithmetic and input gates only. Physical spectrum/q0 characterization, traceable detector-plane dosimetry, two-direction edge validation and physicist reference comparisons remain mandatory.

## Validation coverage

Synthetic tests cover:
- The NNPS-based DQE equation at each frequency.
- Fourteen curves across seven levels and two directions.
- Relative uncertainty propagation and expanded uncertainty.
- No MTF extrapolation and omission of zero-NNPS bins.
- Retention and warning for DQE values above unity.
- Beam-quality/q0 consistency, calibrated dosimeter provenance and detector-plane geometry correction.
- MTF axis alignment, distinct edge-image artifacts, shared phantom/tool geometry and matching calibration/processing/linearization references.
- Seven-level identity, offset-calibration gate and uncertainty source requirements.
- Abstention for missing or malformed data.

Passing software tests does not establish physical detector performance or standards conformity.

## References

1. Marshall NW, Monnin P, Bosmans H, Bochud FO, Verdun FR. Image quality assessment in digital mammography: part I. Technical characterization of the systems. *Physics in Medicine and Biology*. 2011;56:4201–4220. https://doi.org/10.1088/0031-9155/56/14/002
2. Dobrzyńska M, Wysocka-Rabin A, Fabiszewska E, Pasicz K, et al. New Software for DQE Calculation in Digital Mammography Compliant with IEC 62220–1-2. *Journal of Digital Imaging*. 2022;35:1069–1078. https://doi.org/10.1007/s10278-021-00546-y
3. International Electrotechnical Commission. *IEC 62220-1-2:2007, Medical electrical equipment — Characteristics of digital X-ray imaging devices — Part 1-2: Determination of the detective quantum efficiency — Detectors used in mammography*. https://webstore.iec.ch/en/publication/6617
