# IEC DQE five-block pilot capture package

**Implementation status:** research tooling complete  
**Kit version:** 1.0  
**Manifest compatibility:** IEC DQE repeat-study schema version 1  
**Purpose:** capture and preflight an exploratory, five-or-more-block feasibility pilot.

## 1. Scope and guardrails

The pilot kit is a data-capture and manifest-assembly layer over the existing empirical repeat-study contract. It does not define a second acquisition schema and does not replace the strict JSON manifest or empirical estimator.

The kit creates blank capture sheets, a reproducible acquisition-order schedule and an unassigned Type B source inventory. It does not fabricate any measured value, certificate, calibration result, distribution, uncertainty or sensitivity coefficient.

The five-block pilot is for feasibility, traceability, protocol execution and QC. It is not a confirmatory correlation study and does not establish adequate statistical precision. The existing Fisher-z prospective design remains the source for the later confirmatory block target.

## 2. CLI workflow

Create the kit:

~~~powershell
oncoprecision create-iec-dqe-pilot-kit --study-id "IEC-DQE-PILOT-01" --output-dir ".\iec-dqe-pilot-kit" --randomization-seed 20261212 --pilot-block-count 5
~~~

Complete the capture sheets, then assemble them into the strict manifest:

~~~powershell
oncoprecision assemble-iec-dqe-pilot-capture --kit-dir ".\iec-dqe-pilot-kit" --output-manifest ".\iec-dqe-repeat-study.json"
~~~

Run the block-level preflight:

~~~powershell
oncoprecision preflight-iec-dqe-pilot --manifest ".\iec-dqe-repeat-study.json" --kit-dir ".\iec-dqe-pilot-kit" --output-json ".\pilot-preflight.json"
~~~

Run the pilot-specific analysis command. It independently verifies the original capture-kit hashes and reruns the block preflight immediately before empirical estimation. A HOLD writes the preflight report and stops without emitting an empirical result:

~~~powershell
oncoprecision analyze-iec-dqe-pilot-repeat-study --manifest ".\\iec-dqe-repeat-study.json" --kit-dir ".\\iec-dqe-pilot-kit" --output-dir ".\\analysis-output"
~~~

The assembler writes the manifest only after completing all capture-sheet consistency checks and passing the existing strict JSON manifest loader. If assembly fails, it removes the incomplete output manifest. The assembler also writes a capture-provenance sidecar containing SHA-256 hashes for all original capture sheets and the approved randomization plan. Preflight requires the original kit directory and verifies the exact manifest bytes and every source-sheet hash; this is integrity checking, not a digital signature.

## 3. Capture-sheet responsibilities

| File | Unit of record | Minimum content |
|---|---|---|
| study_settings.json | Study | Study ID, prospective reference first HVL and tolerance, pilot settings |
| randomization_plan.json | Block | Seed and planned sequence of two MTF and seven NPS/K_AD acquisitions |
| block_register.csv | Block | Session, scanner, phantom, scope, first HVL, STP fit, SNR_in², calibration and processing references |
| stp_calibration_sources.csv | STP source | At least three distinct source artifact references and SHA-256 hashes per block |
| acquisition_log.csv | Acquisition | Planned and actual sequence/type/exposure, setting, timestamp, artifact group and deviation note |
| mtf_profiles.csv | MTF frequency point | Horizontal/vertical frequency and MTF values plus image hash and shared-state references |
| nps_levels.csv | Exposure level | Seven prescribed exposure levels, K_AD and matching exposure/acquisition references, NPS artifact references/hashes |
| nps_profiles.csv | NPS frequency point | Horizontal/vertical frequency and NPS values by block and exposure level |
| type_b_inventory.csv | Type B source family | Applicability, evidence, PDF, standard uncertainty, sensitivity coefficients, dependence and review status |
| block_decision_log.csv | Block decision | Preflight status, reviewer, decision, reason and corrective-action references |

The Type B inventory lists candidate source families only. All values and distributions are initially unassigned. Applicable sources need traceable evidence and an uncertainty evaluation. Non-applicable sources need a documented rationale. A source already represented by repeat-block variation must not be added again as an independent Type B contribution without a variance-component assessment.

## 4. Acquisition-order control

The randomization plan shuffles these nine tasks independently for each block:

