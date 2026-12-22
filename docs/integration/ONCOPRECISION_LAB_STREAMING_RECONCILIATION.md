# OncoPrecision Lab + Mammo-MX streaming reconciliation

**Status:** engineering reconciliation. Mammo-MX remote ZIP-member streaming is NOT implemented in `main`.
**Date:** 2026-12-22.

## 1. Operating rule

Mammo-MX's full public release is represented by 13 ZIP archives, approximately 74.6 GB compressed. The target is dataset-size-independent acquisition: retain release metadata, source/member references, labels, provenance, manifests, splits and durable experiment artifacts; fetch only the DICOM members requested by the active task into a bounded temporary cache. Do not mirror/extract all archives to the workstation.

Do not run `python scripts/acquire_mammo_mx.py --all-cohorts` for this target. That existing command downloads the entire archive set and extracts it locally. Do not use the current `Prepare-OncoPrecisionResearch.ps1` + local Mammo-MX supervisor path as a substitute: it requires `Metadata.csv`, an acquisition manifest and a local `data_root/dicom` tree. The corrected operator runbook now labels this as a separate legacy local-mirror mode.

## 2. What exists, and what does not

### A. `oncoprecision-lab-integration.zip`

The package is staged on `integration/lab-archive-20261222` under `research/lab-integration-staging/oncoprecision-lab/`. Its README describes 151 synthetic tests and explicitly says the package was not run against the live OncoPrecision repository or real data. Adapter field assumptions remain `SCHEMA_ASSUMPTION` until source-release inspection.

Reuse/adapt its federated source adapters, canonical dataset/image/annotation contracts, domain-evidence records, task compatibility/restriction guards and engine ports. Do not copy it as a parallel platform: current DatasetRecord/AIME, DataCatalog, task/adapter registries, Experiment Registry and scientific engines remain the canonical owners. Its `BoundedImageCache` is a simple fetcher-based reference cache, not the lease-protected PR #29 lifecycle.

Its own `docs/INTEGRATION_GUIDE.md` explicitly lists block-wise Mammo-MX acquisition (74.6 GB) as outside that package's scope. The ZIP therefore does not itself implement the remote Mammo-MX downloader.

### B. PR #29 — bounded storage

PR #29 (`integration/dataset-size-independent-storage-20261215`, head `a2b0ee2e0aed53fd7e987ca2eba5727427ce6b03`) contains the stronger `BoundedAssetCache`: SHA-256 content addressing, hard byte ceiling, deduplication, LRU, expiring processing leases, crash reconciliation, cache metrics, storage accounting and immutable artifact/checkpoint archive/restore. Its exact-head CI and synthetic model smoke completed successfully.

PR #29 is still open and stacked on PR #28; neither is merged into `main`. Its `PhysioNetCLIProvider` is specific to restricted VinDr-Mammo. The Mammo-MX `MammoMXCohortFeatureDataLoader` in that branch still consumes local `source_paths`; its cache is a second working copy and does not remove the full local source mirror.

Reuse the PR #29 cache/storage lifecycle after canonical integration. Extend its provider/asset contract for Mammo-MX; do not substitute the weaker Lab cache.

### C. Current main-branch local supervisor

The local training supervisor/bootstrap merged through PRs #38, #40 and #42. Its Mammo-MX execution path still audits a local directory tree. It is not the 74.6 GB remote-streaming path. `docs/research/LOCAL_FIRST_RUN.md` now explicitly warns against using it for the streaming objective.

## 3. Target runtime

```text
Zenodo record metadata + release-pinned archive list + small Metadata.csv
        |
        v
Federated Mammo-MX adapter / source member index (metadata only)
        |
        v
DatasetRecord + AIME governance + task compatibility + HMAC identity + patient split
        |
        v
Remote ZIP central-directory lookup for the selected ImageID
        |
        |  HTTP byte-range reads; decompress ONE ZIP member
        v
BoundedAssetCache (SHA-256, hard cap, active lease, LRU, re-fetch)
        |
        v
AIME single-image inspection/decode -> QC/scanner evidence -> pathway adapter
        |
        +--> durable manifests, derived features, reports, metrics and selected checkpoint
        |    through the existing Experiment Registry / artifact boundary
        v
Release lease; raw-image cache object becomes eviction-eligible
```

Raw DICOM bytes are temporary. Governed metadata, annotation references, source hashes, patient-grouped split evidence, QC/features, result receipts and selected weights follow their own durable retention policies. Cache eviction must never target run evidence, queue/registry state or selected checkpoints. Source images, PHI, direct identifiers, HMAC secrets/crosswalks and weights stay out of Git.

