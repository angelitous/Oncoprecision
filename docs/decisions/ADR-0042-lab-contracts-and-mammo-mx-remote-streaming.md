# ADR-0042: Canonical integration of Lab contracts with dataset-size-independent Mammo-MX streaming

- **Status:** ACCEPTED ARCHITECTURAL DIRECTION; provider implementation NOT COMPLETE.
- **Date:** 2026-12-22.
- **Related:** ADR-0039, ADR-0040; PR #28 (runtime), PR #29 (bounded storage), `oncoprecision-lab-integration.zip`.

## Context

Three related but non-equivalent assets exist:

1. The staged OncoPrecision Lab integration package proposes federated dataset adapters, canonical contracts, domain evidence, task compatibility and engine ports. Its README reports synthetic-only validation (151 tests); it was not run against the live repository or real Mammo-MX release. Its own integration guide lists 74.6 GB block acquisition as out of scope.
2. PR #29 contains the robust bounded SHA-256/LRU/lease cache, storage accounting and durable checkpoint archive, but is stacked on PR #28 and is not merged into `main`. The current remote provider in that line is PhysioNet/VinDr-specific. The Mammo-MX cohort loader still consumes local source paths.
3. The main-branch local Mammo-MX density supervisor uses a full local DICOM directory for source audit and cohort loading. It is not the intended no-mirror source provider.

The previous local-first runbook incorrectly advised full B0-B6 acquisition for a workflow whose storage objective is to avoid that full local mirror. That instruction is withdrawn for the streaming target.

## Decision

Integrate the Lab package as a **federated dataset-contract and task-compatibility layer**, not as a competing platform. Reuse the existing OncoPrecision DataCatalog, DatasetRecord/AIME, task compatibility/adapter registries, Experiment Registry, and scientific engines. Reconcile contracts and source adapters behind those canonical owners; do not create parallel registries or duplicate AIME/model engines.

Reuse the PR #29 bounded cache, lease, queue, disk-guardian, accounting and artifact-archive lifecycle after its integration chain is reconciled with the current main branch.

Add a Mammo-MX-specific remote archive provider that retrieves only requested DICOM members from the exact Zenodo release. The provider must support remote ZIP central-directory access and member byte ranges, feed one requested DICOM at a time into the existing bounded cache under an active lease, and provide a streamed single-image AIME path. The density cohort loader must consume remote asset references rather than a fully extracted `source_paths` mirror.

## Required invariants

- Raw DICOM source archives are not fully downloaded/extracted to the workstation for this workflow.
- Source/version/rights/annotation metadata and archive-member references remain durable outside Git; the raw DICOM cache has a hard byte ceiling.
- Cache objects are SHA-256 content addressed; a cache lease protects every active source image until durable output is verified.
- Re-fetch is authorized and bound to the pinned source release and archive/member identity; source drift fails closed.
- The ZIP member's declared size and CRC are checked; the extracted DICOM receives a computed SHA-256. Do not misrepresent an archive-level MD5 as an image-level SHA-256.
- If the Zenodo range endpoint returns a full-body 200 response, invalid Content-Range, changed entity validator or unsupported redirect, the provider blocks. It must never fall back to a whole-archive download.
- Metadata, annotations, patient HMAC links, splits, experiment evidence, durable metrics, selected checkpoints and model weights have separate persistence/retention classes; raw-cache eviction cannot delete them.
- The D1-D4 density pathway retains patient-level splits, calibration holdout and one-time sealed-test controls. Labels are not converted into BI-RADS, tissue masks or malignancy.
- Clinical deployment and pathology-linked malignancy remain blocked.

## Zenodo transport constraint

Upstream Zenodo issue history records byte-range support for record-file download endpoints and a 2026 report distinguishes `/records/.../files/...` from `/api/records/.../files/.../content`. The implementation must probe the exact record-file URL and verify HTTP 206, Content-Range, object size and stable entity validator on the operator's network before serving any image. This is a run-time capability check, not an assumption based on documentation.

## Implementation gates

1. Complete the canonical storage/runtime integration from PRs #28/#29 without discarding the current main-branch local supervisor work.
2. Implement the Mammo-MX provider, archive/member index and safe random-access ZIP reader.
3. Refactor `audit_mammo_mx()` from full-directory inventory to a streamed single-image AIME contract.
4. Refactor the Mammo-MX cohort DataLoader to retrieve one image reference at a time under a cache lease.
5. Add mock-server tests for Range behavior, ZIP member integrity, no full-body fallback, bounded cache, concurrent leases, re-fetch and crash recovery.
6. Add end-to-end synthetic streaming tests and cache-throughput measurements; then verify an authorized real-data pilot.
7. Update the runtime-edge registry only after exact producer/consumer conformance tests pass.

## Consequences

The raw-image working set can be sized independently from total dataset bytes, at the cost of network traffic and provider availability. A 2 GB cache is a policy setting, not a claim that every training workload will be efficient at that size; cache hit rate, re-fetch bytes and throughput must be measured. A successful synthetic Range/cache test proves software behavior only, not real source permission, clinical performance or institutional validation.

## Immediate operator restriction

Do not run `scripts/acquire_mammo_mx.py --all-cohorts` or use the local-mirror bootstrap for the 74.6 GB target until the remote provider and streamed AIME/DataLoader handoff are implemented, merged and tested.
