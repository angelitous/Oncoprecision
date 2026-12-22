# OncoPrecision — Evidence-Based Hybrid Research Runtime Architecture

**Document status:** architecture recommendation / design baseline; not an implementation claim  
**Date:** 2026-12-22  
**Repository:** `angelitous/Oncoprecision`  
**Architecture branch:** `architecture/onco-hybrid-research-runtime-20261222`  
**Base:** field-level reconciliation commit `0b30be0ed1b5be57e706ee052084c11857ae2ef4`  
**Current main inspected:** `2022c035b865a4294c91faf1c0652dca20abf57f`  
**Scope:** OncoPrecision + staged `oncoprecision-lab-integration`, with the existing 74.6 GB Mammo-MX acquisition constraint.

---

## 1. Executive architecture decision

The best-fit target is a **local-first, hybrid, data-centric medical-imaging research platform**, implemented initially as a **modular monolith with explicit ports/adapters**, a **bounded leased raw-asset cache**, a **separate immutable derived-artifact archive**, and a **single governed scientific execution graph**.

The platform has four cooperating planes:

1. **Control plane** — dataset catalog, source profiles, admission/governance, task-dataset compatibility, frozen protocols, experiment registry, campaign scheduling, permissions and audit.
2. **Data plane** — source-specific asset resolution, remote ZIP directory indexing, HTTP Range transport, bounded raw DICOM cache and leases, DICOM parsing/decoding, metadata and image integrity.
3. **Scientific execution plane** — AIME, image QC, scanner/physics characterization, ROI, BCQE/FCM, NVCE/MLLE, detection and task-specific evaluation through typed module ports.
4. **Evidence plane** — source/release manifests, hashes, patient-grouped splits, provenance, calibration, experiment results, model/checkpoint lineage and limitations.

This is deliberately **not** a microservice-first architecture, a cloud-first architecture, a complete source mirror, or a second implementation of the Lab package. It fits the current local/hybrid constraints and preserves a path to future institutional DICOMweb and multi-site operation.

### Decision summary

| Concern | Recommended decision |
|---|---|
| Deployment now | Single-machine, local-first Python runtime; stable internal APIs and CLI/local supervisor |
| Architectural style | Modular monolith + hexagonal boundaries + typed contracts |
| Data placement | Metadata/manifests local; original DICOM retrieved on demand; durable derived artifacts retained by explicit policy |
| Mammo-MX 74.6 GB | Remote ZIP central-directory index + byte-range member fetch; no full archive mirror |
| Raw asset storage | Hard-bounded, content-addressed cache; lease-protected; configurable retain-until-pressure or evict-after-use |
| Durable storage | Separate content-addressed artifact/checkpoint archive with provenance requirements |
| Scientific graph | Existing `IntegrationRuntime` and 33-edge registry; do not create a second scientific DAG engine |
| Job lifecycle | Existing local supervisor/queue and recovery model; add only missing state transitions and provider integration |
| AI framework | Keep PyTorch; use MONAI selectively for medical-imaging transforms/workflows; use nnU-Net as a segmentation baseline, not as the platform |
| Metadata/interoperability | DICOM for image source; source-specific adapters + canonical contracts; DICOMweb provider when an institutional PACS exists |
| Database | Existing local SQLite/catalog/registry for metadata and state; binary images remain files, never database BLOBs |
| Cloud | Not required for current target; keep provider interfaces cloud-neutral |
| Clinical boundary | Research only; no automatic clinical promotion; Malignancy remains blocked |

The evidence supports the *hybrid data architecture* rather than indiscriminate centralization: an analysis of five EU medical-imaging AI infrastructures found that hybrid designs combine local data control with selective centralization after authorization, and that a common data model remains necessary [1]. This is evidence from real infrastructure projects, not proof that one exact implementation is universally optimal.

---

## 2. Literature and standards synthesis

### 2.1 Medical-imaging data infrastructure

Kondylakis et al. examined the infrastructure experience of five EU medical-imaging AI projects. The projects used centralized, federated and hybrid designs. Their synthesis argues that hybrid architectures can combine institutional control/data sovereignty with centralized processing of approved subsets, while requiring a common data model and standardized imaging metadata [1].

**Architectural implication:** keep source datasets and institutional data under their permitted control; localize only approved data and only when needed. Build one canonical contract boundary, but allow source-specific extensions and explicit UNKNOWN states. Do not force every dataset into identical semantics.

The same study reports use of DICOM as the common imaging standard, while clinical-data models vary and can involve FHIR, OMOP-CDM, SNOMED CT and LOINC [1]. Therefore:
- DICOM remains the image-object standard.
- FHIR/OMOP are future clinical-data interoperability options, not substitutes for DICOM and not prerequisites for this image-only research runtime.
- A canonical internal model is needed, but it must not erase source provenance or turn unknown source semantics into assumed truth.

### 2.2 Medical-image curation is a first-class subsystem

The SIIM survey/guideline describes medical-image curation as a multi-stage process covering collection, sorting, filtering, tagging, normalization, standardization, conversion, de-identification, storage, annotation and workflow [2]. It emphasizes that dataset representativeness affects model performance and generalization.

**Architectural implication:** AIME, QC, scanner metadata, labels, annotations, splits and data provenance are not incidental preprocessing scripts. They are first-class platform services whose outputs must be versioned and tested before a model can consume them.

