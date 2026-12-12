# IEC mammography DQE repeat-study protocol

**Status:** executable research protocol, version 1.0  
**Scope:** within-facility, fixed-system Type A covariance and paired empirical nonlinear resampling  
**Use:** research only; not an equipment-acceptance, clinical or regulatory protocol.

## 1. Objective and experimental unit

Estimate repeat-block covariance among the four inputs to the IEC W_in/W_out DQE calculation:

\[
X=(MTF,\;SNR_{in}^{2},\;K_{AD},\;NPS_{out})
\]

and compare first-order propagation with direct evaluation of the nonlinear equation over a joint empirical distribution of complete repeat blocks.

One independent experimental block is one separately acquired session containing:
- One distinct STP calibration, with at least three distinct hashed calibration source acquisitions.
- One horizontal and one vertical presampling-MTF edge acquisition, both processed with that block's STP calibration.
- Seven NPS exposure levels at 1/8, 1/4, 1/2, 1, 2, 4 and 8 times the reference incident-air-kerma level.
- One detector-plane K_AD measurement linked to the exact NPS level and acquisition-setting reference at every level.
- At least two distinct hashed For Processing flat-field source images per NPS level. This is the software floor, not evidence that two images provide adequate NPS precision.
- A measured first-HVL value with a unique measurement reference.
- Dosimeter, geometry-correction, detector-plane position, flat-field correction, processing pipeline and environment provenance.

The session is the resampling unit. Repeated images in one session are not separate independent blocks.

## 2. Fixed scope

The current estimator is a fixed-scope, within-facility repeatability design. Keep these constant:
- Facility, scanner profile, operator, phantom, protocol/version and fixed mechanical setup.
- Beam-quality and spectrum references.
- Detector calibration-state reference, flat-field correction and image-processing/linearization pipeline.
- Dosimeter calibration certificate, detector-plane geometry correction and measurement position.

The software requires a study-declared reference first-HVL value and relative tolerance. A block outside that band must be investigated or assigned to another beam-quality stratum, not pooled.

A new scanner, operator, facility, detector calibration state, processing version or dosimeter calibration creates a different scope. Use a crossed or hierarchical design for reproducibility questions; do not pool these changes into this one-way repeat-block estimator.

## 3. Acquisition sequence within each block

### 3.1 Before imaging

1. Verify institutional authorization, phantom identity/integrity, scanner QA state, operating mode, beam-quality reference and dosimeter calibration status.
2. Record protocol version, scanner profile, operator pseudonym, fixed setup, spectrum reference and detector-plane measurement geometry.
3. Generate a unique block/session reference; synchronize acquisition timestamps and environment records.
4. Keep original DICOM/images and reports in controlled institutional storage. This manifest contains pseudonymous references and hashes only: no patient identifiers, original DICOM UIDs, accession numbers, names, direct file paths or raw image data.

### 3.2 STP calibration

1. Acquire a distinct detector signal-transfer calibration series for the session with at least three distinct detector-plane incident-air-kerma levels.
2. Preserve raw For Processing calibration artifacts and SHA-256 hashes, measured kerma values/source references, processing pipeline and fit residual evidence.
3. Apply the same calibrated inverse STP to the block's horizontal/vertical edge images and every NPS flat-field image.
4. Record slope, intercept, R², calibration method/version and unique STP calibration reference.
5. The current software gate requires R² ≥0.99 and at least three distinct STP source artifacts. This is an eligibility gate, not a substitute for reviewing residuals, linearity range, saturation or calibration adequacy.

### 3.3 Seven-level NPS and K_AD

1. Acquire the seven measured incident-air-kerma levels using the prescribed 1/8–8× reference design.
2. Generate a randomized or counterbalanced order across blocks before acquisition to reduce exposure-level/time drift confounding. Retain the actual acquisition order; do not assume multiplier order equals acquisition order.
3. Record one `acquisition_sequence_index` for each NPS/K_AD level. The two MTF edge images have their own indices. The engine requires unique, gap-free indices 1–9 across the nine MTF/NPS acquisitions.
4. Acquire the prespecified number of independent flat-field images at each level using fixed field, ROI and detector-processing configuration. Preserve each source hash and image-processing/linearization provenance.
5. Measure K_AD at the detector plane and bind it to the exact NPS exposure-level and acquisition-setting references. Retain dosimeter raw reading, calibration reference, geometry correction, position and uncertainty evidence in the controlled measurement record.
6. Use **measured mean incident air kerma**, not mAs alone, to characterize the realized exposure multiplier. Use a study-declared same-level kerma tolerance; do not infer dose ratios from nominal generator settings.
7. Keep all seven NPS outputs separate. Do not average across exposure levels or replace a failed level with an interpolated curve.

