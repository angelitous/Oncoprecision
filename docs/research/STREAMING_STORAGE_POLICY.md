# OncoPrecision — streaming and storage policy

**Status:** implemented local software components on the PR #29 feature branch; not merged to `main`.  
**Intended use:** retrospective research and engineering only.  
**Primary decision:** local raw-image storage follows a configured bounded working cache and retained-artifact policy, not the full byte size of every registered source dataset.

## 1. Storage domains are independent

| Domain | What is retained | Retention rule |
|---|---|---|
| Source DICOM originals | Remain with the authorized provider/institution unless separately approved for archival retention | No complete local mirror is required |
| Source references | Dataset/release/asset keys, permitted source locator, source SHA-256, rights/access evidence references, non-identifying metadata | Persistent catalog |
| Raw DICOM working copies | Exact requested image bytes only | Hard-capped content-addressed LRU cache; active leases protected |
| Governance and labels | Dataset records, annotation/label references, task eligibility and patient split evidence | Governed metadata, subject to licence and privacy controls |
| Reusable features | Derived arrays keyed to source and transform/model/configuration provenance | Optional archive class `REUSABLE_FEATURE`; no cross-pathway quota/policy yet |
| Run evidence | Result JSON, metrics, QC reports, run manifests and provenance | Durable run-artifact store |
| Selected model weights | Validation-selected checkpoint and immutable provenance | `SELECTED_CHECKPOINT` in the local archive |
| Software and logs | Source, environments, diagnostics | Separate software/log retention; not included in the raw-image cache limit |

The pointer catalog stores references, not DICOM PixelData. Patient identifiers, original UIDs, crosswalk keys, secrets, DUA source documents and weights are not committed to Git. The Mammo-MX cohort runner currently resolves source DICOM paths from its admitted local data_root; its bounded cache is a second working copy and does not delete or replace those originals. The optional source_data_root path in storage-report measures that source volume separately.

## 2. Bounded source-image cache

`BoundedAssetCache` uses SHA-256 content addressing and deduplicates identical bytes. Its hard byte limit is configured independently from the metadata catalog and result-artifact limits. LRU eviction may remove only unleased cache objects. A processing lease protects an input until processing and durable result persistence finish.

`AutonomousImageWorker` now exposes two explicit policies:

- `RETAIN_UNTIL_PRESSURE` — default. Reuse recently verified inputs across repeated passes, stages or epochs when the working set fits. Objects leave through LRU or disk-pressure cleanup, never while leased.
- `EVICT_AFTER_USE` — opt-in mode for workloads where retaining the image is less valuable than minimizing the working set.

The worker checks free-space reserve and run-artifact budget before claiming a job. When the configured free-space floor is crossed it can evict only eligible unleased raw-image cache objects. If capacity is still inadequate, execution pauses. The queue, metadata catalogs, source originals, run artifacts and separate artifact archive are not raw-cache cleanup targets.

## 3. Integrity, retrieval and observability

A cache hit verifies the stored byte size and SHA-256 before leasing. A cache miss is resolved only by the configured source adapter after its access/governance checks; the returned image is checked against the expected source hash before publication. Missing or corrupt cache copies may be invalidated and re-fetched. A source/release/access mismatch fails closed.

Persistent cache counters record cache hits/misses, provider bytes downloaded after selective retrieval, bytes evicted and eviction count. These counters permit measurement of re-fetch costs across epochs. They do not yet constitute a real-dataset performance benchmark. A future pilot must measure hit ratio, transferred bytes, evictions, throughput and wall time for working sets both smaller and larger than the cache.

## 4. Durable artifacts and checkpoint rehydration

`LocalArtifactArchive` stores immutable objects outside the repository and references them through a local SQLite catalog. Each artifact record binds an immutable artifact ID and SHA-256 object reference; experiment ID and run ID; artifact kind and media type; retention class; and a strict, path-free metadata allowlist.

Retention classes are `REGENERABLE_INTERMEDIATE`, `REUSABLE_FEATURE`, `DURABLE` and `SELECTED_CHECKPOINT`. Selected checkpoints require a model version, checkpoint role, epoch, selection metric/direction and selection reason. Restore verifies the object hash/size and expected experiment/run binding before writing a file atomically.

CLI operations:

