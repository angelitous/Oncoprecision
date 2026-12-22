# ADR-0012 — Seven-level mammography NPS series orchestration

- **Status:** Accepted for an initial research implementation
- **Date:** 2026-12-12
- **Scope:** Phase 3 — Quantitative Self-Testing / Phantom QA
- **Related:** ADR-0006 through ADR-0011; src/oncoprecision/phantom/nps_series.py

## Context

FDA's FFDM Class II special-controls guidance describes NPS measurement versus spatial frequency and exposure level, and seven exposure levels at 1/8, 1/4, 1/2, 1, 2, 4 and 8 times a reference exposure. It also describes DQE calculations using NPS measurements from each of the seven levels.

The single-level NPS engine already generates independent 2D NPS/NNPS results. The missing workflow layer is to verify that seven results form a coherent exposure series, based on measured incident air kerma and consistent detector/system conditions.

## Decision

1. Implement a separate orchestration module that accepts seven already-computed MammographyNPSResult values.
2. Require exactly one result per multiplier (1/8, 1/4, 1/2, 1, 2, 4, 8).
3. Compare measured mean incident air kerma at each level with the multiplier times a documented reference kerma; use a study-specific tolerance, not a universal default.
4. Require the 1× result to match the declared reference-level identity.
5. Require identical scanner profile/manufacturer/model, kVp, target/filter, exposure-control mode, detector configuration, flat-field correction, detector sampling, signal units, linearization/pipeline references and spatial-frequency grids.
6. Allow mAs and acquisition-setting references to vary across the exposure levels but require unique references for audit.
7. Require a constant detector-calibration-state reference unless an explicit offset-only exception is invoked.
8. For an offset-only change, require a referenced policy, per-level event record and explicit attestation. The changed calibration-state reference must persist through subsequent levels unless a second documented offset event is supplied. Mark the result review-required; the code does not independently verify the external event.
9. Preserve every NPS result independently and do not merge the seven curves.
10. Keep DQE/NEQ and equipment acceptance outside this module until their separate required inputs and validation are complete.

## Alternatives considered

- Infer exposure multipliers from mAs: rejected because the workflow compares actual incident air kerma to the reference level and does not assume mAs is a dosimetric proxy.
- Accept six or fewer levels: rejected because this workflow is explicitly for the seven-level design.
- Allow any detector recalibration: rejected. The only exception is a declared, referenced and attested offset-only calibration repeat.
- Permit an offset-only event without a record: rejected because the event must be auditable.
- Permit a calibration-state ID to revert after an offset event without a second event: rejected because it would imply an unrecorded second calibration change.
- Average the seven curves into one NPS result: rejected because exposure level is an independent dimension of the detector noise characterization.
- Calculate DQE from the seven NPS outputs alone: rejected because input fluence/spectrum, MTF, radiation-quality, geometry and traceability requirements are not yet implemented or physically validated.

## Consequences and limitations

- Implemented: seven-level multiplier validation; actual incident-air-kerma ratio checks; 1× reference identity; invariant acquisition/processing/frequency-grid checks; calibration-state continuity; offset-only exception attestation; retained per-level NPS results; summary and optional full-curve serialization.
- Not implemented: image acquisition orchestration, detector-control commands, actual offset calibration, spectrum/fluence conversion, MTF-to-DQE integration, DQE/NEQ calculation, uncertainty budget, physical seven-level validation or acceptance thresholds.
- No claim of complete IEC 62220-1-2 implementation, regulatory conformity or clinical validity is made.

## Revisit triggers

Revisit after a physical seven-level flat-field series demonstrates air-kerma ratios, unchanged detector calibration (or documented offset-only events), consistent response linearization and NPS repeatability. DQE work requires a separate IEC clause-by-clause input and validation review.
