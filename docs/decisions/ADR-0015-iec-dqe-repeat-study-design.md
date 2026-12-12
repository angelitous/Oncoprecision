# ADR-0015 — IEC DQE repeat-study design, acquisition provenance and empirical uncertainty workflow

- **Status:** Accepted for initial research implementation
- **Date:** 2026-12-12
- **Scope:** Phase 3 — Phantom QA / IEC DQE shared uncertainty
- **Related:** ADR-0011 mammography NPS, ADR-0012 seven-level NPS, ADR-0014 IEC W_in/W_out DQE

## Context

The empirical IEC DQE estimator can characterize complete repeated measurement blocks, but a laboratory needs more than an analysis function:
- A prospective basis for the number of independent sessions.
- A versioned, strict and reproducible input manifest.
- Traceability for the STP calibration source measurements and beam quality.
- A record of the randomized/counterbalanced acquisition order to reduce exposure-level/time confounding.
- An operator-facing command to plan and execute the analysis.

The complete repeat block is the statistical experimental unit. Repeated flat-field images or repeated ROIs within a single session are not independent STP calibration blocks.

## Decisions

### 1. Complete independent block

1. One block represents one separately acquired session and is the single resampling unit.
2. Each block owns a unique STP calibration reference and at least three distinct source calibration acquisitions, each with SHA-256; the same STP calibration is shared by both orthogonal MTF acquisitions and all seven NPS levels within that block.
3. Both MTF acquisitions must be distinct and tied to the same reference exposure setting and the same block calibration.
4. All seven NPS levels must have distinct acquisition-setting references and K_AD readings linked to the exact NPS exposure/acquisition references.
5. A block requires a measured first-HVL value, a unique measurement reference and a study-declared reference HVL plus relative tolerance. The software abstains when a measured block HVL is outside that predeclared band.
6. The two MTF and seven NPS acquisitions receive explicit sequence indices 1–9. Indices must be unique and gap-free within a block. The multiplier order is not assumed to equal acquisition time; a study may randomize or counterbalance exposure order and preserve the actual sequence.
7. At least five blocks are the algebraic floor for a potentially full-rank sample covariance of four DQE components. This is not an adequate target sample size by itself.
8. Fixed experimental scope remains facility, scanner, operator, phantom, protocol, beam quality/spectrum, detector calibration state, flat-field correction, processing pipeline, dosimeter calibration certificate, detector-plane correction and measurement position. Mixed scopes are rejected or must be studied separately with a hierarchical/crossed design.

### 2. Prospective correlation-precision planner

Add \`plan_iec_dqe_repeat_study\` with a Fisher-z confidence-interval precision approximation for Pearson correlation. The planner:
- Accepts target absolute correlation CI half-width, confidence level, number of prespecified curves, frequency bins per curve, component pairs and optional Bonferroni family-wise error control.
- Reports the required number of independent blocks and achieved worst-case absolute half-width.
- Treats five only as a full-rank floor and abstains if the calculated block count exceeds the configured feasibility maximum.
- Explicitly identifies itself as a precision-based confidence-interval design, not a power calculation for a non-zero correlation.
- Discloses assumptions of independent complete blocks and approximate bivariate-normal component pairs.

Examples for 95% family-wise confidence and target absolute half-width 0.20:
- One primary condition × six component pairs: **173 independent blocks**.
- Fourteen axial curves × 128 frequency bins × six component pairs: **514 independent blocks**.

These are Fisher-z/Bonferroni design examples, not universal instrument-independent sample-size recommendations. A study owner must prespecify the primary frequencies/levels/directions and justify the inferential family.

### 3. Strict manifest and CLI

1. Add schema version 1 at \`schemas/iec-dqe-repeat-study.schema.json\`.
2. Add a strict loader that rejects unknown fields, duplicate JSON object keys, non-standard numeric constants and unknown schema versions; computes SHA-256 of the exact input manifest bytes; converts nested input objects to typed contracts.
3. Add \`oncoprecision plan-iec-dqe-repeat-study\` for prospective block planning.
4. Add \`oncoprecision analyze-iec-dqe-repeat-study\` for loading a pseudonymized manifest and executing the empirical Type A covariance / joint empirical Monte Carlo analysis.
5. Persist \`iec_dqe_empirical_uncertainty.json\` with the manifest SHA-256 and analysis payload; CLI summaries expose artifact names and non-sensitive status only, not direct filesystem paths or manifest values.
6. Analysis exit code 0 indicates that the software emitted empirical estimates. Exit code 2 indicates an explicit design/provenance abstention; neither code is an equipment acceptance result.

### 4. Statistical interpretation

- Covariance of \((MTF,SNR_{in}^2,K_{AD},NPS_{out})\) is estimated from paired complete blocks at each frequency.
- Pearson correlations remain undefined for zero-variance inputs (notably normalized MTF at DC); covariance is retained, but no coefficient is fabricated.
- STP slope/intercept Pearson correlations against DQE inputs are diagnostic only, not additional DQE sensitivity terms.
- Monte Carlo resampling draws one complete block index per realization and reuses it across all frequencies, directions and seven exposure levels.
- First-order versus Monte Carlo comparison is classified only when the study predeclares a relative-difference tolerance.
- Empirical quantiles are repeat-block quantiles, not GUM coverage intervals.

### 5. Scope and limitations

- Implemented: typed repeat blocks; STP source artifact/hash requirements; first-HVL scope/tolerance; randomized acquisition-order traceability; prospective Fisher-z sample-size planner; strict manifest schema/loader; CLI planning and analysis commands; output manifest hash; synthetic tests and protocol documentation.
- Not yet established: actual empirical correlation values from a mammography detector; statistical adequacy of a physical study; common Type B source uncertainty/PDFs; effective degrees of freedom/coverage; complete GUM/JCGM 101 evaluation; inter-operator, inter-scanner or inter-site reproducibility; physical DQE accuracy or full IEC conformity.
- The empirical engine still operates on fourteen axial 1D curves. It does not construct a full DQE(u,v) surface.
- Do not commit original DICOM files, patient identifiers, original UIDs, accession numbers, direct file paths, identity keys or raw image data in the repeat-study manifest.

## Revisit triggers

Revisit after a qualified mammography physicist supplies authorized, traceable independent repeat blocks. Review the pilot distribution, drift, outliers, block independence, HVL scope, STP fit residuals, acquisition-order balance and correlation precision. Then define Type B input PDFs and effective coverage, assess whether JCGM 101 Monte Carlo requires additional shared calibration variables, and compare with an independent physical DQE reference.