```powershell
oncoprecision-streaming storage-report --config .\\autonomous-worker.config.json
oncoprecision-streaming archive-checkpoint --config .\\autonomous-worker.config.json --checkpoint .\\best-model.pt --selection-metadata .\\checkpoint-selection.json
oncoprecision-streaming artifact-restore --config .\\autonomous-worker.config.json --artifact-id artifact-sha256:<id> --destination D:\\OncoPrecisionRestore\\best-model.pt --expected-run-id <run-id>
```

The selection metadata file must contain only non-identifying, approved provenance values, including `checkpoint_role`, `epoch`, `selection_metric`, `selection_direction` (`MAXIMIZE` or `MINIMIZE`) and `selection_reason`. The storage operation preserves the selection claim supplied by the trainer/operator; it does not decide which checkpoint is scientifically best.

The archive currently does not automatically receive checkpoints from every model trainer. A validation-selected checkpoint must be passed explicitly to `archive-checkpoint`. No archive deletion/garbage-collection command is provided in this increment.

## 5. Storage accounting

`storage-report` measures configured paths separately: source-pointer catalog, optional local source originals, Experiment Registry, worker queue, governance attestations, cache index, raw-image cache bytes, durable run artifacts, optional feature cache, software/logs, backup/recovery and artifact-object store/catalog. SQLite WAL/SHM sidecars are included. The result is explicitly scoped to configured paths and is **not** a total system-disk census. It must not be reported as complete total local usage unless all relevant volumes, software, logs and other stores are configured and included.

The raw-image cache ceiling is not the total application-storage budget. The 50.7 GB → 2 GB comparison applies only where authoritative images remain remote or on a separate mounted source volume and OncoPrecision does not maintain a full local mirror; it is not an estimate of savings when the source originals already reside on the same working disk. A 50.7 GB source collection compared with a 2 GB raw-image cache is a hypothetical comparison:

\[
1-\frac{2}{50.7}\approx 96.1\%
\]

This describes the reduction in local raw-image copies relative to a full 50.7 GB raw-image mirror. It is not measured consumption, does not include features/results/checkpoints/software, and does not prove that a 2 GB cache is sufficient for a particular training workload.

## 6. Research-space implications

Use logically separated, encrypted storage locations for raw-image cache (high-I/O, capacity-capped and disposable); pointer/governance/experiment metadata; durable run artifacts and selected checkpoints; and backup/recovery copies.

The cache may be on a fast local SSD/NVMe volume, while durable artifacts may use a separately controlled volume. Actual volume size, RAID/backup topology, power, UPS and HVAC must be based on site inventory and measured workloads; this document does not specify a physical purchase or claim a site is commissioned. A backup is valid only after restore testing.

## 7. Remaining acceptance gates

Before claiming complete dataset-size-independent storage:
- execute an authorized cohort whose raw bytes exceed the cache ceiling without building a full local raw-image mirror;
- verify source re-fetch and authorization/hash failure behavior with real, permitted source access;
- benchmark multiple epochs with working sets both below and above cache capacity;
- measure category-wise disk use on the target workstation, including all data/metadata/feature/artifact/log volumes;
- automate checkpoint registration from each supported trainer and bind it to its frozen validation selection receipt;
- define quotas, backup/restore objectives, and audited pruning for unreferenced regenerable intermediates;
- independently validate storage confidentiality, access controls, durability and recovery.

Synthetic tests do not establish real-dataset storage savings, model performance, clinical validity, physical-facility readiness or institutional approval.


## 8. Integration with the Mammo-MX cohort feature loader

The Mammo-MX patient-balanced feature loader accepts the same cache policy. Its default RETAIN_UNTIL_PRESSURE keeps verified source copies in the bounded SHA-256 cache after the training-feature extraction pass, so the later train/validation image-summary pass can reuse the same bytes. EVICT_AFTER_USE restores per-image cleanup. The run manifest records the chosen policy.

This path consumes Mammo-MX source DICOMs already present in its governed local source volume; the cache is a reusable working copy, not a remote source mirror. Therefore this integration tests repeated local cache use but does not itself prove dataset-size-independent remote cohort training. The VinDr remote adapter remains selective per image, while VinDr patient-level cohort training remains blocked until longitudinal patient grouping and governance evidence are verified.
