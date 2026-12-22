# Mammo-MX Zenodo HTTP Range and ZIP-member provider

**Status:** first data-plane implementation increment; synthetic tests authored; live Zenodo Range capability not yet probed from the operator's network.  
**Branch:** `feat/mammo-mx-zenodo-range-provider-20261222`  
**Base:** PR #29 head `a2b0ee2e0aed53fd7e987ca2eba5727427ce6b03`  
**Dataset:** Zenodo record 17740027, DOI `10.5281/zenodo.17740027`, source release 1.0.0.

## 1. What this increment provides

New module: `src/oncoprecision/datasets/mammo_mx_remote.py`.

It implements:
- validation of the pinned Zenodo record metadata and the InvenioRDM `files.entries` map (with list-shape compatibility);
- release-bound archive descriptors for the 13 Mammo-MX ZIP files, checked against the existing pinned filenames and published MD5 metadata;
- HTTPS-only requests and an explicit Zenodo host redirect allowlist;
- one-byte Range capability probe;
- strict HTTP 206, exact Content-Range, total object size, Content-Length, identity Content-Encoding and strong ETag validation;
- If-Range requests after the first probe, with object validator and final-URL drift rejection;
- seekable random-access ZIP reading with a bounded in-memory block cache;
- standard-library ZIP64 central-directory indexing without downloading image member bodies;
- source ImageID to ZIP member mapping, with duplicate/path-traversal/encryption/compression/size/ratio/entry-count guards;
- member-only decompression to a temporary file, size + ZIP CRC-32 + SHA-256 verification;
- a lease adapter that publishes the verified member through the existing PR #29 `BoundedAssetCache` using `pin=True`, then releases the active lease after the consumer exits.

New synthetic tests: `tests/test_mammo_mx_remote.py`.

New operator preflight: `scripts/research/probe_mammo_mx_range.py`.

## 2. Important source-version behaviour

The Zenodo record metadata is read from:

`GET https://zenodo.org/api/records/17740027`

The archive byte-range endpoint is built from the record-file route:

`https://zenodo.org/records/17740027/files/<archive-name>?download=1`

The API's `/api/records/.../files/.../content` route is intentionally not used for archive byte ranges. Zenodo issue #2593 describes the endpoint distinction: record-file download routes support Range, whereas the API content route was reported without Range support. This is a reason to probe the exact endpoint, not a guarantee that a given archive URL will pass in every environment:
- https://github.com/zenodo/zenodo/issues/2593

The provider requires a strong ETag. It captures the ETag and total archive length from the first one-byte 206 response. The ZIP member index stores that validator in memory. A later extraction sends If-Range against the indexed validator. If the object was replaced, the provider fails closed rather than interpreting an old ZIP offset against a new archive.

The final redirected URL is kept in memory only; the script reports the final hostname and a one-way ETag fingerprint, never the complete URL or its query string.

## 3. Non-destructive Range preflight

From an editable OncoPrecision checkout with project dependencies installed:

```powershell
python scripts/research/probe_mammo_mx_range.py
```

The command:
1. downloads only the small Zenodo record JSON (not Metadata.csv or image archives);
2. validates the record ID, DOI, version, license, exact archive names, sizes and published MD5 metadata;
3. issues one `Range: bytes=0-0` GET for each of the 13 archive URLs;
4. requires HTTP 206, `Content-Range: bytes 0-0/<exact-size>`, one response byte, stable strong ETag and approved HTTPS redirect host;
5. prints a JSON report and returns a nonzero process exit code if any archive fails.

It does not download the ZIP central directory, any DICOM member or a complete ZIP. It does not initialize the raw cache or write any data files.

A PASS means only that the exact 13 endpoints passed the one-byte capability probe at that time from that network. It does not prove ZIP member indexing, source data integrity, rights for a specific study, patient identity, task compatibility or scientific validity.

## 4. ZIP index and member extraction API

The intended sequence is:

```python
from oncoprecision.datasets.mammo_mx_remote import (
    MammoMXRemoteZipProvider,
    load_mammo_mx_archive_specs,
)

archives = load_mammo_mx_archive_specs()
provider = MammoMXRemoteZipProvider()

# For one archive, central-directory metadata only:
member_index = provider.build_archive_index(archives[0])
member = member_index["123456_L_CC_B1_D1"]

# Or index all 13 archive central directories:
release_index = provider.build_release_index(archives)
```

The example ImageID above is illustrative only. It must not be persisted unkeyed in an external log or public index. The returned `MammoMXRemoteMember` is an in-memory locator that includes the archive filename/member name; callers must keep it within the controlled local source-resolution boundary.

Member bytes are acquired only after the canonical metadata catalog provides an opaque, stable `asset_id` associated with that member. The provider does not generate an unkeyed deterministic hash of the source ImageID. The cache key must be a pre-existing protected catalog identifier, not the raw filename or a reversible patient token.

The cache handoff is:

