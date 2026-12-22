# Replication Analysis Contract (E0.19)

## Purpose and boundary

E0.19 adds a fail-closed analysis layer over E0.18 replication campaigns. It distinguishes (1) operational execution repeatability from (2) scientific inference across independent replication units. A completed, cryptographically verified campaign is necessary but not sufficient for an inferential result.

The current E0.18 pathway remains restricted to the deterministic synthetic dataset-intake/governance runner. It declares `randomness_used=false` and fixes the seed map to the immutable manifest. E0.19 therefore returns `DESCRIPTIVE_ONLY` for that scope and reports endpoint-value consistency across runs. It does not calculate a mean, SD, confidence interval, p-value or population estimate from those software repetitions.

## Preregistered plan

For scientific scopes, the analysis-plan JSON is the exact statistical analysis plan file whose raw-byte SHA-256 is frozen in `ExperimentManifest.statistical_analysis_plan_sha256` and verified as part of the E0.18 bundle. The plan schema is version 1.0 and contains exactly:

- `schema_version`, `analysis_id`, `experiment_id`, `data_scope`;
- `replication_unit_type`, `replication_unit_definition`;
- `target_replicates`, `minimum_replicates`, `stopping_rule`, `missingness_policy`;
- `primary_endpoint_id`, `endpoint_unit`, `estimand`, `confidence_level`, `interval_method`;
- `replicate_units`, an ordered map of each `replicate-001` … `replicate-NNN` to a SHA-256 digest of its unit identity.

Supported scientific unit mappings are:

| Manifest scope | Required replication unit |
| --- | --- |
| `RESEARCH_COHORT` | `INDEPENDENT_PATIENT_COHORT` |
| `PHANTOM_MEASUREMENTS` | `INDEPENDENT_ACQUISITION_BLOCK` |

Unit identifiers must be opaque SHA-256 digests, unique across all planned slots, and assigned before execution. Compute the digest from a high-entropy, study-scoped random opaque token—not directly from a patient identifier, medical-record number, accession number, DICOM UID or other low-entropy identifier that could be guessed offline. Keep any crosswalk in a separately controlled environment outside the repository, manifest, run root and result artifacts. Raw patient IDs, DICOM UIDs, source paths, or identifying values must not be placed in the plan or assignment artifact. The definition must explain why the units are independent under the scientific design; distinct hashes alone do not prove independence.

Schema 1.0 deliberately implements one confirmatory endpoint only: `UNWEIGHTED_MEAN_OF_REPLICATE_ESTIMATES` for a numeric continuous endpoint, two-sided `STUDENT_T` confidence interval, `FIXED_N` stopping, and `FAIL_CLOSED` missingness. Target N is 3–100 and must equal the campaign's frozen replicate count; the minimum is at least 3. Interim stopping, available-case analysis, pooled-observation weighting, multiple-endpoint inference and alternative interval methods are rejected rather than silently approximated.

## Per-run unit assignment and evidence

Each scientific run report must include exactly one artifact record with:

- `artifact_id=replication-unit-assignment`;
- `role=replication-unit-assignment`;
- `media_type=application/json`.

The artifact JSON has this exact field inventory:

```json
{
  "schema_version": "1.0",
  "experiment_id": "study-id",
  "manifest_sha256": "<64 lowercase hex>",
  "run_id": "unique-run-id",
  "replicate_id": "replicate-001",
  "replication_unit_type": "INDEPENDENT_PATIENT_COHORT",
  "unit_id_sha256": "<predeclared 64 lowercase hex>",
  "unit_evidence_artifact_ids": ["replicate-input-evidence"],
  "assignment_basis": "Protocol-level explanation of the assignment"
}
```

Every listed unit-evidence artifact must be present in the same result report. The assignment and those evidence artifacts are covered by the E0.17 signed result/artifact set. E0.19 verifies the report, artifact hashes, assignment-to-plan linkage, unique unit digest, run/replicate identity, endpoint ID, endpoint unit, and common endpoint method before estimation.