### 2.3 Medical-imaging frameworks should be composable, not become the platform

MONAI is a PyTorch-based, community-supported framework with medical-imaging-specific transforms, networks, loss functions, evaluation utilities, composable APIs, caching and training workflows [3]. Its paper stresses that medical images carry geometry, physiology and physics information that generic image pipelines may ignore. MONAI's `CacheDataset` and `PersistentDataset` illustrate deterministic-transform caching, but the documentation also makes clear that cache capacity must be considered relative to RAM/dataset size [3].

nnU-Net showed that dataset fingerprints and interdependent rules can configure preprocessing, architecture, training and post-processing for a given biomedical segmentation task, with strong results over 23 public datasets [4].

**Architectural implication:**
- Keep OncoPrecision's source, governance, AIME, evidence and experiment layers as the authority.
- Use MONAI where its transforms, loaders, losses or training utilities add value; wrap them behind existing engine ports.
- Evaluate nnU-Net as a reproducible segmentation baseline where the task/labels fit.
- Do not replace the platform with MONAI, nnU-Net or another model framework.
- Cache deterministic transforms selectively under an explicit capacity/retention policy; stochastic augmentation must remain in the training step.

### 2.4 Workflow orchestration and reproducibility

A 2026 neuroimaging workflow paper describes Snakemake for expressing a coherent chain of processing steps. It highlights single-command execution, automatic parallelization, avoiding unnecessary recomputation when only downstream parameters change, and portability across local and remote computing environments [5].

The 2025 healthcare ML roadmap identifies automation/orchestration, modularity, versioning, reproducibility and monitoring as important MLOps principles [6].

**Architectural implication:** retain a machine-readable graph, immutable inputs, idempotent steps, content hashes and a durable run journal. However, OncoPrecision already has an IntegrationRuntime DAG and a local supervisor/queue. It should not add Snakemake, Airflow, Prefect, Celery, Nextflow or a new scheduler merely to duplicate those capabilities. A later Snakemake/Nextflow export can be considered when HPC portability or third-party workflow reproduction is a demonstrated need.

### 2.5 Robustness, calibration and monitoring

The MLHOps survey covers data sources, preparation, engineering, training, evaluation, deployment, long-term monitoring, distribution shift, fairness, privacy and ethical considerations [7]. A separate resilience-aware MLOps study proposes adding resilience optimization, post-hoc uncertainty calibration, uncertainty monitoring and graceful degradation [8]. Its experiments used DermaMNIST, BloodMNIST and PathMNIST, not mammography, so its results do **not** establish clinical effectiveness for breast imaging.

**Architectural implication:** calibration, uncertainty, drift monitoring and controlled adaptation belong in the experiment/evaluation lifecycle. They are not reasons to permit unreviewed retraining or automatic clinical deployment.

### 2.6 Mammography makes scanner/domain characterization mandatory

A multi-center mammography study compared eight detection methods across six digital mammography datasets and five unseen domains. It found performance shifts associated with acquisition protocols, manufacturers, age, breast density, lesion size and malignancy; a single-source domain-generalization pipeline improved AUC from 0.79 to 0.89 in that study [9].

A more recent mammography study published online on 11 November 2026 (scheduled for the February 2027 issue) compares ML and DL across GE/Hologic domains and an external CBIS-DDSM technology-shift test. It reports vendor-direction asymmetry and family-specific degradation [10].

**Architectural implication:** acquisition/scanner metadata must travel with every eligible image and experiment. Evaluation must include patient-grouped internal testing and independent external testing; report vendor/site/task-specific error profiles. A random image-level split is insufficient.

### 2.7 Research reporting and reference standards

CLAIM 2024 recommends the term **reference standard** rather than “ground truth”, distinguishes internal testing from external testing, and asks authors to report image acquisition details, data partitioning, reference-standard methods and model evaluation [11]. CLAIM is a reporting guideline, not an architecture specification or a substitute for study design.

**Architectural implication:** all experiment records should distinguish source label, adjudicated annotation, reference standard, internal test and external test. Never conflate BI-RADS, breast density, lesion annotations and histopathology.

### 2.8 Standards for future institutional imaging access

DICOMweb (DICOM PS3.18) defines REST web services for DICOM studies, series and instances, including metadata, rendered objects, frames and bulk data. QIDO-RS is the search transaction, WADO-RS the retrieve transaction and STOW-RS the store transaction [12,13].

**Architectural implication:** create an optional DICOMweb asset-provider adapter for future PACS/vendor systems. Do not emulate DICOMweb over Zenodo ZIPs and do not make a PACS mandatory for the current public-dataset workflow.

OME-NGFF/Zarr research supports chunked, multiscale cloud-oriented access for bioimaging data [14]. It is not a replacement for original mammography DICOM. It may be benchmarked later for derived multi-scale images, large patch collections or spatial feature arrays; adopting it for the initial 2D mammography source path would add conversion and validation work without a demonstrated bottleneck.

---

## 3. Proposed runtime architecture

### 3.1 System context

