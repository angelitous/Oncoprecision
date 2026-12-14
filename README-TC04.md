# TC04 — Tissue & Quantitative Characterization

This source package is the executable research baseline for Module 04. The controlled Colab notebook embeds the same versioned source modules.

## Current executable scope

- BCQE prototype and FCM intensity-pattern partitioning.
- Mammo-MX B0 deterministic pilot, grouped by patient before image selection.
- HMAC-pseudonymized subject keys; original patient identifiers, ImageID and source filenames are not exported.
- FCM run-seed and small-intensity-perturbation stability diagnostics.
- Output maps, membership arrays, entropy/ambiguity maps, run manifest and resumable checkpoint.

## Scientific boundary

FCM cluster IDs are arbitrary unsupervised partitions ordered by normalized intensity. They are not fat, fibroglandular tissue, histology, or a pixel-level reference standard. The pilot has no expert tissue masks; it reports internal stability only and does not estimate anatomical accuracy. B0 is a single BI-RADS stratum and does not represent the full Mammo-MX cohort.

## Running tests

```bash
python -m pip install -r requirements-tc04.txt
python -m unittest tests.test_core tests.test_environment_simulation tests.test_nvce_mlle tests.test_fcm tests.test_b0_pipeline -v
```

## Running B0 in Colab

1. Add a persistent Colab Secret named `OP_SUBJECT_HMAC_KEY` containing at least 32 random bytes. Keep the same secret between sessions; never commit it or include it in result archives.
2. Set `ONCOPRECISION_CODE_COMMIT` to the pinned source revision. The notebook sets this value for the execution.
3. Run the controlled notebook and select the B0 pilot. The workflow downloads only `B0.zip` and `Metadata.csv`, verifies the publisher MD5 values, and processes all available views for a deterministic sample of five pseudonymized patients by default.
4. Download the generated `TC04_B0_FCM_results.zip` before closing the ephemeral runtime.

The HMAC token is a stable pseudonym, not anonymization. Keep source data and the secret under the dataset's access and governance terms.

## Not yet implemented / blocked by references

- NVCE feature-catalogue completion and feature-level stability registry.
- MLLE validation against calibrated geometric phantoms and expert/adjudicated masks.
- TissueSeg training: blocked until a tissue-class ontology and expert pixel masks are created and audited.
- Density D1–D4 ordinal model and multi-reader concordance analysis.
- Module 05 Experiment Registry adapter and immutable experiment manifests.

These stages must not be represented as completed by this B0/FCM increment.