# ADR-0039 — Dataset-size-independent storage and artifact rehydration

- **Status:** ACCEPTED; local cache reuse, accounting, and checkpoint archive implementation added on PR #29 (unmerged at this revision). Cross-pathway and real-cohort acceptance remain PARTIAL.
- **Date:** 2026-12-15.
- **Applies to:** Data Intelligence, Streaming Assets, AIME, pathway runners, Experiment Intelligence, artifact storage and local execution.
- **Related:** ADR-0024, ADR-0025, ADR-0026, ADR-0028, ADR-0030; `docs/research/STREAMING_ASSET_LIFECYCLE.md`.

## Context

OncoPrecision must be able to work with datasets larger than the local disk budget without requiring a permanent local copy of every source DICOM. The local storage requirement for raw source images should be controlled by an explicit cache budget and active working set, not by the total byte size of every dataset registered in the platform.

A previous planning example compared a 50.7 GB source collection with a 2 GB raw-image cache. If the full 50.7 GB were otherwise stored locally, a 2 GB cache would reduce the local raw-image footprint by approximately 96.1%. These are illustrative values, not a measured OncoPrecision benchmark, and the percentage does not describe total application storage.

The streaming primitives from the earlier PR #21 / #22 work are now carried into the PR #28 integration line: persistent pointer catalog, selective one-image retrieval, SHA-256 content-addressed cache, hard byte ceiling, LRU eviction, leases, corruption recovery, durable result callback and disk guardian. PR #29 extends this with retain-until-pressure worker policy, cache transfer/eviction counters, configured-path storage accounting and a local immutable artifact archive for reusable features and selected checkpoints. The entire chain remains unmerged into `main`; tests are synthetic, not real-dataset evidence.

## Decision

Adopt a dataset-size-independent storage model with separate policies for source references, temporary raw-image bytes, reusable derived data, experiment evidence and model artifacts.

### 1. Source data and references

- The dataset provider or institution remains the authoritative source of raw DICOM bytes unless an explicitly approved archival copy is created.
- OncoPrecision retains stable dataset/version/asset references, canonical source locators where permitted, source SHA-256/checksum, non-identifying metadata, split/annotation references, provenance and authorization evidence references.
- The pointer catalog must not store DICOM PixelData. Direct identifiers, patient crosswalks, secrets, DUA documents and patient-bearing source files must remain outside Git and outside non-approved metadata stores. The Mammo-MX cohort runner currently reads from an admitted local data_root; its bounded cache is a second working copy and does not eliminate or replace the original source DICOM files.
- A catalog reference is not a guarantee that the provider will retain the source object indefinitely. Re-fetch must fail closed if the source is unavailable, authorization is no longer valid, the dataset release changed, or the returned bytes do not match the expected source identity/hash.

### 2. Temporary raw-image cache

- Raw DICOM copies are retrieved only when an authorized pathway requests them.
- The cache is content-addressed by SHA-256, deduplicated, configurable by a hard byte ceiling and protected by leases while processing is active.
- LRU eviction may remove only eligible, unleased cache objects. It must never remove source originals, queue/registry state, registered experiment evidence, durable metrics, selected checkpoints or model artifacts.
- A cache miss may re-fetch the exact source asset only after the rights/access check and source-integrity verification.
- A processing run must durably persist its output and receive a valid artifact receipt before the input cache copy becomes eligible for eviction.
- Cache size, free-space reserve, run-artifact budget and dataset working-set size are separate controls. The 2 GB example is a raw-image cache ceiling, not a cap on total local storage.

### 3. Metadata, labels and annotations

- Keep non-identifying dataset/version metadata, source audit decisions, annotation references, task eligibility, split manifests and provenance in governed metadata stores.
- Retain only fields permitted by the source license/DUA and local governance policy. Patient-linkage keys and identity crosswalks remain in an approved identity boundary, not in the general asset catalog.
- Every annotation/label object remains tied to its exact source release, image/study key, coordinate convention, semantic meaning and review evidence. Missing labels remain UNKNOWN, never inferred as negative.

### 4. Derived features and intermediate representations

- Distinguish durable scientific outputs from regenerable performance caches.
- A reusable feature object must be keyed by source SHA-256 plus pathway/transform version, parameters, model/checkpoint hash, geometry and relevant runtime/configuration identity.
- Features that are expensive and repeatedly reused may be retained under an explicit quota and provenance record. Disposable intermediates may be evicted only when they are regenerable and are not referenced by an active or completed result contract.
- The platform must not treat every intermediate feature array as a permanent artifact, nor silently delete a feature required to reproduce a registered result.

### 5. Metrics, reports, checkpoints and model weights

- Experiment manifests, protocol/split receipts, QC reports, evaluation metrics, result reports, provenance records and selected model checkpoints are durable experiment artifacts governed by the existing Experiment Registry.
- Raw-image cache cleanup must not target those durable artifacts.
- The best/selected checkpoint and any model weight needed to reproduce a registered result must remain addressable by immutable artifact ID and SHA-256.
- Intermediate checkpoints may be pruned only under an explicit, versioned retention policy that proves they are not referenced by an active run, final result, deployment or reproducibility record.
- If durable artifacts are moved to another approved storage tier, preserve a stable artifact ID, content hash, size, media type, experiment/run link, storage locator/version and access policy. Restore must verify the hash before use.
- PR #29 adds a local content-addressed artifact archive with a SQLite metadata index and hash-verified restore bound to experiment/run identifiers. It is local-only and does not replace the Experiment Registry. Remote/tiered storage, backup replication and WORM semantics remain future work; an Experiment Registry reference by itself is not an archive.