```mermaid
flowchart TB
    U[Researcher / CLI / local UI] --> SUP[Local Supervisor and Campaign Controller]
    SUP --> GATE[Governance + Task Compatibility + Frozen Protocol]
    GATE --> JOBS[Durable Job State / Queue]
    GATE --> EXP[Experiment Registry]

    subgraph DATA[Data plane]
      CAT[Dataset Catalog and Release Manifest]
      REF[Asset Resolver]
      ZEN[Zenodo ZIP Range Provider]
      LOCAL[Existing Local-Source Provider]
      DICOMWEB[Future DICOMweb Provider]
      IDX[Remote ZIP Central-Directory Index]
      RANGE[HTTP Range Client]
      CACHE[Bounded Content-Addressed Raw Cache + Leases]
      CAT --> REF
      REF --> ZEN
      REF --> LOCAL
      REF --> DICOMWEB
      ZEN --> IDX
      IDX --> RANGE
      RANGE --> CACHE
    end

    CACHE --> AIME[AIME Intake / DICOM Reader / Privacy / Hashing]
    LOCAL --> AIME
    DICOMWEB --> AIME

    subgraph SCI[Scientific execution plane]
      QC[Image QC + Scanner/Physics Characterization]
      ROI[ROI / Anatomy]
      BCQE[BCQE / FCM]
      NVCE[NVCE / MLLE]
      DET[Detection]
      EVAL[Task-specific Evaluation]
      AIME --> QC
      QC --> ROI
      ROI --> BCQE
      BCQE --> NVCE
      NVCE --> DET
      DET --> EVAL
    end

    EXP --> JOBS
    JOBS --> SCI
    SCI --> EXP
    SCI --> ART[Immutable Artifact / Checkpoint Archive]
    EVAL --> EV[Evidence / Metrics / Calibration / Reports]
    ART --> EXP
    EV --> EXP
```

This is a logical architecture, not a claim that all boxes are currently implemented. The graph uses the existing 33-edge runtime as the scientific module graph; the campaign supervisor manages job state, leases, retries and recovery. These two roles must remain distinct.

### 3.2 Control plane

The control plane answers **whether a task may run and under which frozen conditions**. It should reuse the canonical owners already inspected on `main`:

| Responsibility | Current owner to preserve |
|---|---|
| Dataset rights, ethics, privacy and admission | `src/oncoprecision/governance/contracts.py` and governance registry |
| Source dataset catalog and profiles | `src/oncoprecision/datasets/catalog.py` |
| Dataset/source adapters | `src/oncoprecision/datasets/mammo_mx.py`, `vindr_mammo.py`, `source_adapters/` |
| Task-dataset eligibility | `src/oncoprecision/training/compatibility.py` |
| Scientific graph and typed adapters | `src/oncoprecision/integration/runtime.py`, `integration/registry.py`, `integration/pathway_adapters.py` |
| Frozen experiment and audit lifecycle | `src/oncoprecision/experiments/` |
| Local command/supervision | Existing `oncoprecision local-run` and supervisor interfaces |

Add only missing contracts through these owners. Do not create a second DatasetRecord, DataCatalog, compatibility authority, IntegrationRuntime or Experiment Registry.

Every campaign must be bound to:
- exact dataset identifier and release/version;
- source manifest and admission/evidence hashes;
- task and pathway identifier;
- label/annotation/reference-standard semantics;
- patient identity and split manifests;
- frozen preprocessing/configuration and protocol hashes;
- exact code commit/tree and locked dependency environment;
- random seeds, endpoint and metric definitions;
- explicit retention policy for outputs and checkpoints.

The job controller must refuse execution when a required gate is absent, stale, mismatched or merely truthy rather than explicitly satisfied.

### 3.3 Data plane: provider abstraction

The source abstraction should return an immutable **asset reference**, not a workstation path.

Proposed logical contract (names illustrative; do not add until the existing source adapter signatures have been checked):

```python
class AssetProvider(Protocol):
    def probe(self, source_release: SourceRelease) -> ProviderCapabilities: ...
    def resolve(self, asset_ref: AssetRef) -> ResolvedAsset: ...
    def acquire(self, asset_ref: AssetRef, lease: LeaseRequest) -> LeasedAsset: ...
    def release(self, lease: AssetLease) -> None: ...
```

Provider implementations:
- **LocalDirectoryProvider** — preserves today's admitted local-source-mirror workflow.
- **ZenodoRangeZipProvider** — new implementation for Mammo-MX's archived DICOM members.
- **DicomWebProvider** — future institutional provider using QIDO-RS/WADO-RS; STOW-RS only where authorized write-back is explicitly required.

Provider capability detection is mandatory. Do not assume that every HTTP server, redirect target or repository endpoint supports byte-range access.

### 3.4 Mammo-MX remote ZIP member algorithm

Mammo-MX v1.0.0 is published on Zenodo record 17740027. The record reports 74.6 GB of files, comprising thirteen image ZIP archives plus a small `Metadata.csv`; the B2 cohort is split into seven ZIPs [15].

Required execution sequence:

