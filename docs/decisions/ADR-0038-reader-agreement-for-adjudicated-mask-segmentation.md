# ADR-0038 — Reader agreement reporting for adjudicated segmentation masks

**Status:** Proposed for review  
**Date:** 2026-12-14  
**Scope:** E0.20 / ROI anatomy, BCQE tissue components and lesion contours  
**Intended use:** retrospective computational research only

## Context

ADR-0035 defines hash-bound independent reader masks, a final adjudicated mask and a task-specific annotation record. ADR-0037 defines a target-specific U-Net runner. A hash and a consensus mask prove file provenance, not annotation reproducibility. The MVP also needs descriptive evidence about how independent readers agree with each other and with the final adjudicated reference.

Agreement reporting must not leak reader, image or patient identifiers, must not inflate concordance by counting DICOM padding, and must remain separate from model performance endpoints.

## Decision

### 1. Preserve the independent reader masks

Every ANNOTATED mask artifact binds:
- at least two distinct pseudonymous reader IDs;
- the source-grid .npy mask for each reader;
- an individual byte SHA-256 for every reader file;
- the final adjudicated mask and its own SHA-256;
- a structured adjudication record with method, outcome and evidence hash.

The loader verifies the complete reader bundle and the consensus array. A single-reader artifact or duplicate reader identity is rejected.

### 2. Report two separate agreement estimands

For each annotated image-target pair, report:

**Pairwise reader agreement**
- exact pixel agreement for every distinct reader pair;
- class-specific Dice and IoU for every reader pair;
- reader-pair count and class-specific evaluable-pair denominators.

**Reader-to-consensus agreement**
- exact pixel agreement for each reader versus the final adjudicated mask;
- class-specific Dice and IoU for each reader versus that adjudicated mask;
- reader-comparison count and class-specific evaluable-reader denominators.

A class with no positive pixels in both masks has undefined Dice/IoU and is excluded from that class's mean denominator; it is not silently assigned 1.0.

### 3. Exclude invalid source pixels

Both agreement calculations receive the same valid-pixel mask as modality-domain normalization and segmentation loss. PixelPaddingValue/PixelPaddingRangeLimit and non-finite source values are excluded. Agreement is computed on the original DICOM source grid, before any tiling, crop, padding or augmentation.

### 4. Persist only privacy-minimized summaries

The U-Net run manifest and test-metrics artifact store aggregated summaries:
- annotated image count;
- reader-pair or reader-comparison count;
- mean exact pixel agreement after within-image pair averaging and equal image weighting;
- per-class mean Dice/IoU and defined-comparison denominators, with image and pair counts;
- descriptive limitations.

Do not persist reader HMACs, patient HMACs, image IDs, source filenames, DICOM UIDs or per-image agreement records in the aggregate dossier. Per-image agreement may be held in memory while constructing the summary but is not emitted.

### 5. Keep agreement separate from model evaluation

Reader agreement is reference-quality evidence, not a model metric. It does not enter the U-Net checkpoint-selection objective, does not replace Dice/IoU/sensitivity against the adjudicated mask, and does not authorize dataset admission on its own.

No universal agreement cutoff is introduced by this ADR. Any accept/reject threshold, reader-reconciliation rule or allowable disagreement tolerance must be declared in the task-specific annotation protocol before examining the relevant results. The adjudicated mask remains the protocol-defined consensus, not an independent gold standard.

### 6. Respect sealed-test access

Training and validation reader agreement can be summarized as their masks are loaded in their respective partitions. Test reader masks are first resolved only after the model checkpoint is selected and the one-time sealed-test receipt is claimed. A failed or partial test read does not reset that receipt.

## Consequences

- Annotation reproducibility becomes visible in each research dossier without conflating it with model accuracy.
- Padding pixels cannot inflate inter-reader agreement.
- Reader identity and image/patient identifiers are not written to the agreement summary.
- The same report format works for breast anatomy, tissue components and lesion contours, while class maps remain target-specific.
- Agreement summaries are descriptive; no clinical reference validity or external generalization is inferred.
- No real expert-mask dataset is currently admitted, so real inter-reader agreement values do not yet exist.

## Acceptance tests

1. Distinct reader files and hashes are required and verified.
2. Pairwise reader Dice/IoU are computed for each class with explicit denominators.
3. Reader-to-consensus Dice/IoU are computed independently from pairwise agreement.
4. DICOM padding is excluded from exact agreement, Dice and IoU.
5. Invalid valid-pixel masks and reader arrays on a different source grid are rejected.
6. Aggregate summaries do not contain reader IDs, image IDs or patient HMACs.
7. Reader agreement is recorded separately from validation/test model metrics.
8. Test reader masks are not opened until after one-time test receipt claim.