### 6. Multi-epoch training and cache behaviour

A bounded cache does not automatically make repeated training efficient. If the active working set is larger than the cache, an LRU cache can repeatedly download the same images across epochs. Before scaling a pathway, measure cache hit/miss ratio, bytes fetched, re-fetch count, eviction count, effective throughput and per-epoch wall time.

The pathway must select and document a strategy appropriate to its access pattern: retain a reusable working set when it fits, use deterministic ordering/prefetch where beneficial, or accept streaming re-fetch cost when the storage budget is more important. No performance benefit or training-time reduction is assumed without measurement.

## Storage model

Total local storage is not equal to the raw-image cache ceiling. Track at least these independent quantities:

`local_total = pointer_catalog + raw_image_cache + governed_metadata_and_labels + reusable_feature_cache + durable_run_artifacts + checkpoints_and_weights + software_and_logs`

The raw-image cache must satisfy its configured hard ceiling. The other terms need their own quotas, locations and retention/backup policies. Report them separately so the operator can understand what consumes disk.

## Required acceptance criteria before claiming full implementation

1. A dataset whose raw bytes exceed the configured local cache budget can be processed without creating a complete local raw-image mirror.
2. The catalog persists stable references and hashes, not PixelData.
3. Cache byte ceiling is never exceeded; SHA-256 integrity, deduplication, LRU, active leases, restart reconciliation and safe re-fetch are tested.
4. Active processing cannot lose its leased input; cache cleanup cannot remove a durable result, registered artifact, selected checkpoint or registry/queue state.
5. Re-fetch after eviction returns the exact expected source bytes or fails closed on source/hash/authorization drift.
6. Multi-epoch tests measure cache churn, hits, misses, transferred bytes and throughput for working sets both below and above the cache budget.
7. Durable metrics, experiment receipts and selected checkpoints remain addressable after raw-image cache cleanup.
8. If an artifact is relocated to another approved storage tier, restore verifies its content hash and original experiment/run binding.
9. A real authorized pilot records measured disk use by category. Any claimed savings percentage must state its baseline and scope (raw DICOM copies versus total platform footprint).
10. All retention/deletion operations are auditable, dry-run by default where destructive, and fail closed for active or referenced artifacts.

## Current status and implementation gaps

| Capability | Current status in PR #29 branch |
|---|---|
| Persistent asset pointer catalog without DICOM PixelData | Implemented; synthetic tests |
| Selective authorized retrieval and SHA-256 source verification | Implemented for the existing PhysioNet/VinDr adapter; no real source retrieval verified |
| Hard-capped SHA-256 cache, deduplication, LRU and processing leases | Implemented; synthetic tests |
| Cache hit/miss, provider bytes downloaded, evicted bytes and eviction counters | Implemented as persistent local cache metrics; synthetic tests |
| Worker and Mammo-MX cohort-loader retention | Configurable; default `RETAIN_UNTIL_PRESSURE`, optional `EVICT_AFTER_USE`; synthetic second-pass cohort-summary reuse and two-request cache tests |
| Disk guard and raw-cache-only cleanup | Implemented; durable run artifacts and separate archive are not cleanup targets |
| Configured-path storage report | Implemented for catalog, governance files, optional local source originals, cache index/raw bytes, queue, Experiment Registry, run artifacts, optional feature/log/backup roots and archive paths; it is not a full system-disk census |
| Local immutable artifact archive | Implemented; SHA-256 content-addressed objects and SQLite artifact catalog; local-only |
| Selected checkpoint archive/restore | Implemented through CLI/API; selection evidence and experiment/run binding are enforced before object bytes are written; synthetic tests |
| Reusable feature retention class | Archive supports version/hash metadata and `REUSABLE_FEATURE`; no cross-pathway automated feature-store cache policy yet |
| Automatic trainer-to-archive checkpoint promotion | Not yet wired into every trainer; caller explicitly archives the validation-selected checkpoint |
| VinDr patient-grouped cohort training | Still blocked until verified longitudinal patient grouping/linkage evidence is available; selective streaming adapter does not remove this scientific/governance gate |
| Independent quotas for all artifact and feature classes | Not implemented; cache ceiling and run-artifact budget are separate, archive volume quota remains a deployment setting |
| Intermediate checkpoint pruning and archive garbage collection | Not implemented; archive intentionally exposes no destructive delete path |
| Remote/tiered archive, backup replication and WORM storage | Not connected |
| Multi-epoch cache-efficiency benchmark on a real dataset | Not performed; synthetic tests confirm reuse across a second pass and a cohort summary pass, but no real epoch throughput is measured |
| Real-dataset storage-savings measurement | Not performed |

These items describe the unmerged PR #29 feature branch. The authoritative default branch `main` must not be described as containing these capabilities until the integration chain is merged and verified there.

## Consequences

- Local storage can be sized around a cache budget and retained-artifact policy rather than the raw size of every registered dataset.
- Re-fetch trades disk use for network traffic, provider availability and training time; those costs must be measured.
- Durable experiment outputs and selected weights remain protected even when raw cache objects are evicted.
- The platform avoids adding a second experiment registry or committing data/weights to Git.
- Real dataset rights, privacy review, patient-level grouping and scientific validation remain independent mandatory gates.

**Research prototype only; not a medical device; not for clinical use.**