1. Pin the immutable dataset version, record/file identifiers, archive name, expected archive length, published checksum metadata and source URL.
2. Retrieve `Metadata.csv` and normalize its rows without downloading image archives.
3. Probe each archive URL with HEAD and a one-byte Range GET after redirects. Record final URL/host, status, Content-Length, Accept-Ranges, ETag/Last-Modified and the exact `Content-Range`.
4. Require a conforming partial response. An HTTP 200 full-body response, missing/malformed Content-Range, 416, changed object validator, unexpected redirect/host, unexpected length or transfer encoding mismatch must fail closed.
5. Fetch only the ZIP tail needed to locate EOCD; support ZIP64 locator/EOCD. Read and validate the central directory in bounded chunks.
6. Build a release-specific entry index mapping the image identifier to archive/member metadata: member locator, local-header offset, compression method, compressed and uncompressed sizes, CRC-32 and ZIP64 facts.
7. Resolve one requested DICOM member; fetch its local header and compressed byte interval via Range. Do not fetch unrelated entries.
8. Stream decompression into a temporary file inside the bounded raw cache; enforce declared output size, configured member-size cap, compression-ratio cap, supported compression methods and decompression limits.
9. Verify member byte count and ZIP CRC-32, compute SHA-256 of the extracted DICOM bytes, then atomically publish the cache object under its content hash. Do not publish a partial file.
10. Hold a lease through DICOM intake, parsing and pixel decode (and until any file-backed consumer is finished). Release it in a guaranteed cleanup path.
11. Persist permitted durable metadata/features/evidence; never persist the original archive or extracted DICOM as a permanent source mirror.
12. Reuse cached content while permitted and until storage pressure; evict only unleased cache entries.

**Archive-level integrity limitation:** the Zenodo page publishes MD5 checksums for whole ZIP files. Selective member reads do not compute or verify the whole-archive MD5, because doing so would require reading the entire archive. Record the published archive checksum as source metadata, but do not claim whole-archive checksum validation. Verify HTTPS transport, object validators, central-directory consistency, member CRC-32, and a locally computed extracted-member SHA-256. A cryptographic publisher-provided per-member manifest would improve authenticity if available.

#### Range protocol requirements

RFC 9110 permits an origin server to ignore a Range header. MDN documents the practical distinction: successful ranges return 206 Partial Content with Content-Range; unsupported ranges may return 200 with the full body [16,17]. Therefore:
- `Accept-Ranges: bytes` is a capability hint, not a substitute for a real Range probe.
- Validate exact 206 status and exact requested byte interval.
- Validate complete object length against the pinned release record.
- Use a strong ETag with conditional range requests where supported; reject ETag/Last-Modified drift.
- Request identity representation bytes (avoid transparent content-encoding changes that invalidate offsets).
- Limit allowed redirect hosts and never log signed query strings or credentials.
- Never silently fall back to full-object download.

#### ZIP parsing/security requirements

The ZIP format locates member metadata in the central directory and member payloads relative to local headers; ZIP64 extends the ordinary 32-bit sizes/offsets for large archives [18,19]. The reader must reject unsupported multi-disk/spanned archives, encrypted entries and unsupported compression methods. It must also defend against path traversal, duplicate/conflicting member names, overlapping or out-of-bounds offsets, directory corruption, decompression bombs and unbounded central-directory sizes.

Do not rely on untrusted local-header fields alone; reconcile local headers against the central-directory entry. Do not extract directory trees. Extract only a requested safe member into a generated cache path.

### 3.5 Cache and retention architecture

Keep the cache and archive separate. They solve different problems.

**Raw DICOM cache**
- content-addressed by SHA-256 of extracted bytes;
- hard maximum byte budget;
- atomic `.part` writes and atomic finalization;
- explicit leases with owner, run ID, heartbeat and expiry;
- single-flight coordination for concurrent requests of the same asset;
- LRU/pressure eviction only for unleased entries;
- crash reconciliation for stale partial files and expired leases;
- metrics for hits, misses, bytes downloaded, bytes decompressed, bytes evicted, blocked evictions, active leases and failures;
- configurable policies `RETAIN_UNTIL_PRESSURE` and `EVICT_AFTER_USE`.

A cache budget such as 2 GiB may be a useful initial benchmark point, but it is not a universal recommendation. It must be selected by a storage/throughput benchmark on the actual workstation and remain hard-bounded.

**Derived artifact archive**
- separate directory/catalog and independent quota;
- immutable SHA-256-addressed objects;
- provenance required before bytes are written;
- distinct retention classes for reusable feature artifacts, durable run outputs and selected checkpoints;
- artifact restore verifies hash, size and experiment/run binding;
- checkpoint archive stores candidate checkpoints but does not decide scientific promotion.

Retain by default: metadata, source/release manifests, source and pixel hashes, pseudonymous patient grouping, annotations, quality/physics reports, feature matrices, evaluation results, calibration artifacts, model weights and selected checkpoints. Retain decoded images, tiles, masks and large intermediate arrays only under explicit, task-specific retention and quota policies. Do not silently create a persistent decoded copy of the entire cohort.

PR #29 already proposes the stronger bounded-cache/lease/artifact lifecycle and is the reuse target. Do not substitute the staged Lab `BoundedImageCache` for it.

### 3.6 AIME and scientific execution

The preferred data path is:

`AssetRef → leased DICOM path → AIME privacy/intake → DICOM read/decode → QC + acquisition/scanner characterization → pathway adapter → typed IntegrationRuntime ports`

This preserves the existing file-oriented DICOM reader while ensuring that only one needed source member is materialized locally at a time. AIME should receive a controlled, temporary, file-backed asset; a large streaming rewrite of the DICOM parser is not necessary unless benchmarks show that the temporary member-file boundary is a bottleneck.

Scientific pathway boundaries remain:

