# ADR-0013 — NNPS-based research DQE formulation

- **Status:** Accepted for an initial research implementation
- **Date:** 2026-12-12
- **Scope:** Phase 3 — Quantitative Self-Testing / Phantom QA
- **Related:** ADR-0006 through ADR-0012; \`src/oncoprecision/phantom/dqe.py\`

## Context

Two published mammography workflows use different DQE equations.

Marshall et al. (2011), Eq. (2), give the NNPS-based expression:

\[
DQE(f)=\frac{MTF^2(f)}{q_0 K\,NNPS(f)}
\]

They define \(q_0\) from integration of the X-ray photon spectrum normalized by air kerma, and \(K\) as air kerma at the detector. For non-isotropic systems, they pair horizontal/vertical NNPS with the corresponding directional MTF.

Dobrzyńska et al. (2022) describe their exact IEC implementation as:

\[
DQE(u,v)=MTF^2(u,v)\frac{W_{in}(u,v)}{W_{out}(u,v)}
\]

with \(W_{in}=SNR_{in}^2 K\) and \(W_{out}=NPS_{out}\). They explicitly state that other programs use different DQE equations in which NNPS is the base value, while their exact IEC implementation uses NPS output. This is a material methodological distinction and must remain explicit in the code and its documentation.

## Decision

1. Implement the published Marshall et al. NNPS-based formulation as a research method, with its equation and source named directly.
2. Use the seven independently analyzed NNPS levels and the measured incident-air-kerma series; do not infer the exposure ratios from mAs.
3. Require an external, spectrum-specific \(q_0\) (photons/mm²/µGy) calibration with manufacturer/model/kVp/target/filter metadata, a beam-quality reference, and measured first HVL (mm Al) with its own measurement reference matching the NPS series.
4. Require independent calibrated-dosimeter \(K_{AD}\) records corrected to the detector plane with traceable measurement-position and geometry-correction references.
5. Require two distinct presampling MTF acquisitions, one per direction, aligned to their corresponding NNPS axes, from the same documented manual exposure setting, phantom and physical edge-tool geometry.
6. Require the same phantom/edge tool/physical geometry and matching scanner, beam quality, detector calibration, flat-field correction, processing pipeline, linearization and detector spacing across MTF and NPS.
7. Require per-frequency MTF/NNPS and per-input q0/KAD relative standard uncertainty records. Apply RSS only with an explicit, referenced independence attestation.
8. Interpolate MTF only onto measured NNPS frequencies inside the MTF domain; never extrapolate or smooth. Omit invalid/non-positive NNPS bins and preserve DQE values above unity with a warning.
9. Block DQE if the NPS series used the offset-only calibration exception, because matching MTF across calibration states is not established.
10. Explicitly state that this is **not** the exact IEC \(W_{in}/W_{out}\) method and does not claim full IEC 62220-1-2 compliance.

## Alternatives considered

- Label the NNPS equation as the exact IEC equation: rejected because Dobrzyńska et al. explicitly distinguish the exact \(W_{in}/W_{out}\) expression from NNPS-based alternatives.
- Implement the exact IEC equation immediately: deferred. It requires a fully validated output-noise \(NPS_{out}\) and input-noise \(W_{in}=SNR_{in}^2K\) pipeline in the standard's prescribed domains, including the Annex B SNR-in squared data. The current branch does not provide that exact input model.
- Infer q0 from a generic kVp/filter lookup: rejected because spectrum depends on equipment-specific waveform, target angle and filtration properties.
- Use detector console feedback as KAD: rejected because detector-plane dosimetry and geometry traceability are mandatory for this path.
- Combine or average the horizontal/vertical MTF curves: rejected for non-isotropic systems; direction-matched MTF and NNPS remain separate.
- Smooth, extrapolate or clip DQE values: rejected because these operations can materially alter the frequency-dependent result and hide data/calibration problems.

## Consequences and limitations

- Implemented: seven-level, two-direction NNPS-based DQE curves; q0/KAD inputs and traceability; MTF/NNPS direction alignment; source/processing/calibration invariants; no extrapolation; invalid-bin omission; DQE>1 review; uncertainty propagation under explicit independence attestation.
- Not implemented: exact IEC \(W_{in}/W_{out}\) equation; Annex B \(SNR_{in}^2\) pipeline; physical q0 spectrum generation; dosimeter calibration; full GUM covariance/uncertainty budget; physical phantom validation; manufacturer thresholds or equipment acceptance.
- No standards-conformity, regulatory, clinical or equipment acceptance claim is made.

## Revisit triggers

Revisit when the project has the exact IEC input model for \(W_{in}\) and \(W_{out}\), Annex B \(SNR_{in}^2\), physically validated response/MTF/NPS processing and traceable q0/KAD reference measurements. Until then, retain the NNPS-based research method and its explicit limitation.
