# ADR-0013 — NNPS-based research DQE calculation for mammography

- **Status:** Accepted for a restricted research implementation
- **Date:** 2026-12-12
- **Scope:** Phase 3 — Quantitative Self-Testing / Phantom QA
- **Related:** ADR-0006 through ADR-0012; src/oncoprecision/phantom/dqe.py

## Context

The seven-level NPS series and directional slanted-edge MTF extractors provide the main measured image-domain inputs for a mammography DQE study. DQE also requires an incident photon-fluence-per-air-kerma factor for the beam quality and measured incident air kerma at the detector plane, as well as a defensible uncertainty model.

The NNPS-based formula used in several mammography research publications is:

\[
DQE(f)=\frac{MTF(f)^2}{q_0\,K_{AD}\,NNPS(f)}
\]

where \(q_0\) is incident photon fluence per unit air kerma for the characterized spectrum and \(K_{AD}\) is air kerma at detector entrance. Marshall et al. (2011) describe this NNPS-based form. The European Guidelines express the same relationship using \(SNR_{in}^{2}\times K_a\) in the denominator.

This must not be conflated with the exact IEC 62220-1-2 expression. Dobrzyńska et al. (2022) explicitly distinguish the IEC \(MTF^2 W_{in}/W_{out}\) method, where \(W_{in}=SNR_{in}^{2}K_{AD}\) and \(W_{out}\) is output NPS, from software that uses a different NNPS-based equation. The OncoPrecision implementation intentionally identifies its calculation as the Marshall NNPS-based research formulation and makes no IEC conformity claim.

## Decision

1. Implement two directional DQE curves for each of the seven NPS levels, for 14 curves in total.
2. Require a measured MammographyNPSMultiLevelResult with all seven prescribed levels and both horizontal/vertical NNPS profiles.
3. Require two independent presampling MTF images, one aligned to horizontal NNPS and one to vertical NNPS. Require zero frequency / unity DC normalization, finite ordered samples and no extension beyond directional Nyquist.
4. Require the horizontal and vertical MTF acquisitions to share the same manual exposure-setting reference and physical phantom/tool geometry.
5. Require an externally supplied \(q_0\) calibration, incident-spectrum reference, fluence-calculation reference, beam-quality reference, measured first HVL and uncertainty reference. Never infer \(q_0\) from kVp or filter text.
6. Require detector-plane \(K_{AD}\) from a calibrated dosimeter for each of the seven levels, including detector-plane geometry-correction evidence and uncertainty.
7. Link every KAD record to the exact NPS exposure-level ID and acquisition-setting ID. Reject KAD references that merely share a numeric exposure multiplier but belong to a different acquisition record.
8. Require consistent dosimeter calibration, correction method and measurement position across the seven KAD measurements.
9. Require per-frequency MTF and NNPS relative standard uncertainty vectors, q0/KAD relative uncertainty and an explicit referenced independence attestation for RSS propagation.
10. Interpolate MTF onto the NNPS grid only within overlapping measured frequencies; omit unsupported, non-finite or zero-NNPS bins and never extrapolate.
11. Preserve DQE values above unity and flag them for review; do not clip or repair the result.
12. Label the output state CALCULATED to distinguish a derived DQE result from a direct measurement.

## Alternatives considered

- Claim exact IEC 62220-1-2 conformity for the NNPS-based equation: rejected because the IEC Win/Wout formulation is not the same as the NNPS-based expression implemented here.
- Infer q0 from kVp/anode/filter DICOM tags: rejected because incident photon fluence per unit air kerma depends on the actual beam spectrum and requires external characterization.
- Reuse console feedback or phantom SD² as detector-plane KAD: rejected because the DQE input needs detector-plane incident air kerma with dosimeter and geometry traceability.
- Match KAD and NPS only by a numeric exposure multiplier: rejected because the exact level identity and acquisition-setting reference must be auditable.
- Interpolate or extrapolate outside MTF sampling range: extrapolation is rejected; unsupported frequency bins are omitted.
- Calculate uncertainty assuming independence without evidence: rejected. RSS is allowed only with an explicit, referenced independence attestation.
- Clip DQE above unity: rejected; values are preserved and flagged for investigation.

## Consequences and limitations

- Implemented: seven-level NPS input validation; two-direction MTF validation; external q0/HVL/spectrum provenance; seven detector-plane KAD records linked to NPS exposure/acquisition IDs; directional frequency interpolation without extrapolation; zero-NNPS bin omission; RSS relative uncertainty with explicit independence attestation; expanded uncertainty; above-unity warning; auditable per-level reference serialization.
- Not implemented: exact IEC Win/Wout computation, photon-spectrum generation, q0 derivation, dosimeter calibration, detector-plane correction calculation, MTF/NPS acquisition, full GUM uncertainty budget, covariance handling, 2D DQE, standard conformity, manufacturer threshold, equipment acceptance or clinical interpretation.
- The code is an initial research calculation. Synthetic tests do not establish physical DQE accuracy, metrological traceability, clinical effectiveness or regulatory conformity.

## Revisit triggers

Revisit after a physical seven-level flat-field NPS series, two physical orthogonal edge MTF acquisitions, a documented incident spectrum and q0 calculation, first-HVL evidence, detector-plane air-kerma measurements and qualified medical-physicist comparison. A separate IEC clause-by-clause implementation is required before any exact-IEC conformity claim.