### 3.4 Orthogonal MTF

1. Acquire two distinct slanted-edge For Processing images at the declared 1× reference exposure setting, one for each detector direction.
2. Use the same STP calibration, flat-field correction and image pipeline as the NPS images in that block.
3. Retain raw source image reference, SHA-256, acquisition setting, direction, edge geometry/tool reference and measured MTF frequency/value arrays.
4. Do not extrapolate MTF beyond its measured frequency domain. The empirical engine interpolates MTF onto the NPS frequency grid only within the measured MTF domain.

### 3.5 End of block

Check the first-HVL result against the predeclared reference/tolerance, confirm all seven NPS/K_AD links, verify the nine sequence indices, check source hashes and ensure the session has a unique timestamp and STP calibration reference. Retain failed blocks and error evidence; do not silently repair or pool them.

## 4. Prospective sample-size planning

Five blocks is only the algebraic floor for a potentially full-rank covariance matrix of four inputs. It is **not** a scientifically adequate study size.

The `plan-iec-dqe-repeat-study` command uses a Fisher-z confidence-interval precision approximation. For target absolute Pearson-r CI half-width δ, confidence level 1−α and m declared comparisons:

\[
z_{\mathrm{crit}}=\Phi^{-1}\left(1-\frac{\alpha^\*}{2}\right),\qquad
n\geq 3+\left[\frac{z_{\mathrm{crit}}}{\operatorname{atanh}(\delta)}\right]^2
\]

where α*=α/m when Bonferroni family-wise error control is enabled, or α*=α for individual intervals. The achieved worst-case absolute half-width is reported as tanh(zcrit/√(n−3)).

This approximation assumes independent blocks and approximately bivariate-normal component pairs. It is a **precision-based CI design**, not a power calculation for detecting a particular non-zero correlation.

### Example A — predeclared primary condition

Six pairwise correlations among four components at one predeclared exposure/direction/frequency condition, 95% family-wise confidence and target half-width ±0.20:

\[
m=6,\quad n=173
\]

This is a worked design example, not an instrument-independent recommendation. The study owner must justify the frequency/level/direction selected as primary.

### Example B — exploratory full curve/frequency family

Fourteen axial curves, 128 frequency bins per curve and six component-pair correlations at each bin:

\[
m=14\times128\times6=10{,}752,\quad n=514
\]

This illustrates the cost of simultaneous precision across the full family. Frequency bins are dependent; Bonferroni remains conservative without assuming their independence.

Example command for a predeclared primary condition:

~~~powershell
oncoprecision plan-iec-dqe-repeat-study --study-id "IEC-DQE-PRIMARY-01" --target-correlation-half-width 0.20 --confidence-level 0.95 --curve-count 1 --frequency-bins-per-curve 1 --familywise-error-control --output-json "study-design.json"
~~~

For the full 14 × 128 family, set `--curve-count 14 --frequency-bins-per-curve 128`. Record the resulting JSON in the controlled study record before collecting confirmatory blocks.

A five-block feasibility pilot can establish that the data pipeline works and reveal gross issues, but must not be presented as a precise correlation study. If protocol changes follow the pilot, retain it as exploratory; include pilot blocks in confirmatory analysis only when protocol, scope, endpoints and inclusion rules were prespecified and remained unchanged.

## 5. Pilot capture package and preflight

The repository provides a schema-aligned capture kit and assembly/preflight workflow. See `docs/qa/IEC_DQE_PILOT_CAPTURE_KIT.md` for field definitions and operating criteria.

~~~powershell
oncoprecision create-iec-dqe-pilot-kit --study-id "IEC-DQE-PILOT-01" --output-dir ".\\iec-dqe-pilot-kit" --randomization-seed 20261212 --pilot-block-count 5
oncoprecision assemble-iec-dqe-pilot-capture --kit-dir ".\\iec-dqe-pilot-kit" --output-manifest ".\\iec-dqe-repeat-study.json"
oncoprecision preflight-iec-dqe-pilot --manifest ".\\iec-dqe-repeat-study.json" --kit-dir ".\\iec-dqe-pilot-kit" --output-json ".\\pilot-preflight.json"
~~~

