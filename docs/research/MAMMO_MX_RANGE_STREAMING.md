# Mammo-MX remote ZIP-member provider

**Status:** first transport/storage slice. It is not yet an AIME audit, cohort DataLoader or training integration.

## Source identity

The implementation centralizes the pinned Zenodo record identity, release version, license, archive checksum map, metadata columns and Mammo-MX ImageID grammar in \`oncoprecision.datasets.mammo_mx_source\`. Acquisition, audit and streaming code must import these constants rather than maintain independent copies.

The provider verifies record ID \`17740027\`, DOI \`10.5281/zenodo.17740027\`, version \`1.0.0\`, license \`CC BY 4.0\`, and the expected archive/metadata inventory against the Zenodo record API. The published MD5 values identify archive objects only; they are not per-DICOM SHA-256 values.

## Retrieval contract

1. Fetch and verify the small \`Metadata.csv\` file only. It remains outside Git in the configured external data directory.
2. Validate the required columns, ImageID grammar, unique IDs, label/name agreement and numeric metadata bounds.
3. Probe every archive through the record-file endpoint \`/records/{id}/files/{filename}?download=1\`. Accept only HTTP 206, exact \`Content-Range\`, exact byte count, expected total object size and a stable strong ETag or Last-Modified validator.
4. Open the ZIP central directory through a seekable fixed-block HTTP Range reader. Its in-memory index maps each metadata ImageID to exactly one archive member.
5. Read/decompress one requested DICOM member. Reject path traversal, symlinks, unknown or duplicate DICOM members, missing metadata coverage, expansion beyond configured limits, size mismatch and CRC mismatch.
6. Compute that DICOM member's SHA-256 and admit it to the existing \`BoundedAssetCache\` under a cache lease. The cache has the configured hard byte ceiling and retains its existing LRU/lease behavior.
7. Yield the verified local cache path only inside a context manager. The downstream consumer must complete and durably persist verified outputs before releasing the lease.

A Range response of HTTP 200, malformed Content-Range, truncated body, changed entity validator or redirect to a non-allowlisted host blocks retrieval. There is no whole-archive fallback. The range-block cache is bounded separately from the DICOM cache.

## Code boundary

\`MammoMXRemoteZipProvider\` is deliberately a transport/cache adapter. It does not:
- create or replace DatasetRecord, AIME, the canonical DataCatalog, task compatibility or Experiment Registry;
- accept rights, ethics, privacy, or AIME admission on behalf of the institution;
- define patient identity or patient-grouped splits;
- open the sealed evaluation split or assert training eligibility;
- convert BI-RADS/density labels into masks, pathology or diagnostic truth;
- connect a scientific engine or launch training.

The current Mammo-MX AIME audit still expects a local DICOM directory. The current B0/B1 cohort DataLoader still requires \`source_paths\`. Their provider-backed/single-image refactors are subsequent integration increments; this PR must not claim they are complete.

## Synthetic test coverage

The tests use an in-memory fake Zenodo endpoint and synthetic ZIP/DICOM-like bytes. They exercise valid member retrieval, cache hits and leases, HTTP Range rejection paths, ETag drift, CRC corruption, unknown/missing members, oversized members, metadata mismatch and redirect allowlisting. They do not fetch the real dataset or establish that the operator's network can use Zenodo Range.

## Operator restriction

Do not run \`scripts/acquire_mammo_mx.py --all-cohorts\` for the no-mirror workflow. Do not use the local-source-mirror PowerShell bootstrap as a substitute. A real operator-network Range probe and authorized single-image AIME acceptance test remain mandatory before real-data use.

See ADR-0042 and \`docs/integration/ONCOPRECISION_LAB_STREAMING_RECONCILIATION.md\` for the controlling architecture.