- One horizontal MTF acquisition.
- One vertical MTF acquisition.
- Seven NPS/K_AD acquisitions at the required exposure multipliers.

The seed and planned schedule are retained. The operator records actual sequence index, acquisition type and exposure multiplier. A departure from the planned type, sequence or level requires a non-empty deviation note. The assembler rejects a deviation without that note.

The final schema requires the actual sequence indices to be unique and cover 1–9. The actual indices, not the planned indices, are passed into the empirical block model.

## 5. Preflight classification

The public preflight evaluator assesses every submitted block and retains the result for every block.

| Status | Meaning | Disposition |
|---|---|---|
| ACCEPT_FOR_PILOT | All block-level technical and traceability gates pass | Eligible for the pilot manifest |
| QUARANTINE | Missing or inconsistent documentation, provenance or scope | Hold for investigation; do not include silently |
| REJECT | A physical/measurement gate fails, including first-HVL tolerance or invalid measured values | Do not use; preserve evidence and reacquire/re-establish the block as required |

Study status is READY_FOR_PILOT_ANALYSIS only when every submitted block is accepted, no study-level scope/provenance blockers remain and at least five independent blocks are present. Any quarantine/rejection or scope blocker yields HOLD.

The preflight is not a metrologist's sign-off and does not verify the truth of certificates or external references. It is a deterministic software check of the declared evidence and measurements.

## 6. Block acceptance gates

A block must provide:

1. A unique independent session, acquisition timestamp, block reference, STP calibration reference and first-HVL measurement reference.
2. At least three distinct STP source artifacts, with unique SHA-256 hashes, and an STP fit R² of at least 0.99.
3. Two distinct orthogonal MTF acquisitions, both linked to the block's STP, detector calibration state, flat-field correction and image pipeline.
4. MTF values aligned to the measured frequency grid, beginning at zero spatial frequency with unity DC.
5. Each of the seven prescribed NPS exposure multipliers exactly once, with horizontal and vertical profiles on matching frequency grids and positive finite NPS values.
6. A positive K_AD for each NPS level, linked to the same exposure level and acquisition setting as its NPS.
7. Two MTF and seven NPS/K_AD sequence indices, unique and gap-free from 1 to 9.
8. First-HVL within the reference and relative tolerance frozen before the study.
9. Unique source-artifact references/hashes and a fixed pooled scope across facility, scanner, operator, phantom, protocol, setup, beam quality, spectrum, detector state, flat-field correction, processing pipeline, dosimeter and detector-plane correction.

Five blocks is a feasibility minimum for this pilot kit, not a universally adequate sample size. The empirical estimator and later Fisher-z design govern their own sample-size constraints.

## 7. Evidence retention and privacy

Retain the filled CSV sheets, approved randomization plan, strict JSON manifest, preflight result, empirical result and source artifacts as one controlled study package. Use pseudonymous references only. The manifest loader and kit do not inspect DICOM metadata or establish DICOM de-identification.

A quarantined or rejected block remains in the capture package and decision log. A corrected/reacquired block should receive a new traceable version/reference; do not overwrite source evidence or silently remove a failed observation after inspecting DQE values.

## 8. Scientific references

- JCGM, GUMsuite:2026, Guide to the expression of uncertainty in measurement — The suite (BIPM, 12 August 2026): https://www.bipm.org/documents/20126/2071204/GUMsuite_2026.pdf
- JCGM 100:2008, Evaluation of measurement data — Guide to the expression of uncertainty in measurement: https://doi.org/10.59161/JCGM100-2008E
- JCGM 100:2008/Amd.1:2026, Amendment 1: Nonlinearity in measurement models: https://doi.org/10.59161/PPDI3267
- JCGM 101:2008, Supplement 1 — Propagation of distributions using a Monte Carlo method: https://doi.org/10.59161/JCGM101-2008
- IAEA, Human Health Series No. 47, Handbook of Basic Quality Control Tests for Diagnostic Radiology (2021): https://www.iaea.org/publications/14756/handbook-of-basic-quality-control-tests-for-diagnostic-radiology

These references support the metrology and radiographic QC framework; they do not imply that this software package is an IEC conformity assessment or substitute for local authorized procedures and independent medical-physics review.
