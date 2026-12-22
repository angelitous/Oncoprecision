# ADR-0009 — Phantom repeatability and temporal intermediate precision

- **Status:** Accepted for an initial engineering implementation
- **Date:** 2026-12-11
- **Scope:** Phase 3 — Quantitative Self-Testing / Phantom QA
- **Related:** ADR-0006, ADR-0007, ADR-0008; \`src/oncoprecision/phantom/precision.py\`

## Context

The uniformity and response/noise extractors produce continuous phantom QA metrics, but single measurements do not characterize their dispersion across independent acquisitions. The next useful software layer is a controlled precision analysis over repeated phantom runs.

ISO 5725-1:2023 distinguishes precision under repeatability conditions from reproducibility conditions. Repeatability holds method, item, operator, equipment, facility and short measurement interval constant. Reproducibility involves different facilities and operators/equipment. Intermediate conditions can vary one or more factors. The IAEA mammography phantom-analysis study has separately examined repeated images without phantom movement and with small positioning changes, illustrating why acquisition repeatability and positioning effects should not be conflated. More recent IAEA multi-country data also report that cross-facility comparisons are limited by heterogeneous systems, protocols and phantom builds.

## Decision

1. Implement a balanced one-way random-effects ANOVA over repeated acquisitions nested within sessions.
2. Keep facility, scanner profile, operator, phantom, protocol/version, metric/unit, method and processing pipeline fixed within one study.
3. Estimate within-session repeatability variance, between-session variance and the combined within-facility temporal intermediate-precision variance.
4. Require at least two temporally separated sessions and at least two independent acquisitions per session; reject unbalanced designs.
5. Require distinct source image SHA-256 values and source-measurement references for every replicate.
6. Require timezone-aware acquisition timestamps, a configured maximum within-session interval and a configured minimum gap between sessions.
7. Preserve source measurement, image-artifact and environmental-condition references per observation.
8. Retain negative raw method-of-moments session variance estimates while constraining the reported variance component to zero and requiring review.
9. Report coefficients of variation only as optional descriptive measures, and omit them when the grand mean is zero.
10. Transfer continuous estimates to the separate Equipment QA registry as \`QAMeasurement\` values only. No tolerance, baseline or automatic acceptance is introduced.

## Alternatives considered

- Label the between-session component as reproducibility: rejected because no different facilities, operators or measuring systems are sampled.
- Use unbalanced data with a shortcut effective sample size: rejected for the initial version; the engine requires balanced sessions so the estimator and assumptions remain explicit.
- Estimate precision by re-running analysis on the same image: rejected because re-analysis does not represent an independent acquisition.
- Add universal pass/fail thresholds or reference ranges: rejected because these require equipment-, protocol- and institution-specific authorization.
- Implement a full interlaboratory ISO 5725 design now: deferred until independent centers, operators, scanners and comparable phantom protocols are available.

## Consequences and limitations

- Implemented: balanced one-way random-effects method-of-moments estimates; repeatability SD; between-session SD; within-facility temporal intermediate-precision SD; optional CV; ANOVA audit values; per-observation provenance; abstention on invalid designs; Equipment QA measurement adapter.
- Not implemented: inter-operator, inter-scanner or inter-laboratory reproducibility; variance-component confidence intervals; normality/residual diagnostics; positioning-factor decomposition; sample-size adequacy; measurement uncertainty budgets; manufacturer thresholds; equipment acceptance; physical phantom validation.
- Synthetic unit tests verify software arithmetic only. No physical phantom precision or physicist concordance is claimed.

## Revisit triggers

Revisit after obtaining a real repeated-acquisition series and independent physicist review. A separate crossed/nested design is required before adding operator, scanner or facility components.
