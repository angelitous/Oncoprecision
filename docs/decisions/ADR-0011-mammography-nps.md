# ADR-0011 — Single-exposure-level mammography NPS / NNPS extractor

- **Status:** Accepted for initial research implementation
- **Date:** 2026-12-12
- **Scope:** Phase 3 — Quantitative Self-Testing / Phantom QA
- **Related:** ADR-0006 through ADR-0010; \`src/oncoprecision/phantom/nps.py\`

## Context

The existing IAEA §4.2.9 module analyzes a sequence of exposures by fitting mean pixel value and ROI variance (SD²) against kerma/mAs. That is not a spatial-frequency noise measurement. IEC 62220-1-2 defines the output NPS over two spatial-frequency axes; NNPS is a convenient normalized representation. A published mammography implementation describes 100 mm × 100 mm flat fields, a 50 mm × 50 mm analysis region, 256 × 256 sub-ROIs with 128 pixel overlap, a four-million-source-pixel sampling reference and averaging 14 frequency bins next to each axis (excluding the axis).

FDA's FFDM special-controls guidance describes noise as NPS versus both spatial frequency and exposure level, and calls for seven levels from 1/8 to 8 times a reference exposure. DQE calculations use NPS curves across those levels. The initial software slice should therefore compute one exposure-level NPS robustly and leave multi-level orchestration and DQE as separate future modules.

## Decision

1. Implement one 2D NPS/NNPS result per fixed detector exposure level, using repeated independent flat-field images.
2. Accept only conventional 2D Digital Mammography For Processing SOP objects; reject For Presentation, DERIVED and multiframe images.
3. Require an externally linearized detector-signal matrix and preserve the inverse-response reference. Do not silently apply LUTs, rescale, display transforms or MONOCHROME inversion.
4. Require a single fixed acquisition signature, processing pipeline, linearization, flat-field correction state, calibration state and spacing source across all images.
5. Require incident air kerma values with explicit source type and unique evidence references. Do not relabel ESAK as incident air kerma; require a study-declared relative kerma tolerance and use one source class throughout the series.
6. Analyze a reviewed 50 mm × 50 mm region inside each flat-field image; require source field extent ≥100 mm × 100 mm.
7. Use 256 × 256 windows and 128-pixel overlap by default; allow configurable smaller windows for synthetic verification but flag deviations.
8. Optionally subtract a second-order 2D polynomial surface fitted over the complete analysis area before extracting windows.
9. Compute the periodogram ensemble with physical pixel-area scaling and an unnormalized 2D FFT; return the full 2D spectrum.
10. Derive 1D horizontal/vertical profiles from 14 neighboring bins per axis, excluding the central axis; calculate NNPS as NPS divided by squared mean linearized signal.
11. Treat four million source pixels as a sampling reference, not a device acceptance limit; emit review when the configured minimum is not met.
12. Keep Equipment QA authorization and physicist acceptance separate from the NPS measurement.

## Multi-level extension

ADR-0012 adds a separate seven-level exposure-series orchestrator. It consumes seven single-level NPS results and checks measured incident-air-kerma multipliers, system/processing invariants and detector-calibration continuity, including a documented offset-only exception. This does not change the single-level estimator and does not calculate DQE.

## Alternatives considered

- Reuse ROI SD²-versus-exposure output as NPS: rejected because a scalar variance does not preserve frequency-dependent noise structure.
- Return only 1D profiles: rejected because 2D NPS preserves anisotropy and supports the standard-derived 1D profiles.
- Divide NPS by kerma instead of mean signal squared and label it NNPS: rejected; the cited IEC-oriented implementation explicitly distinguishes the NNPS definition and reports alternative published tools using non-equivalent normalization.
- Combine seven exposure levels in the first software unit: deferred to keep each measured result traceable to one verified acquisition level. A separate orchestration layer must check calibration continuity and exposure multipliers.
- Calculate DQE from this single-level NPS: rejected; input fluence, SNR-in²/anode-filter spectrum, MTF, geometry, calibration and seven-level characterization have not been established.
- Add a generic NPS or NNPS acceptance threshold: rejected because it requires a model-specific baseline and qualified physicist authorization.

## Consequences and limitations

- Implemented: For Processing flat-field input contract; same-level acquisition and kerma consistency checks; detector-plane sampling; 50 mm region extraction; 2D NPS; 14-bin axis profiles; NNPS; optional quadratic trend removal; provenance and immutable result serialization; synthetic noise/trend/geometry tests.
- Not implemented: seven-exposure-level orchestration; full IEC 62220-1-2 validation; inverse response calculation; photon-fluence conversion; DQE/NEQ; dose or kerma metrology; uncertainty budget; physical detector validation; baseline comparisons or equipment acceptance.
- The method is informed by IEC and literature, but this implementation does not claim standard conformity or clinical/regulatory validity.

## Revisit triggers

Revisit after physical flat-field series at a documented reference exposure have been acquired with qualified signal linearization, detector calibration continuity and traceable incident-air-kerma measurements. Implement multi-level orchestration and DQE only after the applicable IEC clauses and all required input semantics have been independently reviewed.
