# TC04 — Tissue & Quantitative Characterization

This source package is the executable research baseline for Module 04. The controlled Colab notebook embeds the same versioned source modules.

## Current executable scope

- BCQE prototype and FCM intensity-pattern partitioning.
- Mammo-MX B0 deterministic pilot, grouped by patient before image selection.
- HMAC-pseudonymized subject keys; original patient identifiers, ImageID and source filenames are not exported.
- FCM B0 intensity-only baseline, run-seed and perturbation stability diagnostics.
- NVCE versioned first-order/local-feature catalogue, partition occupancy features, and single-image robustness protocol.
- MLLE typed 2D mask and bounding-box measurements with explicit PixelSpacing validation and geometric phantoms.
- D1-D4 cumulative-link ordinal reader-concordance baseline with CC/MLO breast-level aggregation.
- TissueSeg expert-ontology/mask intake, inter-reader agreement and nnU-Net eligibility gate.
- Output maps, membership arrays, entropy/ambiguity maps, versioned result envelopes, NVCE feature tables, patient-group manifests, Module 05 outbox events and resumable checkpoints.

## Scientific boundary

FCM cluster IDs are arbitrary unsupervised partitions ordered by normalized intensity. They are not fat, fibroglandular tissue, histology, or a pixel-level reference standard. The pilot has no expert tissue masks; it reports internal stability only and does not estimate anatomical accuracy. B0 is a single BI-RADS stratum and does not represent the full Mammo-MX cohort.

## Running tests

```bash
python -m pip install -r requirements-tc04.txt
python -m unittest tests.test_core tests.test_environment_simulation tests.test_nvce_mlle tests.test_fcm tests.test_b0_pipeline tests.test_nvce tests.test_mlle tests.test_experiment_adapter tests.test_density tests.test_tissueseg tests.test_schemas tests.test_b0_runner tests.test_module_integration -v
```

## Running B0 in Colab

Use the dedicated notebook [`notebooks/TC04_B0_FCM_Reproducible_Pilot.ipynb`](../blob/feat/tc04-bcqe-fcm-b0-pipeline/notebooks/TC04_B0_FCM_Reproducible_Pilot.ipynb). It checks out a pinned source commit, installs the TC04 dependency set, loads the persistent HMAC key from Colab Secrets, runs the B0 pilot, visualizes cluster/membership/entropy maps, and downloads the result ZIP.

1. Add a persistent Colab Secret named `OP_SUBJECT_HMAC_KEY` containing at least 32 random bytes. Keep the same secret between sessions; never commit it or include it in result archives.
2. Open the dedicated notebook in Colab and run its cells in order. It downloads only `B0.zip` and `Metadata.csv`, verifies the publisher MD5 values, and processes all available views for a deterministic sample of five pseudonymized patients.
3. Download the generated `TC04_B0_FCM_results.zip` before closing the ephemeral runtime.

The HMAC token is a stable pseudonym, not anonymization. Keep source data and the secret under the dataset's access and governance terms.

## Remaining scientific validation and execution gates

- NVCE population-level feature robustness estimates require independent patient cohorts and a repeated acquisition/perturbation design.
- MLLE reference-mask/reader measurement agreement on real annotated regions remains required.
- TissueSeg model training: implementation gate exists; execution remains blocked until expert tissue masks from a radiologist-approved ontology are supplied.
- Density model training/evaluation: ordinal baseline exists; real training still requires the full eligible cohort, reader references and patient-disjoint splits.
- Module 05 live registration remains pending a concrete registry API/client; a local idempotent outbox event, a validated receipt contract, and a `LOCAL_RESTRICTED` privacy gate are implemented.

The implementation includes executable research baselines and engineering tests. It does not yet include a real B0 Colab run, real-cohort density training, expert tissue masks, anatomical FCM validation, or live Module 05 registry registration.

