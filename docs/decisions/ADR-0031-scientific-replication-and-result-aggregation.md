# ADR-0031 — Preregistered scientific replication and result aggregation

- **Status:** Proposed for E0.19 implementation; pending PR review.
- **Date:** 2026-12-13.
- **Decision owners:** OncoPrecision research-platform maintainers.

## Context

E0.18 introduced bounded replication campaigns whose logical slots may have multiple isolated execution attempts. This creates a crucial distinction: one logical replicate can be retried, but a retry is not a new independent scientific observation. The current executable adapter is deterministic synthetic governance software, declares `randomness_used=false`, and uses the fixed seed map in the immutable manifest. Its repeated runs establish software-contract repeatability only.

Without an explicit analysis contract, it would be easy to calculate a confidence interval across repeated executions of the same deterministic program, count retries as extra observations, or treat images/lesions/pixels inside one run as independent replicates. Those would be invalid inferences.

## Decision

Add a separate E0.19 analysis module over verified E0.18 campaigns. Preserve the E0.17 single-run registry and E0.18 campaign ledger; do not change their event schemas. The analysis command must first reverify each completed run's result report, artifact bytes, Ed25519 execution attestation and current executor trust/revocation state using the current administrator trust store.

### Two distinct output classes

1. **Operational synthetic summary.** For the currently enabled synthetic pathway, return endpoint inventory/value consistency and completed/required/attempt counts as `DESCRIPTIVE_ONLY`. Never report a mean, variance, standard error, confidence interval, p-value or inferential sample size for deterministic software-contract repetitions.
2. **Scientific primary-endpoint estimate.** A non-synthetic campaign can enter inferential aggregation only when a strict analysis plan's raw-byte SHA-256 equals the manifest's frozen `statistical_analysis_plan_sha256`, the target N equals the immutable campaign replicate count, every logical replicate slot is complete, and signed run artifacts establish unit assignment plus unit-specific evidence.

### Preregistered scope

Schema 1.0 supports:
- `RESEARCH_COHORT` with unique `INDEPENDENT_PATIENT_COHORT` units;
- `PHANTOM_MEASUREMENTS` with unique `INDEPENDENT_ACQUISITION_BLOCK` units.

Each unit identity is represented by a preassigned opaque SHA-256 digest generated from a high-entropy, study-scoped random token—not by directly hashing a guessable patient ID, accession number or DICOM UID. Any crosswalk remains in a separately access-controlled environment outside Git and the run root. The plan must state how the units are independent. A signed assignment artifact binds the unit digest, experiment manifest, run ID, logical replicate slot, assignment rationale and IDs of unit-specific evidence artifacts. All are included in the E0.17 signed result-artifact set.

A distinct hash and signature prove which declaration and bytes were recorded, not that patient cohorts are scientifically non-overlapping, physical blocks are independent, reference labels are valid, or the design is unbiased. Protocol review and evidence adjudication remain necessary.

### Estimator and policy

The first supported estimand is the unweighted mean of replicate-level numeric continuous primary-endpoint estimates. The confidence interval is a two-sided Student-t interval using the sample standard deviation between replicate estimates and (N-1) degrees of freedom. The inferential N is the number of predeclared, independent logical replicate slots. It is not endpoint `sample_size`, image count, lesion count, ROI count, pixel count, or the number of retry attempts. No weighting by within-run `sample_size` is applied.

Schema 1.0 freezes:
- fixed-N stopping (3–100 logical replicate slots);
- at least three completed independent slots;
- fail-closed missingness (no available-case analysis, imputation or silent denominator reduction);
- one confirmatory primary endpoint;
- one common endpoint unit and method;
- one two-sided Student-t confidence interval.

Retries remain attempts belonging to their original logical replicate slot. Only the final verified completed result from that slot can contribute, exactly once. A retry is never a new replicate. Heterogeneous endpoint methods, inconsistent units, duplicate unit identities, missing slots, non-evaluable primary endpoints or missing unit evidence block aggregation.

## Consequences

**Positive:** inferential calculations are traceable to a frozen statistical plan, distinct predeclared unit digests, exact per-run reports, current signatures and the campaign event head. Synthetic execution summaries cannot be mistaken for scientific estimates. The first calculation is intentionally small and auditable.

**Costs and constraints:** no power/sample-size calculation, hierarchical/mixed models, bootstrap, pooled patient-level estimands, repeated-measures model, binary/categorical endpoints, FROC, calibration, subgroup analysis, treatment contrasts or multiplicity control is introduced. Each requires a separately specified and tested estimand/analysis extension. The Student-t interval assumes independent replicate estimates and an approximately normal sampling distribution; it can be unstable for small N.

## Validation and exit criteria

- Synthetic E0.18 campaigns return descriptive-only operational summaries and never inferential statistics.
- A preregistered analysis plan rejects unsupported scope/unit mappings, duplicate unit IDs, invalid N, unsupported stopping/missingness/estimand/interval policies and mismatched hashes.
- Estimation rejects duplicate logical slots, retries counted as new observations, missing slots, unit digest mismatch, invalid/non-finite values, unit/method heterogeneity and invalid report digests.
- Student-t limits and degrees of freedom are checked against SciPy reference calculations; zero between-replicate variance is explicitly flagged.
- Scientific admission re-verifies current signed E0.17 evidence and matches the raw analysis-plan digest to the frozen manifest; each slot requires exactly one signed unit-assignment artifact and at least one listed unit-evidence artifact.
- CI must pass static/security analysis, full test suite, package build/clean-install, dependency audit and PR traceability contract.

## References

- NIST/SEMATECH e-Handbook of Statistical Methods, *Confidence Limits for the Mean*. https://www.itl.nist.gov/div898/handbook/eda/section3/eda352.htm
- NIST, *Section 8: Statistical Techniques*, §8.6.2. https://www.nist.gov/system/files/documents/2019/05/13/section-8-statistics-techniques-20190506.pdf
- Hurlbert SH. Pseudoreplication and the Design of Ecological Field Experiments. *Ecological Monographs*. 1984;54(2):187–211. doi:10.2307/1942661. https://doi.org/10.2307/1942661
