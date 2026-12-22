# OncoPrecision Lab → Canonical Runtime Reconciliation Matrix

**Status:** Phase 0 — remote, read-only field-level audit; local inventory and regression execution still pending.  
**Audit date:** 2026-12-22  
**Repository:** `angelitous/Oncoprecision`  
**Audit branch:** `audit/lab-canonical-reconciliation-20261222`  
**Base:** `main` at `2022c035b865a4294c91faf1c0652dca20abf57f`  
**Lab source:** `integration/lab-archive-20261222`, staged under `research/lab-integration-staging/oncoprecision-lab/`  
**Streaming reconciliation:** PR #43 / ADR-0042; remote Mammo-MX ZIP-member streaming remains unimplemented.

---

## 1. Executive decision

The Lab package must be integrated as a **federated dataset-contract and task-compatibility layer** behind the canonical OncoPrecision owners. It must not be installed as a second platform or become a second source of truth.

The current `main` branch already owns the primary runtime responsibilities:

- Dataset rights, ethics, privacy and admission: `src/oncoprecision/governance/contracts.py`, `governance/registry.py`.
- DICOM decoding and non-identifying acquisition metadata: `src/oncoprecision/dicom/reader.py`, `src/oncoprecision/contracts.py`.
- AIME intake, pseudonymous hierarchy and manifests: `src/oncoprecision/intake/engine.py`.
- Source catalog and task eligibility: `src/oncoprecision/datasets/catalog.py`, `src/oncoprecision/training/compatibility.py`.
- Source-specific dataset audit/adapters: `datasets/mammo_mx.py`, `datasets/vindr_mammo.py`, `datasets/source_adapters/`.
- Spatial detection and patient-grouped split contracts: `src/oncoprecision/datasets/spatial.py`, `datasets/splits.py`.
- Experiment lifecycle and provenance: `src/oncoprecision/experiments/`.
- Typed module DAG and adapters: `src/oncoprecision/integration/runtime.py`, `integration/registry.py`, `integration/pathway_adapters.py`.

**Result:** most Lab concepts are useful, but most are not missing capabilities. They are proposed domain abstractions that overlap existing canonical owners at different levels. Reuse or translate them at boundaries. Add only genuinely absent semantics after contract and regression tests establish the gap.

## 2. Evidence and interpretation rules

This matrix was produced by inspecting GitHub trees and source files on the refs above. It was not produced by running the Lab helper on a local checkout.

The Lab package's own `docs/IMPLEMENTATION_REPORT.md` states:
- Phase 0 repository inspection was BLOCKED because the package author did not have access to the live repository.
- The package's 151 tests and 14/14 mutation checks ran on synthetic fixtures.
- Its five dataset adapters were not checked against real releases.
- Its engine ports were exercised with test doubles, not the actual OncoPrecision engines.
- The prior OncoPrecision regression suite was not run from that package environment.

Accordingly, this document uses four distinctions:
- **Present:** an authoritative current-main module/contract exists for the responsibility.
- **Partial:** the responsibility exists, but the Lab abstraction adds fields, semantics or aggregation not present in one canonical contract.
- **Missing:** no equivalent canonical owner was located in the inspected `src/oncoprecision` tree.
- **Do not import:** direct reuse would violate privacy, scientific semantics or an existing owner boundary.

A matching class or filename is not proof of equivalent behaviour.

## 3. Field-level canonical entity mapping

### 3.1 Shared `CanonicalEntity` base

Lab source: `oncoprecision_lab/canonical/base.py`; semantics: `canonical/field_specs.py`.