The latest validated TC04 code revision `476db3fd59d1d8f3f0c44e92e695af4fa6d1c1db` passed **78 tests** in **2.03 seconds** on both [push CI run 49382638115](https://github.com/angelitous/Oncoprecision/actions/runs/49382638115) and [pull-request CI run 49382651994](https://github.com/angelitous/Oncoprecision/actions/runs/49382651994). The expanded suite includes the aggregate-only B0 publication gate, processed-patient threshold, pseudonym-format validation, duplicate-image rejection, completed-result restriction, report/result counter consistency, HMAC preflight and AIME downloader runtime bootstrap. The optional Gradio presentation test is not part of the core engine CI environment; the dedicated B0 notebook uses the tested pipeline modules. Its real Colab execution still requires the user-created `OP_SUBJECT_HMAC_KEY` secret.

## Real-data B0 execution through GitHub Actions

An activation-ready manual workflow template is stored at `docs/operations/workflows/tc04-real-b0-pilot.yml`. It reuses the existing Zenodo downloader and secure B0 extraction path, validates the publisher checksums, runs the deterministic patient-level pilot, validates every TC04 result envelope and the aggregate-summary schema, and generates an aggregate-only report. It is deliberately not an active workflow yet.

This repository is public. Therefore, the workflow **does not upload patient-level maps, DICOMs, result envelopes, pseudonymous subject keys, image hashes, source filenames, or the HMAC secret**. It uploads only `tc04_b0_aggregate_summary.json`, and publication requires at least five distinct patients with successfully processed `COMPLETED` image results (not merely five selected patients); the summary records selected and processed patient counts. The runner also rejects malformed HMAC subject keys, duplicate image hashes, and run-report/result-count mismatches. Artifact retention is seven days. Per-patient maps remain in the ephemeral runner and can be inspected through the controlled Colab workflow instead.

### One-time repository configuration

1. Generate a random secret locally, for example with `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
2. In GitHub, open **Settings → Secrets and variables → Actions → New repository secret**. Name it `OP_SUBJECT_HMAC_KEY` and paste the generated value. Do not paste it in chat, source code, notebook output, issues, or logs. Use the same persistent key across executions when stable pseudonyms are required.
3. Under **Settings → Secrets and variables → Actions → Variables**, create `TC04_ENABLE_REAL_B0_RUN` with value `true`. This is an explicit opt-in for a potentially long external-data job.
4. After TC04 is integrated into the repository's default branch (`main`), copy the template to `.github/workflows/tc04-real-b0-pilot.yml` in a follow-up change. Then open **Actions → TC04 real Mammo-MX B0 pilot → Run workflow** and select a sample size of 5 or 10 patients.

**Branch prerequisite:** PR #16 currently targets `sprint/S1`, while the repository default branch is `main`. GitHub exposes `workflow_dispatch` only after the workflow is installed on the default branch. This PR therefore carries an activation-ready template, not an active Actions workflow.

The job validates the secret length without printing its value. If the opt-in variable is absent or false, the job is skipped and no dataset is downloaded. A partial execution is marked `PARTIAL` only when at least five distinct patients still contribute successfully processed results; otherwise the aggregate is blocked and no summary artifact is emitted. The action does not claim clinical validation, anatomical accuracy, density-model training, TissueSeg training, or live Module 05 registration.

## Cross-module integration readiness

- **Modules 01–03 → TC04:** normalized input contract `OP-TC04-UPSTREAM-INPUT` and consumer adapter are implemented in `schemas/tc04-upstream-input.v1.schema.json` and `bcqe/integration.py`. Tests cover image/ROI integrity, QC acceptance, physical geometry, MLO pectoral handling, candidate source binding and candidate geometry.
- **No live upstream APIs are claimed.** The inspected base revision does not provide executable Module 01/02/03 service clients. The adapter is the stable translation boundary for those future clients.
- **Standalone B0 remains standalone.** Its result explicitly records Module 02 QC as `NOT_RUN`, an automatically generated ROI, and MLO review warnings. It does not pass the strict integrated Module 02 gate.
- **TC04 → Module 05:** the event remains local-outbox first. Live registration requires a `LOCAL_RESTRICTED` client and a schema-valid receipt that echoes the exact idempotency key and experiment ID. No central/cloud transfer of pseudonymous patient-linked events is enabled.
- **Governance:** integration contracts are engineering evidence only. They do not close G0–G6, authorize training, or establish clinical validity.
