# Streaming Asset & Bounded Cache Lifecycle

**Status:** software implementation in review; external PhysioNet access and real-data execution not yet verified.  
**Research status:** OncoPrecision remains a research prototype, not a medical device and not for clinical use.

## Objective

Keep a persistent catalog of source-image references and provenance while retrieving only the DICOM files needed by a particular processing or training step. Pixel bytes are kept in a bounded local cache, not in SQLite, Git, or the experiment registry.

The design separates:

- **Source identity:** stable asset key, dataset/version, study/image identifiers and canonical remote path.
- **Source authorization:** accepted AIME dataset record, recorded DUA evidence and a live PhysioNet access-status check before a remote retrieval.
- **Local cache:** content-addressed by SHA-256, deduplicated, hard byte limit, least-recently-used eviction and expiring processing leases.
- **Experiment provenance:** a per-asset processing-use record points to the existing Experiment Registry run ID; it does not create a second experiment lifecycle.
- **Derived output:** callers store metrics/results/checkpoints through the existing experiment and artifact contracts. The streaming registry records only input/output digests and references.

## Local installation and initialization

Install the optional provider CLI dependency only when using PhysioNet:

```powershell
python -m pip install -e ".[dev,remote-data]"
```

The optional dependency is pinned to the currently documented PhysioNet CLI minor line. It is not required for offline registry/cache tests.

Initialize an external SQLite catalog and a cache with a 2 GiB hard ceiling:

```powershell
oncoprecision-streaming init `
  --registry-db "$env:LOCALAPPDATA\OncoPrecision\asset_registry.sqlite3" `
  --cache-dir "$env:LOCALAPPDATA\OncoPrecision\assets" `
  --max-cache-gb 2
```

Both paths must be outside the Git checkout. The database contains source identifiers, annotations and SHA-256 references, never DICOM PixelData.

## Authorization and annotation catalog

PhysioNet sign-in is a one-time interactive action performed in the user's own environment:

```powershell
physionet login
physionet whoami
physionet access vindr-mammo --version 1.0.0 --json
```

The streaming adapter does not accept a username/password argument, read credentials from repository files, or print PhysioNet output. It requires:

1. A DatasetRecord whose AIME admission is ACCEPTED.
2. A local DUA/access attestation for VinDr-Mammo 1.0.0 and DUA 1.5.0.
3. A live physionet access --json result with literal authenticated: true and can_download: true before each cache miss is downloaded.

The access status command is informative; the PhysioNet server still authorizes each individual file request. Never put a password or personal access token in a command-line argument, source file, notebook, log or GitHub Action.

After downloading only the two small annotation CSVs into a temporary local folder, import them:

```powershell
oncoprecision-streaming import-vindr `
  --breast-csv "$env:TEMP\vindr-metadata\breast-level_annotations.csv" `
  --finding-csv "$env:TEMP\vindr-metadata\finding_annotations.csv" `
  --dataset-record "$env:LOCALAPPDATA\OncoPrecision\governance\vindr-record.json" `
  --dua-attestation "$env:LOCALAPPDATA\OncoPrecision\governance\vindr-dua.json" `
  --registry-db "$env:LOCALAPPDATA\OncoPrecision\asset_registry.sqlite3"
```

The import indexes image references and training annotations; it does not download DICOM files. Test rows are registered as sealed references; the test annotations are not parsed into the catalog. The catalog intentionally reports that patient-level training eligibility is blocked until an authorized, stable patient identity/grouping strategy is verified.

## Selective retrieval and processing API

The Python adapter is designed to be injected into a pathway-specific processor. Example integration pattern:

```python
from pathlib import Path

from oncoprecision.datasets.streaming_assets import (
    BoundedAssetCache,
    PhysioNetCLIProvider,
    SQLiteAssetRegistry,
    StreamingAssetEngine,
)

registry = SQLiteAssetRegistry(
    Path.home() / "OncoPrecision" / "asset_registry.sqlite3"
)
cache = BoundedAssetCache(
    Path.home() / "OncoPrecision" / "assets",
    max_bytes=2 * 1024**3,
)
provider = PhysioNetCLIProvider()

engine = StreamingAssetEngine(
    registry=registry,
    cache=cache,
    provider=provider,
    dataset_record_path="PATH_TO_ACCEPTED_DATASET_RECORD",
    dua_attestation_path="PATH_TO_DUA_ATTESTATION",
)

def process_one_dicom(dicom_path, asset):
    # Call a registered OncoPrecision pathway here.
    # Return JSON-serializable, non-PHI result metadata.
    return {"status": "ENGINEERING_PROCESSOR_RESULT"}

def persist_result(asset, run_id, stage, model_version, result):
    # Write result bytes as a run-scoped artifact in the active experiment's
    # run_root. The writer must flush/fsync, verify SHA-256, and return the
    # immutable relative artifact reference. The final result-report.json
    # must include this artifact so ExperimentRegistry.record_verified_results
    # can verify and append its evidence.
    return verified_run_artifact_writer.persist_json(
        run_id=run_id,
        artifact_id=f"{asset.asset_id}-{stage.lower()}",
        role="streamed-image-derived-result",
        payload=result,
    )

result = engine.process_asset(
    asset_id="ASSET_ID_FROM_REGISTRY",
    experiment_run_id="EXISTING_VERIFIED_EXPERIMENT_RUN_ID",
    stage="PATHWAY_STAGE_ID",
    model_version="MODEL_VERSION",
    processor=process_one_dicom,
    persist_result=persist_result,
    evict_after_use=True,
)
```