**Storage bound:** the PR #29 object cache is hard-limited to `max_bytes`. The remote provider also has a separate temporary staging area under the same external cache root. A cross-process lock permits at most one provider-owned decompressed member `.part` file in that staging area per cache root; it uses a bounded wait (default one hour) on both Windows and POSIX, and the default maximum uncompressed member size is 512 MiB. Thus the provider's temporary peak is bounded by `cache.max_bytes + max_member_bytes` (plus small metadata/SQLite overhead), not by the archive size. The staging allowance is separate from the object-cache accounting and must be included in workstation capacity planning. Configure a lower `max_member_bytes` where disk headroom requires it.

```python
from oncoprecision.datasets.streaming_assets import BoundedAssetCache

cache = BoundedAssetCache(
    cache_root_outside_checkout,
    max_bytes=2 * 1024**3,
)
with provider.acquire_member(
    archive=archive_spec,
    member=member,
    asset_id=opaque_catalog_asset_id,
    cache=cache,
) as leased_asset:
    # Call the existing AIME/DICOM/QC path with leased_asset.path.
    # Do not retain the path after leaving this context.
    ...
```

The example does not yet wire AIME or BCQE to Mammo-MX. It shows the new provider/cache boundary only.

## 5. Failure policy

The following conditions are hard failures, never reasons to fall back to a full archive download:
- HTTP 200 when a Range response was requested;
- 416, non-206 response or malformed Content-Range;
- wrong byte interval, object length drift or Content-Length mismatch;
- weak/missing ETag, changed ETag or changed final URL during one archive operation;
- non-identity Content-Encoding;
- HTTPS downgrade, unexpected redirect host or embedded URL credentials;
- ZIP directory corruption, encrypted member, unsupported compression, duplicate ImageID, unsafe member path, oversized member, suspicious compression ratio or excessive entry count;
- ZIP member size, CRC-32 or SHA-256 mismatch;
- cache admission failure, cache capacity limit or active lease conflict.

The published archive MD5 is validated as record metadata only. Selective retrieval does not compute a whole-archive MD5. The extracted DICOM member receives its own SHA-256; those are distinct integrity claims.

## 6. Current non-goals / remaining integration work

This increment does **not** yet:
- persist the 13 central-directory indexes in the canonical DataCatalog/SQLite pointer registry;
- translate Metadata.csv rows into canonical patient/study/image contracts or a pseudonymized catalog;
- refactor `audit_mammo_mx()` away from its local `data_root/dicom` inventory requirement;
- refactor the Mammo-MX cohort feature loader from local `source_paths` to provider-backed AssetRefs;
- connect a provider-backed Mammo-MX DataLoader to the current BCQE campaign runner;
- provide multi-process single-flight for simultaneous first-time downloads of the same member;
- refresh or renew leases during a single DICOM read longer than the configured lease lifetime;
- verify live Range support on the operator's network or execute against the actual 13 ZIP archives;
- execute real-data training or make a clinical-validity claim.

Do not run `scripts/acquire_mammo_mx.py --all-cohorts` for the 74.6 GB target.

## 7. Tests

The synthetic test server covers:
- successful HTTP 206 and strong ETag pinning;
- ignored Range returning HTTP 200, blocked without consuming the full body;
- total length mismatch and ETag drift;
- bounded/unbounded read behaviour;
- ZIP central-directory index and member identity extraction;
- duplicate member IDs and path traversal;
- cache publication with active lease and repeated cache hit without a second network request;
- expected SHA-256 mismatch and host/HTTPS rejection;
- InvenioRDM `files.entries` parsing and checksum drift.

These tests use synthetic ZIP/DICOM-like bytes and local HTTP only. They cannot establish actual Zenodo behaviour or validate the real dataset.

## 8. Next integration gate

Before this branch is suitable for a production merge:
1. Run the synthetic test file and the full PR #29 test suite on the exact branch head.
2. Run the non-destructive 13-archive Range preflight from the user's environment.
3. If all 13 probes pass, run ZIP64 central-directory indexing against the real archive metadata without fetching members; record only aggregate request/byte/index statistics.
4. Implement protected canonical member references and persistent metadata indexing.
5. Add streamed single-image AIME audit and provider-backed BCQE/DataLoader handoff.
6. Add end-to-end synthetic tests: remote member → bounded cache lease → AIME → durable output → lease release → evict → exact re-fetch.
7. Benchmark bytes transferred, hit ratio, p50/p95 member retrieval, DICOM decode throughput and GPU idle time under multiple cache caps.
8. Only after software gates pass, execute a limited authorized real-data pilot.

## References

- Zenodo Mammo-MX record 17740027: https://zenodo.org/records/17740027
- Zenodo Range support discussion: https://github.com/zenodo/zenodo/issues/1599
- Zenodo endpoint-specific Range/CORS discussion: https://github.com/zenodo/zenodo/issues/2593
- InvenioRDM record/file structure: https://inveniordm.docs.cern.ch/reference/rest_api_index/
- RFC 9110 HTTP semantics and Range/If-Range: https://www.rfc-editor.org/rfc/rfc9110.html
- Python ZIP64 reader: https://docs.python.org/3/library/zipfile.html