| Lab field | Current canonical owner / evidence | Mapping | Required handling |
|---|---|---|---|
| `dataset_id` | `DatasetRecord.dataset_id`; DataCatalog profile and manifest identifiers | Present | Require exact source namespace; do not merge identifiers across datasets. |
| `source_version` | `DatasetRecord.version`; source acquisition/audit manifests; experiment dataset version | Present, distributed | Pin exact release and bind every adapter result to it. |
| `source_record_id` | No general persisted raw row-ID field; AIME emits keyed `patient_internal_id`, study/series/instance internal IDs | Do not import raw | Lab spec says source ID is preserved verbatim. That conflicts with the current PHI-minimizing boundary. Keep raw IDs in process memory only; use namespaced HMAC references for persisted patient/study identity. |
| `source_hash` | `IntakeRecord.file_sha256`, source file inventories, Mammo-MX image SHA-256, manifests | Partial | Keep file-level and raw-row-level hashes distinct. Add row hash only when it has a defined source-row serialization. |
| `provenance` | `IntakeRecord`, `ProvenanceRecord`, pixel-artifact manifest, Experiment Registry provenance/attestation | Partial | Reuse the relevant records. Do not add an unscoped second provenance store. |
| `canonical_id` | AIME internal pseudonymous hierarchy; spatial manifest image IDs; experiment IDs | Partial | Derive stable IDs from dataset namespace + protected HMAC/source identity. Never derive persisted IDs from raw patient identifiers. |
| `validation_status` | AIME intake status, DatasetRecord admission, QC reports, validation matrix and source-audit evidence | Partial | Keep governance admission, technical validity, domain validation and clinical validity as separate states. Do not collapse them into one Boolean. |

**Important privacy finding:** Lab's prose describes pseudonymous patient entities, but its shared base contract requires `source_record_id` verbatim from the source and `PatientRecord.alternate_source_ids` can carry additional source IDs. Those values must not be persisted untransformed. The existing AIME HMAC pattern is the appropriate boundary; any crosswalk must remain separately protected and access-controlled.

### 3.2 `PatientRecord`

Lab source: `canonical/patient.py`.

| Lab field | Current canonical owner / evidence | Mapping | Required handling |
|---|---|---|---|
| `dataset_id`, `source_version`, `source_hash`, `provenance` | Shared base mapping above; AIME intake manifest | Partial | Bind patient evidence to exact dataset release and source provenance. |
| `source_record_id` | Raw DICOM PatientID / source metadata is transformed by `intake.engine._internal_id()` using HMAC-SHA256 | Do not import raw | Persist only HMAC-derived internal IDs. |
| `identity_resolution` | `IntakeRecord.patient_internal_id`; Mammo-MX identity override and `patient_identity_status` / linkage evidence in the spatial manifest | Partial | Add explicit resolution semantics only when evidence distinguishes source patient ID, verified crosswalk, study-level surrogate or unresolved identity. An HMAC proves stable pseudonymization, not longitudinal identity truth. |
| `alternate_source_ids` | Source-specific crosswalk utilities exist for CBIS-DDSM and INbreast; no general canonical alias ledger | Missing / partial | If required, persist only separately keyed aliases or an opaque crosswalk reference. Never store raw alias IDs in manifests. Aliases must be included in patient-level leakage checks. |

**Patient-level split rule:** if reliable patient identity is unavailable, do not manufacture a longitudinal patient. Use the source's published split where permitted; otherwise block the split-dependent task.

### 3.3 `StudyRecord`

Lab source: `canonical/study.py`.

| Lab field | Current canonical owner / evidence | Mapping | Required handling |
|---|---|---|---|
| Base fields | DatasetRecord + source/AIME manifests | Partial | Same requirements as the shared base. |
| `patient_id` | `StudyReference(patient_internal_id)`; `IntakeRecord.study_internal_id` and `patient_internal_id` | Present at intake-reference level | Translate to the canonical HMAC patient reference. |
| `grouping` | AIME hierarchy plus patient-split validators and source-specific split policy | Partial | Record whether grouping is source-defined or only a surrogate. Do not equate StudyInstanceUID with patient identity. |
| `study_ordinal` | No general chronological study ordinal in the inspected core contract | Missing | Only add when a source supplies a verified ordering relation. Required for some pathology-imaging temporal linkage; never infer from row order. |

### 3.4 `BreastRecord`

Lab source: `canonical/breast.py`.

| Lab field | Current canonical owner / evidence | Mapping | Required handling |
|---|---|---|---|
| Base fields | DatasetRecord + source/AIME manifests | Partial | Same base rules. |
| `patient_id`, `study_id` | AIME patient/study hierarchy | Partial | Existing references exist, but there is no standalone canonical breast entity in the inspected `src/oncoprecision` tree. |
| `laterality` | `ImageMetadata.laterality`; Mammo-MX metadata and DICOM/CSV consistency check; CBIS/INbreast source adapters | Present at image/source-row level | A logical breast key can be derived only after validating same-patient + same-study + laterality linkage. Do not add a breast object by assuming every row is an independent breast. |