process_asset downloads only the selected images/<study_id>/<image_id>.dicom object on a cache miss. The PhysioNet CLI verifies downloaded file checksums against the published release checksum file. The cache computes SHA-256 again, binds it to the stable asset record, and provides the file under a lease. Processing output must be a JSON-serializable mapping. A mandatory `persist_result` callback must durably write the output under the active experiment run, return its immutable artifact reference, and include that artifact in the final run result report. The engine validates that it received a non-empty reference before writing the per-asset provenance row; it does not create a second experiment registry or mark a run complete. The existing `ExperimentRegistry.record_verified_results()` and `verify_result_evidence()` remain the authority for validating and committing the final run report and all run artifacts.

The local streaming registry records the result reference and canonical output SHA-256 against the existing experiment run ID. If the result writer fails or returns no receipt, processing fails and the DICOM cache entry is not automatically evicted.

Set evict_after_use=True when the file should be removed immediately after a successful processing call. For iterative training, use False with the bounded LRU cache, then let the cache evict least-recently-used unleased objects as it approaches its hard ceiling. Re-fetching an evicted image is automatic on a later cache miss.

## Cache management

```powershell
# Inspect current usage.
oncoprecision-streaming cache-status --max-cache-gb 2

# Preview how much can be reclaimed; this does not delete anything.
oncoprecision-streaming cache-clean --max-cache-gb 2 --target-used-gb 0

# Explicitly perform the cleanup.
oncoprecision-streaming cache-clean --max-cache-gb 2 --target-used-gb 0 --execute

# Inspect the persistent pointer catalog.
oncoprecision-streaming catalog
```

The cache:
- Never exceeds the configured byte ceiling.
- Deduplicates identical bytes across asset references.
- Verifies file size and SHA-256 on every lease acquisition.
- Cache publication can atomically create a lease in the same SQLite transaction, closing the put/acquire eviction race.
- Does not evict an object while an unexpired lease protects it.
- Uses expiring leases to recover from a worker crash.
- Reconciles filesystem/database crash gaps on cache initialization: missing indexed files are unmapped, orphan object/partial files are removed, and an active lease on a damaged object fails closed.
- Re-fetches a locally corrupted/missing cache object from the authorized source after safe eviction; source-hash drift still blocks the replacement.
- Refuses symlinked cache roots, database files, shards and objects, and paths inside the repository.
- Uses dry-run cleanup by default; explicit --execute is required for bulk cleanup.

## Current scientific and operational gates

- The code is tested with synthetic DICOM-like byte fixtures and synthetic CSV rows only. No real VinDr file has been retrieved by this implementation.
- VinDr is restricted-access; use remains subject to the current PhysioNet DUA.
- The published VinDr annotations provide study_id/exam grouping but no verified longitudinal patient key. Do not equate one study with one patient. Real patient-level training, sealed evaluation or performance claims remain blocked until an authorized linkage/grouping solution is independently verified.
- The test split is sealed by this module and cannot be processed through StreamingAssetEngine.
- The streaming engine is now connected to AIME and the BCQE B0/B1 per-image exploratory FCM processor through `src/oncoprecision/training/streamed_bcqe.py`. Its `StreamingBCQEDataLoader` groups bounded per-image feature outputs into mini-batches for pipeline/software validation; this is not a cohort-trained model DataLoader.
- `src/oncoprecision/training/autonomous.py` adds a durable SQLite queue, deterministic job IDs, atomic claims, expiring leases, retries/backoff, restart recovery and a disk-budget guard. The worker enumerates only catalogued training-split asset references and re-discovers new catalog rows when idle. It persists a run-scoped result before allowing cache eviction.
- The Windows Task Scheduler installer is `scripts/windows/Install-OncoPrecisionAutonomousWorker.ps1`; it has not been installed or run on a user PC by CI. See the operating instructions in README.
- The separate Mammo-MX cohort FCM runner can consume the exact patient-grouped split/protocol/audit from a verified Experiment Bundle through `scripts/training_orchestrator.py`; it binds task output to the active Experiment Registry run using the existing Training Result Adapter. This is cohort-level exploratory FCM, separate from the single-image streaming worker.
- These connections do not imply that every scientific pathway is wired to streaming. Density CNN, U-Net segmentation, detection, NVCE, MLLE, pathology-linked malignancy and phantom QA retain their task-specific runners, source/label gates, split units and result contracts.
- The existing Experiment Registry remains the authority for experiment/run states, manifests, checkpoints and result evidence.
- The existing DICOM reader/pipeline still requires its own modality, codec, image-QC and governance gates.
- The source originals remain at PhysioNet. Cache eviction removes only OncoPrecision's temporary local copy.
- No R2 subscription, cloud bucket, database service, automatic cloud upload or additional paid infrastructure is required for this local-first implementation.