## 4. Mammo-MX remote ZIP provider contract

Implement a source-specific provider behind the canonical dataset/asset provider boundary and connect it to the PR #29 cache; do not create a second Experiment Registry.

1. Query Zenodo record 17740027 and pin DOI, version 1.0.0, license, 13 archive filenames, sizes and published checksums. Reuse the constants and record validation in the existing acquisition/audit code; do not maintain a conflicting source catalogue.
2. Download/persist the small Metadata.csv as governed metadata. Validate required columns and unique ImageID values.
3. Read each ZIP central directory remotely and build an external, release-bound member index mapping each ImageID stem to exactly one archive/member. Reject missing, duplicate, unknown or incomplete members.
4. Use the Zenodo record-file endpoint `/records/17740027/files/<filename>?download=1` for random-access retrieval, not `/api/records/.../files/.../content`.
5. Probe each archive URL before use. Accept only HTTP 206 and a correct `Content-Range`, stable total size and entity validator. If Range is ignored (HTTP 200/full body), redirect policy changes, ETag/size changes or a response is truncated, fail closed. Never silently fall back to downloading an entire archive.
6. Implement a seekable, fixed-memory random-access file object for `zipfile.ZipFile`. Read only the end-of-central-directory, central-directory records and the compressed byte ranges for the requested member. Optional range-block caching has its own fixed RAM ceiling.
7. Stream/decompress one DICOM member to a temporary staging file or directly into a cache writer. Verify ZIP member size/CRC, compute its SHA-256, and bind that digest to the exact source release/archive/member. An archive-level MD5 is not an image-level SHA-256.
8. Generalize the provider/asset identity boundary so Mammo-MX's composite ImageID is not forced into the VinDr-specific 32-hex study/image schema. Preserve source-specific patient semantics and patient-level split requirements.
9. Refactor `audit_mammo_mx()` from its current full-directory contract to an iterable/single-image AIME contract under a cache lease. The current function calls `_file_inventory(data_root/dicom)` and therefore requires all source files locally.
10. Adapt the cohort DataLoader to resolve remote asset references (not local `source_paths`), retain only the configured working set, persist verified output through the active Experiment Registry/artifact contract, then release the lease.
11. Keep the density task's D1-D4 protocol, patient grouping, calibration holdout and one-time sealed-test boundary unchanged. Do not infer malignancy, pathology, boxes or tissue masks from density/BIRADS labels.

## 5. Required tests before declaring this complete

- HTTP Range tests: correct 206, server ignores Range (200), malformed Content-Range, truncated body, ETag drift, redirect/URL allowlist and changed archive size.
- ZIP tests: valid central directory, duplicate member stems, incomplete cohort, CRC/size mismatch, corrupt directory and unsupported compression method.
- Cache tests: one-object retrieval only, hard ceiling, concurrent requests, lease-protected eviction, corruption recovery, re-fetch after eviction and restart reconciliation.
- End-to-end synthetic test: remote member -> bounded cache -> AIME -> feature mini-batch -> durable run artifact -> lease release/eviction -> verified re-fetch.
- Benchmark actual bytes transferred, hit/miss ratio, evictions and throughput for working sets below and above the cache ceiling. Report raw cache, metadata, features, runs and checkpoints separately.
- Update the canonical module registry only for producer/consumer edges that pass runtime conformance. Exact-head CI is required.

## 6. Range-support caveat

Zenodo's upstream issue history records that HTTP Range became available for file downloads in 2021. A 2026 Zenodo issue distinguishes Range support on `/records/.../files/...` from the API `/api/records/.../files/.../content` route. This is a capability lead, not a guarantee for every current file URL or redirect. The provider must probe the exact 13 archive URLs from the operator's machine before using them. If a probe fails, the streaming workflow remains blocked; it must not download the full archive as a fallback.

References: [Zenodo Range support discussion](https://github.com/zenodo/zenodo/issues/1599); [2026 endpoint distinction](https://github.com/zenodo/zenodo/issues/2593).

## 7. Immediate operator instruction

Do not run `--all-cohorts`, do not extract the 13 ZIPs, and do not configure the local-mirror bootstrap for the 74.6 GB workflow. The previous PowerShell errors did not execute the intended local training commands. No Mammo-MX archive download is required until the remote provider, streamed AIME audit and DataLoader handoff are implemented, merged and tested.

Related canonical decision: `docs/decisions/ADR-0039-dataset-size-independent-storage-and-artifact-rehydration.md`.