**Gap:** the Lab package offers a useful intermediate anatomical entity, but current OncoPrecision stores laterality primarily at the image/source-manifest level. A breast-level contract is a possible extension, not an excuse to duplicate patient or study stores.

### 3.5 `AcquisitionRecord`

Lab source: `canonical/acquisition.py`.

| Lab field | Current canonical owner / evidence | Mapping | Required handling |
|---|---|---|---|
| `acquisition_type` | `DicomImage.acquisition_support` classifies supported 2D MG versus unsupported SOP/acquisition forms; source profile and release evidence describe acquisition domain | Partial | Do not equate supported 2D DICOM SOP class with proof of native FFDM versus digitized film. That requires separate source/DICOM evidence. |
| `manufacturer`, `model` | `ImageMetadata.manufacturer`, `manufacturer_model_name` | Present | Extracted from DICOM; missing values remain unknown. |
| `institution_code`, `country` | Source profile may declare country; no equivalent general pseudonymous institution code in ImageMetadata | Partial / missing | Institution code must be pseudonymous and evidence-backed; never add institution name/address from source data. |
| `detector_type` | `ImageMetadata.detector_type`, detector manufacturer/model/configuration fields | Present | Retain DICOM-derived values and source provenance. |
| `kvp`, `exposure_mas`, `compression_force_n` | Same fields in `ImageMetadata` | Present | Units and DICOM source tags must be preserved. Missing values remain unknown; do not infer them. |

**Decision:** map the Lab acquisition abstraction from the existing DICOM metadata projection. Do not introduce a second DICOM metadata parser or treat source profile declarations as observed scanner evidence.

### 3.6 `ImageRecord` and `ScaleInfo`

Lab source: `canonical/image.py`.

| Lab field | Current canonical owner / evidence | Mapping | Required handling |
|---|---|---|---|
| `patient_id`, `study_id` | AIME IntakeRecord/PatientReference/StudyReference | Present at intake level | Use internal HMAC references, not raw UIDs/IDs. |
| `breast_id` | No standalone breast entity; laterality is image-level | Missing / partial | Do not fabricate a breast reference before the breast-level grouping contract is established. |
| `laterality`, `view` | DICOM `ImageMetadata`; Mammo-MX metadata audit cross-checks DICOM against source CSV | Present | Retain source and DICOM observations separately until reconciled. |
| `acquisition_id` | DICOM ImageMetadata fields, but no canonical acquisition entity ID | Partial | Link to an acquisition record only if an acquisition-level identity/grouping rule is defined. |
| `rows`, `cols` | DICOM ImageMetadata and AIME decoded pixel representations | Present | Validate metadata dimensions against decoded array dimensions. |
| `scale.state`, `row_mm`, `col_mm`, `source` | `ImageMetadata.pixel_spacing_mm`, `imager_pixel_spacing_mm`, geometry validation and MLLE spacing guards | Present at metadata/measurement boundary | Keep spacing source explicit. Unknown or conflicting spacing must not enable millimetres. Do not substitute ImagerPixelSpacing for PixelSpacing without a documented protocol. |
| `original_file` | Local intake source path is runtime-only; spatial manifests may store safe relative paths; streaming target requires a remote asset reference | Partial | For the target workflow, replace path assumptions with a pinned remote asset/member reference. Never store a workstation absolute path in durable manifests. |
| `file_sha256` | `IntakeRecord.file_sha256`, Mammo-MX source manifest | Present | Preserve as original DICOM byte identity. |
| `pixel_sha256` | AIME decoded pixel artifact manifest and Mammo-MX audit manifest | Present | Preserve representation/transform identity; ensure algorithm/version and dtype/shape are bound. |
| `published_split` | Patient-level split manifests and source-published split handling | Present outside the image record | Keep split assignment as a separate immutable, patient-grouped artifact; do not duplicate it as mutable image metadata. |
| `localization_state`, `localization_basis` | `datasets/spatial.py`: annotation state + explicit negative evidence; source adapters and annotation audit | Partial | Preserve UNKNOWN distinctly from KNOWN_NEGATIVE. An absent box is not a negative. Do not force a Lab state into the detection schema unless the source evidence supports the exact mapping. |

### 3.7 `AnnotationRecord`

Lab source: `canonical/annotation.py`.

