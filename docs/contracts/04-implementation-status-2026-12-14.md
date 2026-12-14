# TC04 implementation status — 2026-12-14

## Implemented in this branch

| Workstream | Executable scope | Evidence boundary |
|---|---|---|
| BCQE | Existing image intake/ROI and exploratory summary pipeline; intensity outputs are labelled as algorithmic partitions, not tissues. Physical areas require explicit upstream PixelSpacing validation. | Engineering/synthetic tests only; no reference-backed anatomical accuracy. |
| FCM B0 | Deterministic three-cluster, one-feature normalized-intensity FCM; chunked computation; membership, entropy and ambiguity maps; run-seed and perturbation ARI; patient-level deterministic sample; HMAC subject keys; resumable per-image checkpoints. | Exploratory partition stability only. B0 is a single BI-RADS stratum and does not validate anatomy. The actual Colab run has not been executed in this turn. |
| FCM B1 | Separate four-feature intensity/local-statistics/gradient profile for controlled exploratory comparison. | Not enabled in the B0 runner; no anatomical semantics. |
| NVCE | Versioned 54-feature default catalogue; first-order and local image descriptors; intensity-ranked FCM occupancy; single-image perturbation sensitivity; ICC(2,1) utility for cohort-level repeated matrices. Integrated into B0 result envelopes. | Single-image sensitivity is not test-retest. Population reliability and IBSI feature conformance still need a real cohort protocol. |
| MLLE | Typed 2D connected-mask and bounding-box measurements; anisotropic spacing/resizing; explicit validated-spacing gate; rectangle/ellipse geometric phantoms. | Engineering geometry only. Real expert-mask agreement remains pending. Boxes are not lesion contours. |
| TissueSeg | Reader-approved ontology validator, pixel-mask intake, image hash/view/laterality binding, per-class inter-reader Dice/IoU, patient split/ontology eligibility gate. | Training blocked: no eligible expert whole-breast tissue mask cohort has been attached. |
| Density | D1-D4 strict crosswalk, CC/MLO breast-level aggregation, cumulative-link ordinal logistic baseline, quadratic weighted kappa, ordinal MAE, macro-F1, and reader-pair concordance. | Synthetic-only test. Not trained on real Mammo-MX data. Must use the full eligible density cohort, not B0 alone. |
| Module 05 | Content-addressed experiment event and SHA-256 artifact manifest written to an idempotent local outbox. | Live registration pending a real Module 05 registry client/API. This branch does not claim a remote registry receipt. |

## Privacy and reproducibility controls

- The B0 runner refuses to export raw six-digit patient identifiers and requires a persistent HMAC secret of at least 32 bytes.
- It chooses patients before reading DICOM payloads, processes one selected DICOM at a time, hashes the archive incrementally, and writes a deterministic group manifest.
- Original BIRADS/density metadata is stored separately from FCM features and never enters FCM fitting.
- Each task result carries contract/task IDs, dataset version, source image hash, code commit, config hash, group manifest hash, evaluation scope and artifact hashes.
- Every physical measurement remains pixel-only until Module 02 supplies a validated geometry flag.

## CI evidence

The GitHub Actions workflow TC04 research tests passed 59 tests in 1.731 seconds on commit 7395a27e121f0cd97f1e40e07ffe141f2478f2c4. That successful run predates the final PixelSpacing and TissueSeg image-identity hardening, so a new CI result is required before merge.

## Explicit non-claims

No model has been clinically validated. No U-Net/nnU-Net model has been trained. No D1-D4 density model has been trained on real images. FCM clusters are not anatomical labels. No real B0 download/run or live Module 05 registration is claimed.