## Acceptance tests

tests/test_streaming_assets.py covers:
- stable asset keys and no image bytes in the metadata database;
- immutable metadata conflict rejection;
- annotation import with sealed test rows;
- AIME/DUA access gating;
- exact single-file PhysioNet include paths;
- literal authenticated/downloadable access checks;
- retrieval → processor → provenance → eviction → later re-fetch;
- hard cache limits, LRU eviction, content deduplication, lease protection and explicit cleanup;
- source hash mismatch rejection.

Passing these software tests does not authorize real data use, prove patient independence or establish scientific/clinical validity.


## Dataset-size-independent storage and artifact rehydration

**Decision:** see [ADR-0039](../decisions/ADR-0039-dataset-size-independent-storage-and-artifact-rehydration.md).

The target is to make local raw-image storage depend on an explicit bounded working cache, not on the total size of all registered datasets. The provider/institution remains the authoritative raw-image source; OncoPrecision retains stable references, release identity, hashes, governed metadata and experiment provenance, then retrieves only authorized assets required by the current pathway.

### Do not confuse cache capacity with total platform storage

A 50.7 GB source dataset and a 2 GB raw-image cache are an illustrative comparison. If 50.7 GB of raw DICOM would otherwise be mirrored locally, 2 GB is approximately 96.1% less local raw-image storage. This has not been measured on a real dataset and is not a statement about total OncoPrecision disk use.

The total local footprint also includes the pointer catalog, governed metadata/annotations, reusable feature caches, durable run artifacts, reports, metrics, checkpoints, selected weights, software and logs. Those categories need separate locations, quotas and retention rules. The cache ceiling applies only to the raw-image cache.

### Retention classes

| Class | Default policy | Can raw-image LRU cleanup remove it? |
|---|---|---|
| Source DICOM at provider/institution | Remains at authoritative source | No |
| Dataset/image references, release IDs and hashes | Persist in governed catalog | No |
| Authorized annotation and non-identifying metadata | Persist subject to rights/privacy policy | No |
| Raw DICOM working copies | Bounded SHA-256 cache; retrieve again on a cache miss | Yes, only when unleased |
| Regenerable intermediate features | Explicit quota and source/transform/model hash key | No, separate eviction policy required |
| Metrics, reports, manifests and result receipts | Durable Experiment Registry run artifacts | No |
| Selected checkpoints and weights referenced by a result | Durable, immutable, hash-addressed artifacts | No |
| Unselected intermediate checkpoints | Retain/prune only under a separate audited retention policy | No, not by raw-cache cleanup |

### Multi-epoch training caveat

The cache must be evaluated against the pathway's working set. If images do not fit in cache and training revisits them in later epochs, LRU may cause repeated downloads. Measure cache hit/miss ratio, transferred bytes, re-fetches, evictions and epoch wall time before selecting the cache size or claiming a performance benefit. Use prefetching/deterministic ordering or retain a reusable subset only when benchmarks justify it.

### Current implementation boundary

The PR #21/#22 feature chain contains the pointer catalog, selective retrieval, bounded SHA-256 cache, LRU, leases, crash reconciliation, safe re-fetch, per-image durable-result callback and worker disk guardian. These are software-tested with synthetic fixtures; the PR chain is not merged to `main`, and no real-dataset storage-savings measurement has been performed.

Still required for the complete objective: per-class storage accounting/quotas, a cross-pathway regenerable feature-store policy, an independent artifact-tier migration and restore service for durable outputs/weights, a checkpoint retention policy, and multi-epoch working-set benchmarks. The Experiment Registry's current artifact references and hash verification are reused; they are not yet a generalized archive/rehydration service.

**Acceptance gate:** a real authorized pilot must demonstrate that processing works with raw dataset bytes larger than the local cache ceiling, preserves stable references and durable experiment artifacts after cache cleanup, safely re-fetches exact source bytes, and reports measured storage by category. Do not report the illustrative 96.1% as a measured product result.


## PR #29 storage hardening follow-up

The current PR #29 branch also adds a local archive provenance gate that applies to every write entry point: REUSABLE_FEATURE requires source SHA-256, pathway/version, transform SHA-256 and configuration SHA-256; SELECTED_CHECKPOINT requires model version, checkpoint role, epoch, selection metric/direction/reason and protocol/configuration/split hashes. The storage report accepts optional source-original, feature-cache, software/log and backup roots, and it does not initialize an empty archive just to report it.

The optional source_data_root category is important when a workflow already holds originals locally. In particular, the Mammo-MX cohort feature loader currently reads from a governed local data_root; caching those files does not remove the source dataset. The hypothetical 50.7 GB → 2 GB raw-image reduction applies only where a full local source mirror is not maintained.