| Lab field | Current canonical owner / evidence | Mapping | Required handling |
|---|---|---|---|
| `image_id` | AIME internal image reference; spatial manifest image UID | Present at different layers | Translate through the canonical image/asset reference. |
| `kind` | Spatial detection manifest supports reader-adjudicated boxes; mask datasets and adjudicated-mask manifest handle masks; source adapters preserve source-specific geometries | Partial | Keep geometry types pathway-specific. |
| `geometry` — `BoundingBox` | Spatial `bbox_xyxy`, coordinate system and bounds validator | Present for the supported detection contract | Only accept verified/adjudicated boxes under its coordinate and negative-policy rules. |
| `geometry` — `Contour`, `MaskRef`, `PointGeometry` | Existing mask/segmentation artifacts and source-specific adapter outputs; no single unified geometry record equivalent located | Partial | Preserve original geometry and coordinate frame. Never convert boxes to contours/masks or assume all annotation formats are interchangeable. |
| `finding_categories` | Source annotation adapters, spatial label map and task contract | Partial | Use source-specific mapping with versioned taxonomy and explicit provenance. |
| `finding_birads` | Source annotation metadata / BI-RADS audit | Partial | Radiologic assessment only; never pathology. |
| `source_label_raw` | Source adapters and audit evidence | Partial | Retain only where permitted and necessary for provenance; exclude direct identifiers and never use raw text as model target without normalization. |

### 3.8 `LabelAssertion`

Lab source: `canonical/labels.py`.

No first-class canonical label-assertion entity was located in the current `src/oncoprecision` tree. The relevant existing owners are source-specific metadata/audits, task-dataset compatibility, spatial label maps and experiment manifests.

| Lab field | Current canonical owner / evidence | Mapping | Required handling |
|---|---|---|---|
| `concept`, `value` | Mammo-MX D1-D4 density and B0-B6 BI-RADS values; VinDr and CBIS/INbreast source adapters; task compatibility registry | Partial | Keep source vocabularies and mappings versioned. BI-RADS, density and lesion category are distinct concepts. |
| `scope`, `target_id` | Source rows are associated with image IDs; anatomical scope is not necessarily established by row granularity | Partial / evidence gap | Record storage association separately from biological/anatomical scope. Do not silently assume image-level versus breast-level label scope. |
| `origin`, `verification` | Source documentation, reader/adjudication evidence, dataset-specific audit | Partial | Source-declared, reader consensus and adjudicated labels must remain distinguishable. |
| `completeness`, `state` | Spatial manifest annotation state and validation reports | Partial | Preserve UNKNOWN, NOT_ANNOTATED, UNAVAILABLE and explicit negative as distinct states. |

**Mammo-MX caution:** its CSV row is keyed by ImageID and its audit cross-checks BI-RADS/density/laterality/view against that ID and DICOM. This establishes a row/image association, but it does not by itself settle the underlying label scope. The Lab adapter deliberately leaves scope unresolved pending release-level evidence. Retain that abstention.

### 3.9 `PathologyRecord` and `PathologyLinkage`

Lab source: `canonical/pathology.py`.

| Lab field | Current canonical owner / evidence | Mapping | Required handling |
|---|---|---|---|
| Patient, laterality, scope, diagnosis, specimen, subtype | No equivalent first-class pathology contract in the inspected canonical `src/oncoprecision` package | Missing | Keep as a future research contract only. Do not activate the Malignancy pathway. |
| `linkage.status`, `breast_id`, `lesion_id`, `temporal`, `audit_ref` | Malignancy edges remain BLOCKED_BY_POLICY; no approved lesion/specimen linkage pipeline was identified | Missing / blocked | Require auditable patient + breast + lesion/specimen + laterality + temporal linkage before any pathology-linked task becomes eligible. |
| `lesion_level_usable`, `breast_level_usable` | Not an active canonical main capability | Do not import as operational | These predicates must not be treated as validated merely because Lab tests pass. |

BI-RADS 6, density, patient-level diagnosis and pathology cannot be substituted for lesion-linked histopathology.

### 3.10 `EvidenceRecord`

Lab source: `canonical/evidence.py`.

