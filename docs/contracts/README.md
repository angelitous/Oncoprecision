# OncoPrecision — Canonical Interoperability Contracts

**Contract family:** Foundation v1.0.0 · **Status:** reference specification  
**Use:** retrospective computational research only. **Not a medical device; not for clinical use.**

## Purpose

These contracts define the stable handoffs between the five development blocks:

1. Data Intelligence & Dataset Foundation.
2. Image Intelligence & Validation.
3. Detection Intelligence.
4. Tissue & Quantitative Characterization.
5. Experiment Intelligence & Platform Integration.

They define what each subsystem consumes, preserves and emits. Their presence does not mean a runtime validator, adapter, model, dataset admission or scientific validation is already implemented.

| Contract | Specification | Owner |
|---|---|---|
| Dataset | DATASET_CONTRACT.md | Block 01 |
| Image | IMAGE_CONTRACT.md | Block 02 |
| Task | TASK_CONTRACT.md | Blocks 03–04; governed by 05 |
| Experiment | EXPERIMENT_CONTRACT.md | Block 05 |
| Result | RESULT_CONTRACT.md | Blocks 02–05 |

Machine-readable schemas are in `schemas/contracts/v1/`.

## Hierarchy and existing authority

This common layer does not replace detailed controls already in the repository:

- Rights, intake and admission: existing dataset governance/intake contracts.
- Exact task–dataset eligibility: `docs/research/registry/task_dataset_compatibility.json` and its fail-closed evaluator.
- Spatial annotations and patient-level splits: existing spatial manifest/split contracts and ADRs.
- Experiment admission, verified execution and artifact registration: `docs/research/EXPERIMENT_BUNDLE_CONTRACT.md`, `docs/research/EXPERIMENT_EXECUTION_CONTRACT.md`, and `docs/research/PATHWAY_EXECUTION_ADAPTER_CONTRACT.md`.
- Task methods and reference standards: frozen pathway protocols, ADRs and master validation matrix.
- Platform architecture: `docs/architecture/MASTER_PIPELINE_AND_PHASES.md` and `docs/product/MVP_0_1_BUILD_SPEC.md`.

The stricter applicable source/task protocol, rights/ethics/DUA and detailed security/execution contract always take precedence. This layer cannot weaken them.

## Lifecycle and connections

```text
Dataset + admitted source manifest
             ↓
Image + source/derived representation lineage
             ↓
Task + dataset/reference-standard compatibility
             ↓
Experiment + frozen protocol/split/code/runtime
             ↓
Result + typed outputs/metrics/limitations/artifact hashes
             ↓
Research dossier / viewer / benchmark registry
```

This is not a single mandatory linear processing path. Full-field detection and anatomy/composition are parallel after image intake. A task consumes only the image/QC/ROI inputs required by its frozen protocol. Phantom/equipment QA remains distinct from patient-image inference and connects through scanner/acquisition/QA references.

## Cross-cutting invariants

1. **Fail closed:** missing or unverified evidence becomes unknown, blocked, review-required or abstained; never permission, negative label or valid measurement by default.
2. **No semantic substitution:** BI-RADS density is not a pixel tissue mask; lesion boxes are not whole-breast masks; reader annotations are not histopathology; phantom measurements are not patient performance.
3. **Patient isolation:** patient-cohort splits use verified patient grouping before crops, tiles, patches or augmentation. If longitudinal patient identity is not verifiable, patient-independent evaluation is blocked.
4. **Source lineage:** derived images, annotations, outputs and metrics point to source assets/manifests by stable IDs and hashes.
5. **Coordinate integrity:** spatial outputs identify exact representation/frame. Coordinate-changing transforms must be explicit and invertible for source-frame evaluation.
6. **Unknown is not negative:** absent annotation is UNKNOWN unless the source protocol explicitly defines a reviewed negative.
7. **Uncertainty semantics:** raw scores, calibrated probabilities, fuzzy memberships, statistical intervals and metrological uncertainty are different quantities.
8. **Privacy:** portable contracts contain no direct patient identifiers, identity secrets, access tokens, private keys, local absolute paths or identifying DICOM tags.
9. **Reproducibility:** experiment binds dataset, annotation, split, protocol, code, config, environment and seeds; result binds run and artifacts by SHA-256.
10. **Research boundary:** outputs are not diagnosis, screening advice, treatment recommendations or guarantees that cancer is absent.

## Shared conventions

- `schema_version` is initially `1.0`; `contract_type` is a fixed discriminator.
- IDs are stable opaque values and must not encode patient identity or secrets.
- SHA-256 is lowercase 64-character hex over exact bytes or an explicitly named canonical serialization.
- Timestamps are RFC 3339 / ISO 8601 with timezone; UTC is preferred.
- Evidence references identify an evidence object and hash; they do not prove its validity or grant access.
- Portable references use opaque IDs/hashes, not machine-specific filesystem paths.
- Unknown values are explicit; do not invent defaults.

## Common status meanings

| Status | Meaning |
|---|---|
| `NOT_ASSESSED` | No documented assessment. |
| `REQUIRES_REVIEW` | Qualified human or institutional review is pending. |
| `BLOCKED` | A mandatory prerequisite is absent or failed. |
| `ELIGIBLE` | Exact task/data gates passed; not universal authorization or scientific validity. |
| `PRODUCED` | Computational output emitted; may be exploratory or unvalidated. |
| `ABSTAINED` | No estimate because a defined limit/gate was reached. |
| `NOT_AVAILABLE` | Capability/reference unavailable for this binding. |
| `FAILED` | Execution attempted and failed; retain sanitized reason code. |

## Ownership

| Block | Publishes | Consumes |
|---|---|---|
| 01 Dataset | Dataset contract, manifest, admission evidence, identity/grouping and annotation references | Source material and governance rules |
| 02 Image | Image representation, decode facts, QC and coordinate lineage | Admitted dataset/image assets |
| 03 Detection | Detection task contracts, spatial annotations, detections | Compatible data and image representations |
| 04 Characterization | Tissue tasks, masks, features and measurements | Compatible data and image/QC/ROI outputs |
| 05 Integration | Frozen experiments, run receipts, results, artifacts and dossier links | Contracts and outputs from all blocks |

An immutable source record is never edited in place. Corrections create a superseding version with provenance.

## Versioning and implementation

- Patch: editorial/non-semantic clarification.
- Minor: additive optional fields/new values with backward-compatible handling.
- Major: breaking field, ontology, coordinate or semantic change.
- Consumers reject unsupported major versions. A newer minor version is accepted only under an explicit compatibility policy.
- Migration creates a new record and preserves the original hash.

The schemas are a target for code validators. Until runtime validation and CI are wired, this release is **SPECIFIED**, not IMPLEMENTED or TESTED. Schema conformance alone does not establish rights, consent, ethics, identity correctness, leakage absence, annotation quality, DICOM accuracy, metrology, model performance, calibration, external generalization or clinical utility.

Every implementation must add valid/invalid fixtures, fail-closed tests, serialization/round-trip tests, compatibility tests against existing registries and producer–consumer integration tests.
