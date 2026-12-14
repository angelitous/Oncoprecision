# Phantom precision analysis — repeatability and temporal intermediate precision

## Purpose

This module estimates the dispersion of one continuous phantom QA metric across independent acquisitions. It separates:

- **Repeatability:** within-session dispersion under one declared fixed configuration.
- **Temporal intermediate precision:** the combination of within-session dispersion and between-session variation over time within one facility, scanner profile and operator.

These are precision estimates, not trueness/agreement with a reference value, equipment acceptance or clinical image-quality scores.

## Measurement model

The implementation accepts one continuous scalar result per independent phantom acquisition. Each observation retains:

- Opaque observation and session references.
- Acquisition timestamp with timezone.
- Metric value (one metric and one unit per study).
- Source QA measurement reference.
- Source image artifact reference and SHA-256.
- Environmental-condition record reference.

The study scope declares one fixed facility, scanner profile, operator, phantom, source protocol/version, metric, unit, measurement method, image-processing pipeline and acquisition-setup reference. These references are not independently checked against the referenced external records; the study owner must verify that the declarations are correct. Environment records are retained per observation because environmental variation may contribute to session-to-session dispersion.

Each session represents a short repeatability series. Its duration must not exceed the study-configured \`repeatability_window_hours\`. Session starts must be separated by at least the configured \`minimum_session_separation_hours\`. Both are explicit study-design inputs; the software does not prescribe universal time intervals.

A valid study requires at least two sessions, at least two acquisitions per session, and equal replicate counts in every session. Every observation must identify a distinct source measurement and a distinct image SHA-256. Re-analysis of the same image is not an independent acquisition and must not be entered as a replicate scan.

## Statistical method

For a balanced design, the module uses a one-way random-effects model:

\[
y_{ij} = \mu + s_i + e_{ij}
\]

where \(y_{ij}\) is observation \(j\) in session \(i\), \(\mu\) is the grand mean, \(s_i\) is the session effect and \(e_{ij}\) is within-session error.

The method-of-moments ANOVA components are:

\[
MS_{\mathrm{within}} =
\frac{SS_{\mathrm{within}}}{k(n-1)}
\]

\[
MS_{\mathrm{between}} =
\frac{n\,SS_{\mathrm{between}}}{k-1}
\]

\[
\hat{\sigma}_{r}^{2} = MS_{\mathrm{within}}
\]

\[
\hat{\sigma}_{s,\mathrm{raw}}^{2} =
\frac{MS_{\mathrm{between}}-MS_{\mathrm{within}}}{n}
\]

\[
\hat{\sigma}_{s}^{2} =
\max(0,\hat{\sigma}_{s,\mathrm{raw}}^{2})
\]

\[
s_{\mathrm{IP}} =
\sqrt{\hat{\sigma}_{r}^{2}+\hat{\sigma}_{s}^{2}}
\]

Here, \(k\) is the number of sessions and \(n\) is the equal number of replicates per session. \`repeatability_standard_deviation\` is \(\sqrt{\hat{\sigma}_{r}^{2}}\); \`between_session_standard_deviation\` is \(\sqrt{\hat{\sigma}_{s}^{2}}\); and \`intermediate_precision_standard_deviation\` is \(s_{\mathrm{IP}}\).

A negative raw session variance estimate is possible with finite samples. The engine constrains the reported variance component to zero but retains the raw estimate and an explicit review flag; it does not silently hide the result.

CV is optional descriptive output and is omitted when the grand mean is zero or numerically indistinguishable from zero. It should be interpreted cautiously; standard deviations are the primary dispersion outputs.

## Interpretation boundaries

- The within-session component estimates repeatability only for the declared short interval and fixed conditions.
- The between-session component captures temporal variation within the same facility, scanner profile and operator configuration. It can include time-dependent drift and environmental variation represented by the linked records.
- This is a restricted within-facility intermediate-precision design. It does **not** estimate inter-operator, inter-scanner, inter-facility or inter-laboratory reproducibility.
- The study configuration is an explicit declaration; the engine does not dereference external source records to verify the operator, scanner, phantom, environmental conditions or acquisition setup.
- The balanced one-way random-effects method assumes independent acquisitions, approximately normal within-session errors and comparable variance across sessions.
- No confidence interval, normality test, sample-size adequacy claim, universal tolerance, repeatability limit, baseline or automatic PASS/FAIL is generated.
- The estimates do not establish metrological traceability, dosimeter accuracy, agreement with a physicist's reference analysis or clinical validity.

The conceptual distinction between repeatability and reproducibility conditions follows ISO 5725-1:2023. This code is not claimed to be a complete implementation of ISO 5725-2 or a multi-laboratory reproducibility study.

## Equipment QA integration

A measured result can be converted to \`QAMeasurement\` records for repeatability SD, between-session SD and intermediate-precision SD (plus descriptive CV values when defined). The Equipment QA registry remains separate. It requires explicit, approved, equipment-scoped criteria and medical-physicist review before acceptance. This module creates no criteria and does not make that decision.

## Evidence and validation status

The unit tests use synthetic scalar data to verify the ANOVA arithmetic, design validation, abstention, provenance and serialization. They are software tests, not physical phantom validation.

A real validation study still requires:
1. Repeat acquisitions of the same phantom on the same system, with repeatability conditions documented.
2. Repeated sessions over the declared time interval, with environmental and acquisition conditions recorded.
3. Traceable measurements where required by the underlying phantom protocol.
4. Paired analysis by a qualified medical physicist and a comparison against the original source measurements.
5. A separate multi-operator / multi-system / multi-facility design before making reproducibility claims.

## References

- ISO 5725-1:2023, *Accuracy (trueness and precision) of measurement methods and results — Part 1: General principles and definitions*: https://www.iso.org/standard/69418.html
- IAEA mammography phantom analysis study describes repeated phantom acquisitions both without repositioning (inherent variation) and with small movement/rotation (positioning variation): https://pmc.ncbi.nlm.nih.gov/articles/PMC8598138/
- Tsapaki et al. (2026), IAEA multi-country mammography QC study; the authors report cross-facility comparison limitations from heterogeneous systems, protocols and phantom builds, supporting equipment-specific evaluation rather than universal image-quality reference levels: https://pubmed.ncbi.nlm.nih.gov/43097924/