| Lab field | Current canonical owner / evidence | Mapping | Required handling |
|---|---|---|---|
| `check_id`, `status`, `severity`, `method`, `message`, `details`, `n_checked`, `n_failed` | `QCCheck`/`QCReport`, AIME validation/governance reports, source audit reports and master validation matrix | Partial | Reuse these report owners; do not create a parallel evidence ledger. |
| `dataset_id`, `release` | DatasetRecord, dataset manifests and exact-version experiment manifest bindings | Present, distributed | Bind every evidence item to exact dataset release and evidence hash. |
| `evidence_id` | SHA-256 manifests and experiment evidence references | Partial | Define a stable content hash only after canonical serialization and schema version are fixed. |

**Potential extension:** a normalized evidence DTO may unify check identity, exact release, evidence hash and severity for the compatibility planner. It must reference canonical source evidence rather than duplicate it.

## 4. Aggregate Lab contracts and non-entity modules

| Lab component | Current canonical owner | Reconciliation |
|---|---|---|
| `DatasetSnapshot` | AIME DatasetManifest, source-specific manifests, spatial manifest, Experiment input snapshot and ExperimentManifest hashes | Partial. Lab snapshot aggregates every entity and split. Current main uses several specialized immutable manifests; map and hash them rather than creating a second global dataset database. |
| `SplitAssignment` | Patient split manifests, `datasets/splits.py`, spatial split validation and experiment split hashes | Present/partial. Keep patient grouping and sealed-test lifecycle authoritative. |
| `AdapterIssue` | Intake reason codes, QC checks, source-audit findings and validation reports | Partial. Normalize stable reason codes only if downstream consumers need them. |
| `DatasetSourceProfile` / Dataset Registry | `datasets/catalog.py`, packaged source profiles and task-dataset compatibility registry | Present/partial. Lab profile claims marked NOT_VERIFIED must remain declarations, not evidence. Avoid a second registry. |
| `DatasetManifest` | AIME `DatasetManifest`, Mammo-MX acquisition/audit manifests, spatial manifest | Present/partial. Keep source inventory, remote asset references, annotations and derived artifacts in separate manifest roles. |
| `CompatibilityDecision` / `ExecutionGuard` | `training/compatibility.py`, DataCatalog eligibility, platform integration registry/runtime fail-closed gates | Partial. Lab expresses per-release/task/config restrictions more granularly; map missing restrictions into existing canonical compatibility/runtime boundary rather than adding a second decision authority. |
| `EnginePort`, `DetectorPort`, `ExternalSegmenterPort` | `integration/runtime.py`, `integration/pathway_adapters.py`, module registry | Present at the typed DAG/adapter boundary. Lab ports are proposals; their own report says real engine signatures were unavailable. Build thin wrappers only after exact engine API and contract-version mapping is inspected. |
| Lab experiment manifest/reproducibility/leakage | `experiments/manifest.py`, `bundle.py`, `execution.py`, `registry.py`, `provenance.py`, `replication.py` | Present/partial. Do not add a parallel experiment registry. Compare any additional Lab invariants to current manifest validation and tests. |
| Lab evaluation/domain generalization | `src/oncoprecision/evaluation`, task-specific metrics and experiment evaluation gates | Partial. Preserve task-specific reference standards and dataset-domain boundaries. |
| Lab `BoundedImageCache` | Not equivalent to current storage lifecycle; PR #29 has the stronger content-addressed bounded cache, leases, accounting and artifact/checkpoint archive | Do not import. Reconcile PR #29's cache lifecycle with the target source-provider contract. |

## 5. Source-adapter reconciliation

| Dataset | Lab proposal | Current-main evidence | Decision |
|---|---|---|---|
| Mammo-MX | `MammoMXAdapter`, `SCHEMA_ASSUMPTION`; one metadata CSV; annotations/pathology unresolved | `datasets/mammo_mx.py` already validates Zenodo 17740027 metadata, B0-B6 archive catalogue, DICOM/CSV linkage, DICOM decode and density audit | Reuse current adapter as authority. Adapt Lab's canonical records only after exact release/schema validation. |
| VinDr-Mammo | `VinDrMammoAdapter`, `SCHEMA_ASSUMPTION`; breast and finding CSVs; exam-level grouping caveat | `datasets/vindr_mammo.py`, streaming asset provider and tests already implement source-specific annotation and access checks | Reuse current adapter and semantics. Do not import Lab's guessed column/path assumptions as facts. |
| CBIS-DDSM | Lab adapter, schema assumptions and patient crosswalk support | `datasets/source_adapters/cbis_ddsm.py` and tests | Existing canonical implementation; compare only uncovered contract semantics. |
| INbreast | Lab adapter, XML assumptions | `datasets/source_adapters/inbreast.py` and tests | Existing canonical implementation; Lab's XML assumption must not replace source-native audit. |
| CMMD | Lab adapter | No equivalent current source adapter located in inspected `src/oncoprecision/datasets` | Potential genuine addition. Block use until clinical XLSX/CSV semantics, patient IDs, specimen linkage, laterality, temporal relation and source license/access evidence are audited. |