- **AIME / QC / scanner-physics:** admissibility, metadata, decoded representation and technical characterization.
- **ROI:** anatomical candidates; not adjudicated truth.
- **BCQE / FCM:** exploratory density/tissue composition; unsupervised memberships are not reference labels.
- **NVCE / MLLE:** descriptive/physical features with units, calibration and uncertainty provenance.
- **Detection:** only with task-compatible, spatially valid and sufficiently adjudicated annotations.
- **Evaluation:** only with a frozen reference standard and split/evidence requirements.
- **Malignancy:** remains blocked; no pathology model or malignancy edge should be activated by importing the Lab pathology classes.

The currently declared 33-edge graph stays authoritative. PR #28's description reports 30 non-malignancy edges with runtime conformance and three Malignancy edges blocked by policy; those edges must not be redefined by the Lab package.

### 3.7 Provider-backed DataLoader and training

The training loader must work from a metadata/index manifest, not a directory containing the full cohort.

Proposed map-style sample resolution:

`sample_id → patient_group/split check → AssetRef → cache lease → DICOM decode → deterministic transforms → tensor → collate/batch → lease release`

Operational constraints:
- the Dataset object holds metadata and stable references, not image bytes;
- patient grouping and split are frozen before training and before any augmentation;
- each batch has a bounded byte footprint, not only a bounded item count;
- prefetch queue and worker count are constrained by RAM, disk cache and network budget;
- deterministic transforms may be cached under a key derived from source SHA-256 + transform pipeline/version + relevant configuration;
- stochastic augmentation remains per training step;
- a cache lease is held until no file-backed reader requires the raw member; then the DICOM asset is evictable;
- repeated epochs reuse hot cache entries while permitted, avoiding needless re-downloads;
- download/decompression concurrency is capped and independent from model batch size;
- failures are classified as retryable transport, permanent integrity, source/schema, DICOM, or task-compatibility failures.

MONAI may supply transforms, datasets or training engine utilities behind existing ports; its cache primitives are useful reference implementations, not a reason to cache all source images. The DataLoader itself must integrate with OncoPrecision's leases and evidence context.

### 3.8 Job scheduling and campaign automation

Do not conflate:
- the **scientific module graph** (which module produces which typed port), and
- the **campaign/job lifecycle** (which task is queued, running, checkpointed, retried, failed or complete).

Use the existing `IntegrationRuntime` for module/port execution and the existing local supervisor/queue for durable job lifecycle. The queue should store idempotency key, task ID, experiment/run ID, dependency state, attempt count, lease/heartbeat, cancellation state and output artifact hashes.

A campaign must be restartable after interruption. A retry may repeat a deterministic stage only if it has the same inputs and contract versions; it must not create duplicate or conflicting artifacts. Use content hashes and atomic output writes. Keep the number of schedulers to one.

### 3.9 Experiment, evaluation and automated training governance

Automation should be capable of generating and executing local research campaigns, but it must not silently promote a candidate model into an authoritative baseline or clinical workflow.

Required cycle:
1. Build a campaign from an approved task-dataset compatibility decision and frozen protocol.
2. Generate patient-level split and split audit, or reuse a source-published split only where appropriate and verified.
3. Run preprocessing/feature extraction/training with exact input, configuration, code and environment provenance.
4. Record all attempts, checkpoints, model artifacts, training curves and errors.
5. Select a candidate only by the preregistered selection metric and direction.
6. Calibrate on a designated calibration/model-optimization set; never tune calibration against a sealed test set.
7. Run internal testing on the frozen internal test partition.
8. Run external testing against independent datasets/sites/vendors when task semantics permit.
9. Produce a report with uncertainty, subgroup/vendor/site performance, calibration and known limitations.
10. Require explicit human review for baseline promotion. Any future clinical use needs a separate institutional/regulatory/clinical pathway.

Patient-level grouping is mandatory when multiple images/studies belong to one patient. CLAIM 2024 explicitly asks for partitioning and recommends describing internal and external testing separately [11]. The original CLAIM guide says sets of medical images generally should be disjoint at the patient level or higher [20].

Mammo-MX BI-RADS and density labels must not be treated as lesion histopathology. Unknown label scope stays unknown; absent annotations are not negatives; source reader labels are not automatically expert-adjudicated reference standards.

### 3.10 Observability and resilience

Track operational metrics separately from scientific metrics.

**Data/transport:** archive probe outcomes, Range status, byte counts, ETag drift, central-directory size/hash, member CRC/size, DICOM parse/decode failures, cache hit ratio, lease age, eviction, retries, download/decompression latency.

**Runtime:** stage duration, queue depth, attempt count, worker utilization, RAM/GPU use, batch wait time, throughput, disk pressure, checkpoint restore and recovery outcomes.

**Scientific:** cohort inclusion/exclusion counts, missingness, source/scanner/site distributions, QC distributions, pixel representation attributes, annotation completeness, label prevalence, split leakage checks, feature drift, model metrics and calibration.

Failure handling should degrade safely:
- range/provider failure blocks only the affected source-dependent task; it never falls back to full archive download;
- missing identity evidence blocks patient-split-dependent training;
- unsupported acquisition class blocks the affected characterization pathway;
- unknown scale blocks physical-unit claims;
- uncertain/out-of-distribution model input produces an abstention or research warning, not a confident diagnosis;
- a failed external test blocks a generalization claim.

---

## 4. Data model recommendation