Preflight is per-block and does not calculate DQE. It retains accept/quarantine/reject decisions and places the entire study on HOLD when any submitted block fails, the scope is mixed, provenance is duplicated or fewer than five independent blocks are available. It also verifies the capture-provenance sidecar against the original kit files and the exact assembled manifest bytes. The pilot-specific analysis CLI repeats these checks itself and refuses to run the empirical estimator unless the study is READY_FOR_PILOT_ANALYSIS.

## 6. Manifest and analysis

Use the strict JSON schema `schemas/iec-dqe-repeat-study.schema.json`. It records:
- `schema_version = 1`.
- `config`: study ID, minimum block count, Monte Carlo draws/seed, zero-variance tolerance, optional declared first-order comparison tolerance, reference first HVL and relative tolerance.
- `blocks`: complete independent block records with STP calibration hashes, MTF inputs, seven NPS/K_AD levels, sequence indices and pseudonymous provenance references.

For the five-block pilot capture package, run the gated pilot analysis command. It re-verifies the capture sidecar and reruns preflight before empirical estimation:

~~~powershell
oncoprecision analyze-iec-dqe-pilot-repeat-study --manifest "iec-dqe-repeat-study.json" --kit-dir "iec-dqe-pilot-kit" --output-dir "analysis-output"
~~~

The general `analyze-iec-dqe-repeat-study` command remains available for other already-controlled repeat-study manifests; it does not replace the pilot capture-provenance workflow.

The command writes `iec_dqe_empirical_uncertainty.json`, records the SHA-256 of the input manifest and prints a path-free summary. Exit code 0 means the software could estimate the requested empirical quantities; exit code 2 means the study design or block evidence caused abstention. A successful analysis still has review-required limitations and is not an equipment-acceptance decision.

## 7. Interpretation

- Covariance is estimated from paired block measurements at each frequency.
- Each empirical bin exports the four component means (MTF, SNR_in², K_AD and NPS_out) in the same declared component order as covariance; downstream uncertainty budgets must bind both from the same hash-identified result/bin.
- Pearson correlation is omitted when a component has zero variance; its covariance matrix remains available. This is expected at DC for normalized MTF.
- STP slope/intercept correlations with MTF, SNR_in², K_AD and NPS_out are diagnostics only, not extra DQE sensitivity terms.
- One complete block index is reused across all curves/frequencies per Monte Carlo draw, preserving observed dependencies.
- Nonlinear empirical quantiles are descriptive repeat-block quantiles, not GUM coverage intervals.
- First-order-versus-Monte-Carlo difference is not classified unless a comparison tolerance is declared.
- Fixed common Type B sources (dosimeter certificate, detector calibration, spectrum and shared processing calibration) are not estimated by repeat-block variation. Quantify them separately and define their probability distributions before claiming a complete JCGM 101/GUM evaluation.

## 8. Stop/abstention conditions

Do not issue a pooled empirical result when any of the following occurs:
- Fewer than the declared independent sessions or reused session/STP calibration references.
- Incomplete STP source series/hashes, unacceptable fit gate or source-artifact duplication.
- MTF/NPS data not linked to the same block STP calibration and processing references.
- Missing/duplicated NPS level, missing K_AD link or repeated acquisition setting.
- First-HVL outside the study-declared beam-quality tolerance.
- Duplicate/missing acquisition sequence indices.
- Inconsistent frequency grids, non-positive NPS_out or MTF extrapolation would be required.
- Mixed scanner, operator, facility, phantom, beam quality, calibration state, pipeline or dosimeter scope.

Retain a failed block and its error evidence, investigate the cause, and create a new versioned study/stratum when scope changes. Never silently omit failed observations after inspecting DQE values.

## 9. What this protocol does not establish

No physical acquisition is performed by this repository. The software is ready to ingest a manifest created from actual authorized, traceable measurements. No empirical correlation values, detector DQE accuracy, complete GUM/JCGM 101 coverage, full IEC 62220-1-2 conformity, clinical validity or equipment acceptance is claimed until real blocks are analyzed and independently reviewed by a qualified medical physicist.