This is an auditable, signed declaration that a run was assigned a particular unit and that unit-specific evidence was included. It is not an independent scientific adjudication that the evidence really represents an independent patient cohort or acquisition block. That remains a protocol/reviewer obligation.

## Estimator and missingness

For the N completed, preregistered replicate-level estimates (x_1,ldots,x_N), E0.19 calculates:

[
ar{x} = rac{1}{N}sum_{i=1}^{N}x_i,qquad
s = sqrt{rac{sum_{i=1}^{N}(x_i-ar{x})^2}{N-1}}
]

[
CI_{1-alpha} =
ar{x} pm t_{1-alpha/2,,N-1}rac{s}{sqrt{N}}
]

The degrees of freedom are (N-1); the critical value is evaluated with SciPy's Student-t distribution. The independent sample size is the number of completed logical replicate slots—not the report's within-run `sample_size`, image count, lesion count, pixel count, ROI count, or retry count. E0.19 does not weight run-level estimates by within-run sample size. A different estimand (for example a pooled patient-level metric) must be specified and implemented separately.

The `FAIL_CLOSED` rule prohibits inferential analysis if any planned replicate is absent, failed, not evaluable, lacks its assignment/evidence receipt, or has a mismatched unit/method. A retry does not create another independent observation; a successful logical slot contributes exactly once. All attempts and failure evidence remain in the E0.18 ledger. The current implementation does not impute missing outcomes or perform sensitivity analyses.

A zero between-replicate SD is reported with `ZERO_BETWEEN_REPLICATE_VARIANCE_CI_DEGENERATE`; the resulting degenerate interval must not be interpreted as proof of zero population uncertainty.

## Command

For a synthetic E0.18 campaign:

```text
oncoprecision experiment analyze-replication-campaign \
  --campaign-dir runs/replication-campaign \
  --manifest experiments/study.manifest.json \
  --trust-store security/current-trust-store.json \
  --output-json runs/replication-analysis.json
```

For a scientific campaign, also pass `--analysis-plan` pointing to the exact frozen plan file. A current administrator trust store is always required. The command first requires campaign status `PASS` after current signature, result-report and artifact reverification.

## Interpretation and limitations

A `DESCRIPTIVE_ONLY` result is an execution-consistency report, not a scientific estimate. `INFERENTIAL_ESTIMATE_READY` means the preregistered calculation was completed from verified reports and signed unit-assignment/evidence artifacts; it does not itself certify that independence, representativeness, normality, measurement validity, model calibration, external validity or clinical utility are scientifically satisfied.

The Student-t interval assumes independent replicate-level estimates and an approximately normal sampling distribution. Small N gives a wide and potentially unstable interval. The implementation does not calculate power/sample size, treatment contrasts, bootstrap intervals, hierarchical/mixed models, repeated-measures models, categorical/binary endpoints, FROC metrics, calibration curves, multiplicity adjustment or pooled patient-level estimates. It provides no clinical-device validation.

## Scientific basis

- NIST/SEMATECH e-Handbook, *Confidence Limits for the Mean*: defines the t-based interval using sample SD and (N-1) degrees of freedom, and explains the repeated-sampling interpretation of confidence level: https://www.itl.nist.gov/div898/handbook/eda/section3/eda352.htm
- NIST, *Section 8: Statistical Techniques*, §8.6.2: uses the Student-t value when the population SD is estimated from observations: https://www.nist.gov/system/files/documents/2019/05/13/section-8-statistics-techniques-20190506.pdf
- Hurlbert SH. *Pseudoreplication and the Design of Ecological Field Experiments*. Ecological Monographs. 1984;54(2):187–211. doi:10.2307/1942661. Defines pseudoreplication around non-independent replicates and explains why the true experimental unit must drive inference: https://doi.org/10.2307/1942661