The literature supports common data models, but the Lab field-level reconciliation found that many proposed entities overlap current canonical owners.

Use a **small stable canonical core + source-specific extension contracts + task-specific evidence**:

- Dataset/release identity and governance remain in AIME/DatasetRecord/DataCatalog.
- DICOM acquisition and pixel representation stay with the existing DICOM/AIME metadata projection.
- Patient/study identity stays pseudonymized through the AIME HMAC hierarchy unless longitudinal identity is independently verified.
- Source-specific image/annotation/label rows are translated by dedicated adapters.
- Breast/anatomy records, label assertions and pathology linkage can be added only where a concrete gap and source evidence justify them.
- Evidence is linked to exact release and contract/check version; source profile assertions never count as observed verification.

Do not import Lab's verbatim source IDs into durable persisted entities. Raw identifiers/member names that may be linkable remain inside the controlled local resolution boundary; durable records use pseudonymous references and protected key-version metadata. HMAC stability does not prove biological identity or longitudinal linkage.

---

## 5. Technology choices

| Concern | Use now | Do not add now | Future condition for reconsideration |
|---|---|---|---|
| Local data/catalog metadata | Existing Python + SQLite | PostgreSQL cluster | Multiple concurrent sites/researchers and measured write/contention needs |
| Original image source | DICOM files behind source providers | Convert original source cohort to custom format | Keep DICOM as source of record |
| Public Mammo-MX transport | New HTTP Range ZIP member provider | Full archive mirror, local `--all-cohorts` acquisition, cloud bucket | If the source lacks reliable Range support, block the no-mirror workflow and negotiate/find a supported distribution |
| Institutional imaging | DICOMweb QIDO/WADO adapter | Reimplement DICOMweb inside the ZIP provider | Hospital PACS/VNA with DICOMweb endpoint |
| Raw cache | PR #29 bounded SHA-256 cache + leases | Lab's unleased cache | Use measured disk/network constraints |
| Durable derived assets | PR #29 artifact archive + Experiment Registry | Ad hoc output folders without manifest | Extend retention classes when evidence/artifact classes demand it |
| Image ML primitives | PyTorch; selective MONAI; nnU-Net benchmark | Rewrite all pipelines around one framework | Measured model/inference bottleneck or need for a new task |
| Scientific orchestration | Existing IntegrationRuntime | A second DAG runtime | Export to Snakemake/Nextflow only for HPC portability or independent workflow replication |
| Experiment tracking | Existing Experiment Registry | A parallel MLflow registry | Optional interoperability exporter if partners require it |
| Clinical records | DICOM only for current image task | Premature FHIR/OMOP implementation | Add FHIR/OMOP mapping only when governed clinical longitudinal data enter scope |
| Cloud/distributed | None required for current run | Kubernetes, Kafka, Ray, cloud-first services | Measured multi-node throughput, multi-site governance or institutional hosting requirement |
| Derived chunked arrays | Existing durable artifact formats; benchmark first | Mandatory OME-Zarr conversion | If multi-scale/patched data access shows a measurable need |

---

## 6. Integration with the current repository

The remote GitHub status was rechecked while preparing this architecture document:

- `main` remains at `2022c035b865a4294c91faf1c0652dca20abf57f`.
- PR #28 is open and unmerged. Its description reports 30 non-malignancy runtime-conformance edges and three Malignancy edges blocked.
- PR #29 is open and unmerged, stacked on PR #28. It proposes the stronger bounded SHA-256/LRU cache, active leases, retention policies and immutable feature/checkpoint archive. Critically, its Mammo-MX cohort loader still requires a local `data_root`; it does not remove the full-source-mirror dependency.
- PR #43 is open and unmerged, based on main. It corrects the local-mirror runbook and documents that the Mammo-MX Zenodo Range provider, streamed AIME path and provider-backed DataLoader do not yet exist in main.
- The Lab package remains staged as a reference proposal and its dataset adapters were reported as schema assumptions/synthetic-only, not validated against real releases.

Therefore the correct dependency order is:

1. Complete the canonical contract/ownership reconciliation (documented separately in `LAB_CANONICAL_RECONCILIATION_MATRIX.md`).
2. Integrate PR #28's approved runtime graph after exact-head CI/review.
3. Integrate PR #29's bounded cache/archive against the approved runtime lineage; remove the remaining local `data_root` assumptions only through an explicit provider-backed loader change.
4. Preserve PR #43's ADR-0042 status correction and streaming constraints.
5. Implement a separate Mammo-MX Zenodo Range provider and ZIP member index.
6. Feed one leased DICOM member into existing AIME/DICOM/QC rather than rewriting the whole intake subsystem.
7. Replace Mammo-MX cohort `source_paths` resolution with the provider-backed AssetRef resolver.
8. Add DataLoader integration and run the complete synthetic remote-member → AIME → batch → durable artifact → release-lease test.
9. Run source-specific audit and an authorized, limited real-data pilot only after all gates pass.

Do not merge PRs solely because their branch descriptions report successful tests on an earlier head. Exact current-head CI, parent-branch review and integration review must pass.

---

## 7. Synthetic and real-data acceptance matrix

