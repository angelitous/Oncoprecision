# Seven-level mammography NPS exposure-series orchestration

## Purpose

The single-level NPS engine returns one 2D NPS/NNPS result for one fixed detector exposure level. This module coordinates seven independently analyzed results and checks their measured incident-air-kerma levels against the seven-level design described in the FDA FFDM Class II special-controls guidance:

\[
0.125,\;0.25,\;0.5,\;1,\;2,\;4,\;8
\]

times a declared reference incident-air-kerma level.

The module is an orchestration and consistency layer. It does not acquire images, re-run the NPS calculation, interpolate curves, calculate DQE/NEQ or issue equipment acceptance.

## Required inputs

The caller supplies:
- Seven MammographyNPSResult objects, each produced independently by the single-level NPS engine.
- A declared exposure multiplier for each result, exactly one per prescribed level.
- A study ID and scanner-profile reference.
- A traceably documented reference incident-air-kerma value and reference-level ID.
- A study-specific relative kerma tolerance. There is no universal software default.

The 1× NPS result must match the declared reference-level ID. The actual measured mean incident air kerma for each result is compared with the target:

\[
K_{\mathrm{target},i}=m_i K_{\mathrm{reference}}
\]

\[
\delta_i =
\frac{|K_{\mathrm{measured},i}-K_{\mathrm{target},i}|}
{K_{\mathrm{target},i}}\,100\%
\]

Every level must satisfy the declared tolerance. mAs is not used as a substitute for measured incident air kerma.

## Continuity checks across levels

The orchestrator verifies that all seven results describe the same:
- Manufacturer and model, scanner profile, kVp, anode/target and filter combination.
- Exposure-control mode, detector type/configuration and flat-field correction state/reference.
- Detector pixel spacing/source, analysis-region physical dimensions, NPS window/overlap, trend-removal method and spatial-frequency grids.
- Linearized signal units, image-processing pipeline, inverse-response reference, kerma source/kind and NPS method/version.

mAs and the acquisition-setting reference may vary with exposure level; the acquisition-setting references must remain individually identifiable.

The detector-calibration-state reference must remain unchanged across the seven levels unless the study explicitly invokes the offset-only exception:
1. The multi-level configuration enables the exception.
2. An approved offset-calibration policy reference is supplied.
3. Each level at which the calibration-state reference changes carries an offset-calibration event reference and an explicit attestation that the change was offset-only.
4. Once the new calibration-state reference appears, it must persist through subsequent levels unless a separately documented offset event is supplied.

An offset-only change remains a review-required event. The software does not inspect the external calibration record or prove that the event was limited to offset calibration; the attestation and event reference must be verified by the responsible physicist.

FDA guidance states that the exposure-level series should be performed without recalibration of the image receptor, except that offset calibrations may be repeated in clinical practice. This implementation encodes that exception as an explicit, traceable event rather than allowing general recalibration. It does not automate or trigger an actual calibration.

## Outputs

The series result retains seven individual NPS results and a summary per level, including requested multiplier, target and measured kerma, relative deviation, exposure-level and acquisition-setting references, detector-calibration state, offset event, source pixel count, image count, ROI count, NPS units and NNPS availability.

The summary serializer can omit the large 2D spectra or embed all seven per-level NPS results. The individual outputs remain distinct; the orchestrator does not average or replace them with a single curve.

## Relationship to DQE and IEC 62220-1-2

FDA's FFDM special-controls guidance describes NPS as a function of spatial frequency and exposure level, and specifies seven exposure levels at 1/8, 1/4, 1/2, 1, 2, 4 and 8 times the reference level. It also requests DQE calculations using NPS curves at each of the seven levels.

The current OncoPrecision implementation validates the seven-level acquisition series but does not calculate DQE.

DQE remains blocked until the complete applicable IEC method and input data have been implemented and independently validated, including the incident photon-fluence spectrum / inverse-response normalization, MTF, required geometry and radiation-quality inputs, calibration traceability and uncertainty treatment. No DQE, NEQ, detector acceptance threshold or regulatory-conformity claim is made by this module.

## Validation status

Synthetic tests verify:
- Exact presence of all seven multipliers and sorting.
- Actual incident-air-kerma ratio tolerance and 1× reference identity.
- Scanner, kVp, target/filter, pipeline, linearization and acquisition-setting consistency.
- Detector-calibration continuity, including the explicitly attested offset-only exception and persistence of the post-event calibration state.
- Rejection of missing/duplicated levels, non-evaluable NPS outputs and invalid study configuration.
- Serialization of seven independent NPS results without non-finite JSON values.

Synthetic tests do not validate physical exposure linearity, detector calibration continuity, clinical offset-calibration procedures, metrological traceability or DQE performance. Physical seven-level acquisition and qualified medical-physicist review remain required.

## References

1. U.S. Food and Drug Administration. Full Field Digital Mammography System — Class II Special Controls Guidance for Industry and FDA Staff. Issued March 27, 2012; Section 8, Physical Laboratory Testing, Noise Analysis and DQE. https://www.fda.gov/medical-devices/guidance-documents-medical-devices-and-radiation-emitting-products/full-field-digital-mammography-system-class-ii-special-controls-guidance-industry-and-fda-staff
2. International Electrotechnical Commission. IEC 62220-1-2:2007, Medical electrical equipment — Characteristics of digital X-ray imaging devices — Part 1-2: Determination of the detective quantum efficiency — Detectors used in mammography. https://webstore.iec.ch/en/publication/6617