All five Lab adapters remain synthetic-only/schema-assumption proposals until checked against the exact source releases.

## 6. Critical streaming and storage boundary

This contract reconciliation does **not** close the 74.6 GB Mammo-MX acquisition gap.

Target behaviour remains:
1. Pin Zenodo record 17740027 release/version and exact 13 archive identities.
2. Keep small metadata, source/member references, annotations, manifests, patient HMACs, splits and durable experiment artifacts outside the raw-image cache.
3. Read remote ZIP central directories through verified HTTP Range requests.
4. Retrieve only the requested DICOM member; verify member size/CRC and compute an image-level SHA-256.
5. Place the requested member in the PR #29 bounded cache under an active lease.
6. Feed that single asset into existing AIME/QC/scanner characterization and then the task-specific adapter.
7. Persist durable outputs through the canonical artifact/Experiment Registry boundary; release the lease.
8. Fail closed on ignored Range (HTTP 200/full body), bad Content-Range, redirect/ETag/size drift or corrupt ZIP/member. Never fall back to a full archive download.

Lab's `BoundedImageCache` is not a replacement for PR #29: it is a simple fetcher cache without the same active-lease, disk-budget, durable-artifact and checkpoint lifecycle. Current main's `streaming_assets.py` is VinDr/PhysioNet-specific; it does not implement the Mammo-MX Zenodo provider.

**Operator restriction:** do not run `scripts/acquire_mammo_mx.py --all-cohorts` and do not use the local-mirror bootstrap for the 74.6 GB target. See ADR-0042 and `docs/integration/ONCOPRECISION_LAB_STREAMING_RECONCILIATION.md` on PR #43.

## 7. Integration policy derived from the mapping

1. **No package copy into `src/oncoprecision_lab` as-is.** The staged package remains a reference implementation.
2. **No second DataCatalog, DatasetRecord, AIME, DICOM reader, cache, CompatibilityEngine, IntegrationRuntime or Experiment Registry.**
3. **No raw source patient IDs in durable canonical records.** Persist HMAC-scoped references and evidence; keep any reversible crosswalk separately protected.
4. **No semantic coercion:** NOT_ANNOTATED is not EXPLICIT_NEGATIVE; BI-RADS is not pathology; density is not a tissue mask; boxes are not contours/masks; study identity is not patient identity; source profile claims are not observed evidence.
5. **No promotion of Lab schema assumptions to validated source mappings** until exact release inspection and source documentation support each field.
6. **No Malignancy activation** until lesion/specimen-level pathology linkage is independently audited and the policy gate is deliberately changed through its own approved process.
7. **Every extension must use the current schema/versioning owners** and pass exact producer/consumer runtime conformance tests.

## 8. Acceptance tests required before Phase 0 can close

### 8.1 Local repository inventory
- Run Lab `scripts/phase0_inventory.py` on a clean local checkout of the exact target branch.
- Capture branch, commit, dirty state and test baseline.
- Review its output manually; its collision scanner is name-based and cannot establish semantic equivalence or detect the privacy conflict described above.

### 8.2 Contract-level tests
- Verify exact dataset-release binding for every adapted entity and evidence object.
- Assert no raw PatientID, StudyInstanceUID, SeriesInstanceUID, SOPInstanceUID, absolute path or reversible identifier enters persisted manifests, logs or Git.
- Assert HMAC identity stability across runs with the same protected key version and deliberate non-equivalence across different key versions.
- Validate patient → study → breast → image reference integrity without inventing unresolved links.
- Validate unknown/missing label scope remains UNKNOWN.
- Validate NOT_ANNOTATED never becomes KNOWN_NEGATIVE.
- Validate BI-RADS/density remain separate from histopathology.
- Validate box/contour/mask/point geometry cannot be silently converted.
- Validate unknown spacing never permits millimetre measurements.
- Validate source profile claims do not satisfy evidence gates unless separately verified.
- Validate evidence binds to exact dataset release, check version and content hash.

