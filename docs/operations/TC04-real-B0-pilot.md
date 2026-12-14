# TC04 real-data B0 pilot — operations and release gates

## Workflow

Template: `docs/operations/workflows/tc04-real-b0-pilot.yml`

Execution trigger after activation: manual `workflow_dispatch` only. The template is deliberately stored outside `.github/workflows` while the code is integrated into `sprint/S1`; it is not an active Actions workflow on this branch.

The manual-dispatch job is gated by both `github.event_name == workflow_dispatch` and the repository Actions variable `TC04_ENABLE_REAL_B0_RUN=true`. The data job also requires the Actions secret `OP_SUBJECT_HMAC_KEY` to contain at least 32 UTF-8 bytes. The value is checked for length only and is never printed.

### Setup

Generate a random value locally:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Store it as the repository Actions secret `OP_SUBJECT_HMAC_KEY`. Do not commit it, print it, pass it as a workflow input, or paste it into a chat. Keep the same value across repeated runs when the same pseudonymous subject mapping is required.

Set repository Actions variable:

```text
TC04_ENABLE_REAL_B0_RUN=true
```

The repository is public. Keep the output boundary aggregate-only. Never upload the B0 archive, Metadata.csv, extracted DICOMs, per-image result JSON, feature tables, maps, source-label CSV, patient-group manifest, or HMAC key as workflow artifacts.

### Execution

After TC04 is integrated into the repository default branch `main`, copy the template to `.github/workflows/tc04-real-b0-pilot.yml` in a follow-up change. Once that file exists on `main`:

1. Open Actions → TC04 real Mammo-MX B0 pilot.
2. Select sample size 5 or 10.
3. Run the workflow.
4. Inspect the job result and download `tc04-b0-aggregate-summary` only.

The job downloads only `B0.zip` and `Metadata.csv` from the official record through the existing downloader, verifies the Zenodo file metadata and the hard-coded B0/metadata MD5 values, safely extracts DICOM-like members, and runs the existing TC04 B0 path. The pilot selects complete available views for a deterministic sample of patients, requiring a persistent HMAC secret.

The workflow uploads one aggregate JSON summary only. It contains cohort counts, image-level means for FCM stability and NVCE features, cluster occupancy means, provenance, and scientific limitations. It contains no subject keys, image keys, source filenames, or per-patient results. Aggregate publication is blocked unless at least five distinct patients have successfully processed image results; five merely selected patients are not sufficient. The summary reports both selected and successfully processed patient counts. Artifact retention is seven days.

## Branch/default-branch limitation

The current TC04 PR targets `sprint/S1`; the repository default branch is `main`. GitHub's manual `workflow_dispatch` trigger requires the workflow file to exist on the default branch. This branch includes only the activation-ready template. The template must be copied into `.github/workflows` after the code is promoted to `main`; it cannot be dispatched directly from this PR.

## Failure semantics

- Missing/short HMAC secret: fail before downloading.
- Opt-in variable not set to literal `true`: job is skipped; no downloads occur.
- Zenodo metadata, byte-count or MD5 mismatch: stop before image processing.
- No valid DICOM/results: fail; no summary artifact is produced.
- Partial image processing: if at least five distinct patients still have successfully processed results, the summary status is `PARTIAL`, the workflow fails, and only the aggregate summary is retained. If fewer than five distinct patients remain, publication is blocked and no summary artifact is emitted.
- Schema-invalid result envelope: fail closed before aggregation.
- No live Module 05 registration is attempted.

## Scientific and privacy limits

- B0 is one BI-RADS stratum and cannot establish performance over the complete Mammo-MX cohort.
- FCM outputs remain unsupervised intensity-ranked partitions, not anatomical tissue segmentation.
- ARI and entropy describe partition reproducibility/ambiguity, not anatomical accuracy.
- Automatic breast ROI and MLO pectoral handling require visual review.
- NVCE outputs are aggregate image descriptors; no clinical feature validation is claimed.
- The workflow does not train Density, U-Net, or nnU-Net models.
- HMAC is pseudonymization, not anonymization.
- Patient-level maps and outputs stay in the ephemeral runner. Use the controlled Colab notebook when per-image visual inspection and local result archives are required.