### 7.1 Provider and ZIP correctness
- Range probe accepts only an exact 206 response and matching Content-Range/total length.
- 200/full-body, 416, malformed ranges, unexpected redirects, ETag/length drift, short body and transfer encoding mismatch fail closed.
- ZIP EOCD and ZIP64 EOCD/locator parsing works with mocked archives.
- Central-directory size and number-of-entry caps prevent memory exhaustion.
- Local-header fields reconcile with central-directory metadata.
- Encrypted, multi-disk, unsupported compression, path traversal and duplicate-name archives fail closed.
- ZIP CRC, decompressed size, configured maximum size and SHA-256 are verified.
- Corrupt central directory, truncated member, decompression bomb and archive replacement tests pass.

### 7.2 Cache and lease correctness
- Hard byte ceiling never exceeded, including simultaneous downloads.
- A leased asset cannot be evicted.
- Duplicate concurrent requests share one fetch or safely reconcile to the same content-addressed object.
- Process termination leaves no published partial file.
- Expired leases and stale `.part` files are reconciled after restart.
- Retention policy and all storage bytes are reported.
- Artifact write without required provenance leaves no orphan artifact.
- Checkpoint restore validates expected experiment/run, size and SHA-256.

### 7.3 Scientific correctness
- Patient identifiers and aliases are not leaked to durable manifests/logs/Git.
- Patient identity uncertainty blocks unsafe split creation.
- Every patient and all associated images remain in a single split.
- No annotation is converted to a negative merely because no box exists.
- BI-RADS, density, lesion class and histopathology are distinct.
- Geometry bounds and coordinate frame are validated before spatial training.
- Unknown pixel spacing never produces physical measurements.
- QC/scanner/acquisition outputs bind to source image hash and exact protocol/version.
- Every result points to an immutable input/split/config/code/engine manifest.

### 7.4 Reproducibility and resource benchmarks
- Same source member and contract versions produce stable asset hashes.
- Same manifest, protocol, code, environment and seeds reproduce deterministic outputs within explicitly defined numerical tolerances.
- Compare local mirror versus remote member streaming on the same synthetic cohort.
- Measure bytes transferred, requests per sample, central-directory index cost, cache hit ratio, p50/p95 fetch/decode latency, samples/sec, GPU idle time and disk high-water mark.
- Benchmark at several cache limits and worker/prefetch settings; choose defaults from results rather than assumption.
- Validate multi-epoch reuse without creating a persistent full cohort.
- Kill/restart jobs during range fetch, decompression, AIME, feature extraction and checkpoint writing.

**Synthetic tests validate software contracts and failure handling. They do not establish real-data source conformance, scientific validity or clinical performance.**

---

## 8. Phased implementation plan

| Phase | Increment | Definition of done |
|---|---|---|
| R0 | Repository and branch reconciliation | Local inventory, clean/dirty baseline, exact-head test baseline and dependency map |
| R1 | Provider contracts | AssetRef, provider capabilities, exact release binding and source-specific resolver tests |
| R2 | Zenodo archive range index | ZIP/ZIP64 index parser; capability probe; redirect/ETag/Content-Range rules; mock-server tests |
| R3 | Bounded leased asset path | PR #29 cache/archive integrated; one-member range retrieval and atomic extraction |
| R4 | AIME vertical slice | Remote member → existing DICOM/AIME/privacy/QC/scanner path → durable metadata/evidence → lease release |
| R5 | Mammo-MX cohort loader | Metadata-backed patient-level Dataset and byte-bounded DataLoader; no local mirror requirement |
| R6 | Experiment and training automation | Idempotent campaign jobs, frozen protocols, resumable checkpoints, separate calibration/internal/external testing |
| R7 | Scientific baselines | Task-compatible ROI/BCQE/FCM/NVCE/MLLE/detection baselines, with uncertainty and domain-specific evaluation |
| R8 | Multi-source extension | Validate VinDr, CBIS-DDSM, INbreast and any new dataset against exact release/task schemas; CMMD only after evidence |
| R9 | Institutional edge | On-prem node, PACS/DICOMweb adapter, governed clinical context integration and federated/hybrid research collaboration |

Do not start R4/R5 before R1–R3 are tested. Do not start model campaigns that require patient grouping before identity and split evidence pass. Malignancy remains out of scope until its own pathology/reference-standard and governance criteria are independently met.

---

## 9. Non-goals and explicit prohibitions

- No full 74.6 GB source mirror for the target workflow.
- No implicit fallback from HTTP Range to full archive download.
- No second canonical dataset catalog, compatibility engine, AIME, workflow DAG, cache or experiment registry.
- No raw patient identifier persistence.
- No inferred patient identity from study IDs or filename similarity without source evidence.
- No fabricated pathology association or malignancy label.
- No image-level random split when the patient is the unit of independence.
- No clinical decision, autonomous model update or deployment promotion from synthetic tests.
- No automatic checkpoint selection outside frozen experiment policy.
- No Cloudflare/R2, Kubernetes, Kafka or distributed cluster requirement for the present local runtime.

---

## 10. Key unresolved technical risks