### 8.3 Regression and runtime tests
- Run the full existing main suite before any contract migration.
- Add narrow adapter/serialization round-trip tests for each approved translation.
- Exercise producer and consumer ports through the existing IntegrationRuntime.
- Preserve the current 33-edge policy: 30 non-malignancy conformance edges as recorded by PR #28; three Malignancy edges remain BLOCKED_BY_POLICY.
- Re-run static analysis, typing, dependency/security checks, package build and platform traceability after any code change.

### 8.4 Streaming tests (separate implementation gate)
- Mock-server HTTP Range and ZIP central-directory/member tests.
- No full-body fallback, exact object validator and member integrity tests.
- Hard cache ceiling, active lease, concurrent readers, crash recovery and re-fetch tests.
- End-to-end synthetic remote member → cache lease → AIME → task mini-batch → durable artifact → lease release → re-fetch.
- Throughput/bytes-transferred measurements below and above the configured cache ceiling.
- Only after these pass, an authorized real-data pilot can establish source/provider behaviour.

## 9. Phase 0 status

| Work item | Status | Evidence |
|---|---|---|
| Remote inventory of main tree | COMPLETE | GitHub recursive tree; 506 entries; not truncated |
| Remote inventory of staged Lab package | COMPLETE | Package recursive tree; 99 entries; not truncated |
| Field-level entity mapping | COMPLETE — preliminary static mapping | Lab class definitions/field specs and current canonical owners inspected |
| Privacy conflict in Lab base identity | IDENTIFIED — must resolve before reuse | `source_record_id` is verbatim per Lab field spec; current AIME uses HMAC pseudonyms |
| Source adapter mapping | COMPLETE — preliminary | Mammo-MX, VinDr, CBIS-DDSM and INbreast current owners located; CMMD not located in canonical src tree |
| Local `phase0_inventory.py` execution | NOT RUN | Requires local checkout/runtime |
| Main regression baseline in local environment | NOT RUN | No local test execution in this remote audit |
| Contract serialization/conformance matrix | NOT RUN | Planned after local baseline |
| Any repository code migration | NOT STARTED | No production code changed by this audit |

**Phase 0 is not yet fully closed.** The remote field-level mapping is recorded, but local inventory and regression evidence remain required. No capability is promoted to real-data validated by this document.

## 10. Primary source files inspected

### Lab staged branch
- `research/lab-integration-staging/oncoprecision-lab/README.md`
- `docs/INTEGRATION_GUIDE.md`
- `docs/IMPLEMENTATION_REPORT.md`
- `docs/CONTRACTS.md`
- `oncoprecision_lab/canonical/base.py`
- `canonical/patient.py`, `study.py`, `breast.py`, `acquisition.py`, `image.py`, `annotation.py`, `labels.py`, `pathology.py`, `evidence.py`, `snapshot.py`, `field_specs.py`
- `dataset_adapters/*`
- `ingestion/image_streaming.py`
- `compatibility/*`
- `integration/ports.py`

### Current main
- `src/oncoprecision/governance/contracts.py`, `governance/registry.py`
- `src/oncoprecision/contracts.py`
- `src/oncoprecision/dicom/reader.py`
- `src/oncoprecision/intake/engine.py`, `intake/artifacts.py`, `intake/contract_bridge.py`
- `src/oncoprecision/datasets/catalog.py`, `mammo_mx.py`, `vindr_mammo.py`, `source_adapters/cbis_ddsm.py`, `source_adapters/inbreast.py`, `spatial.py`, `streaming_assets.py`, `splits.py`
- `src/oncoprecision/training/compatibility.py`
- `src/oncoprecision/experiments/manifest.py`, `registry.py`
- `src/oncoprecision/integration/runtime.py`, `registry.py`, `pathway_adapters.py`

### Related architecture decision
- PR #43: `docs/decisions/ADR-0042-lab-contracts-and-mammo-mx-remote-streaming.md`
- PR #43: `docs/integration/ONCOPRECISION_LAB_STREAMING_RECONCILIATION.md`