1. **Zenodo Range capability:** not verified against all thirteen current archive download endpoints. Must be tested with redirects and a real one-byte request before implementation is treated as feasible.
2. **Whole archive checksum:** selective retrieval cannot verify the published whole-archive MD5 without reading all archive bytes. Need to accept per-member verification limitations or obtain a publisher-provided cryptographic per-member manifest.
3. **ZIP variation:** exact compression methods, Zip64 layouts, central-directory sizes, file naming and entry duplication must be measured from actual archives.
4. **Member naming / patient identifiers:** archive names may expose dataset-specific patient codes; keep the member index inside the protected local boundary and pseudonymize persisted patient references.
5. **Throughput:** remote per-image range access may bottleneck multi-epoch training. A bounded cache and deterministic derived-cache strategy must be benchmarked.
6. **Patient linkage:** HMAC gives stable pseudonyms, not evidence that source IDs represent the same biological patient longitudinally.
7. **Task semantics:** BI-RADS and density rows do not automatically constitute lesion-level histopathology or adjudicated detection reference standards.
8. **Cross-domain testing:** Mammo-MX alone cannot establish multi-vendor, multi-center generalization.

---

## 11. References

1. Kondylakis H, et al. **Data infrastructures for AI in medical imaging: a report on the experiences of five EU projects.** European Radiology Experimental. 2023;7:20. https://doi.org/10.1186/s41747-023-00336-x
2. Vahdati S, et al. **A Guideline for Open-Source Tools to Make Medical Imaging Data Ready for Artificial Intelligence Applications: A SIIM Survey.** Journal of Imaging Informatics in Medicine. 2024. https://doi.org/10.1007/s10278-024-01083-0
3. Cardoso MJ, et al. **MONAI: An open-source framework for deep learning in healthcare.** arXiv:2211.02701. 2022. https://arxiv.org/abs/2211.02701
4. Isensee F, et al. **nnU-Net: a self-configuring method for deep learning-based biomedical image segmentation.** Nature Methods. 2021;18:203–211. https://doi.org/10.1038/s41592-020-01008-z
5. Mannion DJ, et al. **Orchestrating neuroimaging data processing using the Snakemake workflow manager.** Brain Structure and Function. 2026. https://doi.org/10.1007/s00429-026-03189-3
6. **A roadmap to implementing machine learning in healthcare: from concept to practice.** Frontiers in Digital Health. 2025. https://doi.org/10.3389/fdgth.2025.1462751
7. Khattak FK, et al. **MLHOps: Machine Learning Health Operations.** IEEE Access. 2025;13:20374–20412. https://doi.org/10.1109/ACCESS.2024.3521279
8. **Resilience-aware MLOps for AI-based medical diagnostic system.** Frontiers in Public Health. 2024. https://doi.org/10.3389/fpubh.2024.1342937
9. Garrucho L, et al. **Domain generalization in deep learning based mass detection in mammography: A large-scale multi-center study.** Artificial Intelligence in Medicine. 2022;132:102386. https://doi.org/10.1016/j.artmed.2022.102386
10. Kim YJ, Seo JW, Kim YJ, Kim KG. **Domain shift-aware evaluation of deep learning and radiomics-based machine learning in multi-vendor mammography.** Computer Methods and Programs in Biomedicine. Online publication 11 Nov 2026; issue date 1 Feb 2027. https://pubmed.ncbi.nlm.nih.gov/43033788/
11. Tejani AS, et al. **Checklist for Artificial Intelligence in Medical Imaging (CLAIM): 2024 Update.** Radiology: Artificial Intelligence. 2024. https://doi.org/10.1148/ryai.240300
12. Genereaux BW, et al. **DICOMweb: Background and Application of the Web Standard for Medical Imaging.** Journal of Digital Imaging. 2018;31:321–326. https://doi.org/10.1007/s10278-018-0073-z
13. DICOM Standards Committee. **DICOM PS3.18 2026e — Web Services.** https://dicom.nema.org/medical/dicom/current/output/pdf/part18.pdf
14. Moore J, et al. **OME-NGFF: a next-generation file format for expanding bioimaging data-access strategies.** Nature Methods. 2021. https://doi.org/10.1038/s41592-021-01326-w
15. Padierna LC, et al. **Mammo-MX dataset: An X-ray mammography dataset for computer-aided diagnosis of breast cancer.** Zenodo record 17740027, version 1.0.0. Published 27 Nov 2025. https://doi.org/10.5281/zenodo.17740027
16. Fielding R, et al. **RFC 9110: HTTP Semantics.** IETF. 2022, Sections 13–14. https://www.rfc-editor.org/rfc/rfc9110.html
17. MDN Web Docs. **HTTP range requests.** Updated 28 Jul 2026. https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/Range_requests
18. Python Software Foundation. **`zipfile` — Work with ZIP archives.** Python 3.15 documentation. https://docs.python.org/3/library/zipfile.html
19. PKWARE. **APPNOTE — .ZIP File Format Specification.** https://pkware.cachefly.net/webdocs/casestudies/APPNOTE.TXT
20. Mongan J, et al. **Checklist for Artificial Intelligence in Medical Imaging (CLAIM): A Guide for Authors and Reviewers.** Radiology: Artificial Intelligence. 2020. https://doi.org/10.1148/ryai.2020200029

---

## 12. Review status

This is an evidence-based architecture proposal tied to the current repository state, not a code implementation report.

- Documentation branch only.
- No production source code changed.
- No PR merged and no change to `main`.
- No Mammo-MX archive was downloaded.
- No live Range capability test has been performed.
- No real-data streaming or training run has been executed.
- The local Phase-0 inventory and main regression baseline remain pending.

The architecture should be accepted only after the Range feasibility gate, local repository inventory, exact-head CI and synthetic end-to-end data-plane tests are complete.
