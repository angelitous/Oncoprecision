# Local automated workflow and Lab reference integration

**Status:** implemented as a local orchestration increment; downstream model pathways remain governed by their canonical experiment and evidence gates.

## 1. Objective

Provide one local command that runs the canonical dataset intake and then independently verifies the completed run. The command is an orchestration layer over existing OncoPrecision components; it is not a replacement DICOM stack or a second registry.

The workflow uses the repository's existing:

- `DatasetRecord` and `DatasetRegistryStore` for declared dataset governance.
- `ingest_directory` for deterministic source inventory, content hashing and internal identity linkage.
- `read_dicom`, `stored_representation` and `derive_modality_representation` for supported 2D mammography ingestion and explicit pixel representations.
- `profile_image`, technical QC, scanner characterization and the QC report aggregator.
- `persist_pixel_representations`, study dossiers and the run-integrity manifest.
- `verify_run` for independent post-run verification against the source directory.

No dataset is downloaded. No cloud storage is used. DICOM source files, decoded representations, SQLite registries and reports remain on the local filesystem selected by the operator.

## 2. Command

Set `ONCOPRECISION_IDENTITY_KEY` in the local process environment to a stable secret of at least 32 UTF-8 bytes. Keep it in an institution-approved local secret store; do not put it in command-line arguments, source control, logs or the dataset record. The same protected key version must be used when consistent internal pseudonyms across runs are required.

Preflight only; no DICOM pixels are decoded and no files are written:

```bash
oncoprecision local-run \
  --input-dir /secure/mammography/incoming \
  --dataset-record /secure/governance/dataset-record.json \
  --registry /secure/state/datasets.sqlite3 \
  --output-dir /secure/research-runs/intake-2026-12-22 \
  --repo-root /opt/oncoprecision \
  --preflight-only
```

Execute intake and independently verify the resulting run:

```bash
oncoprecision local-run \
  --input-dir /secure/mammography/incoming \
  --dataset-record /secure/governance/dataset-record.json \
  --registry /secure/state/datasets.sqlite3 \
  --output-dir /secure/research-runs/intake-2026-12-22 \
  --repo-root /opt/oncoprecision \
  --identity-key-env ONCOPRECISION_IDENTITY_KEY \
  --identity-key-version HOSPITAL_LOCAL_KEY_V1 \
  --emit-contracts \
  --contract-evidence-json /secure/governance/contract-evidence.json
```

`--emit-contracts` is optional. A structural contract pass never grants dataset rights or bypasses the canonical Data Catalog.

The command:
1. Validates the local dataset record, key availability, source files and path boundaries without reading DICOM pixel data.
2. Rejects symlinks in the source tree, output/registry collisions, output inside the source tree and raw output inside the software repository.
3. Calls the existing canonical `intake` command in-process.
4. Calls `intake verify-run` against the same source directory.
5. Writes a small workflow summary beside the run directory, not inside the integrity-sealed run.

The detailed intake artifacts and `run_integrity_manifest.json` remain under the selected `--output-dir`. The summary is written to `<output-dir-name>.workflow.json` unless `--workflow-report` is supplied. It contains no raw patient identifier, identity key or source-directory path.

## 3. Exit states

| Exit code | Workflow status | Meaning |
|---:|---|---|
| 0 | `VERIFIED` | Intake completed and the independent integrity verifier passed; the dataset admission gate is `PASS`. |
| 2 | `PREFLIGHT_PASS` | Preflight only; nothing was decoded or written. |
| 2 | `VERIFIED_GOVERNANCE_BLOCKED` | The run artifacts verify, but rights/ethics/consent/privacy evidence did not admit pixel processing. |
| 2 | `VERIFIED_WITH_REVIEW` | Integrity passed, but the intake/QC result includes review or abstention. |
| 2 | `VERIFIED_WITH_WARNINGS` | Integrity passed with an intake or contract warning. |
| 1 | `FAILED` | Intake did not produce a final report or independent verification failed. |

A technically verified run is not a clinical validation or approval for clinical use. The workflow does not authenticate approval documents; it evaluates the structured evidence recorded in `DatasetRecord`.

## 4. ZIP architecture crosswalk

The ZIP is treated as a reference implementation and test/evidence package, not as a new runtime to copy into `src/oncoprecision`. The package modules are duplicates of flat files already present in the repository's older root layout, while the canonical runtime branch has a different, more mature package structure. The integration rule is **reuse canonical authority; adapt contracts; do not create parallel sources of truth**.

| ZIP capability | Canonical integration decision |
|---|---|
| `dicomio` | Reuse `oncoprecision.dicom.reader` and versioned `dicom.representations`; do not add a second pixel decoder. |
| `qc` and image profiling | Reuse `oncoprecision.qc`, `domain.profile` and `pipeline`. |
| scanner/physics descriptors | Reuse the canonical scanner and phantom/IEC QA modules; keep physical PASS/FAIL dependent on traceable acquisition and approved criteria. |
| `patterns.fcm` | Reuse `oncoprecision.anatomy.fcm` for the FCM primitive; do not interpret memberships as calibrated probabilities or tissue labels. |
| `features` / NVCE | Reuse the canonical feature contract and `oncoprecision.features.nvce`; verify descriptor units/domain and the applicable feature protocol before use. |
| `anatomy` / ROI | Reuse `oncoprecision.anatomy.roi_candidate` only as a candidate generator. Foreground polarity must be declared and anatomical review remains required. |
| `detection` | Reuse the canonical spatial manifest, patient split, Faster R-CNN trainer, FROC evaluation and sealed-test lifecycle. The ZIP detector is not a replacement trainer. |
| `registry` and `experiments` | Reuse the canonical append-only `ExperimentRegistry`, immutable manifests, verified bundles, execution receipts and result evidence. The ZIP local registry is test/reference-only. |
| `storage` | Reuse canonical dataset streaming/catalog and artifact lifecycle. Do not create a second cache, asset catalog or durable checkpoint archive. |
| `composition` / BCQE and `measurements` / MLLE | Keep as research specifications until their measurands, inputs, geometry, references and output schemas are explicitly mapped to canonical contracts. |
| `pathology` / LBSCR | Do not activate from the ZIP. Lesion-to-specimen linkage, review, final reports and benign follow-up require an audited cohort and a dedicated protocol. |
| ZIP `experiments.py` and sample report | Synthetic software demonstration only. Never register its synthetic metrics as real-cohort evidence or clinical performance. |

## 5. Deliberately not automated

`local-run` is the safe local acquisition/QC/verification envelope. It does not automatically train a model or open a sealed test. Those actions require a separate pathway-specific experiment bundle with admitted source/task compatibility, patient-level split audit, frozen protocol, frozen endpoints and the canonical experiment registry.

In particular:
- Reader density is not a pixel-level tissue mask.
- A box annotation is not a contour.
- FCM membership is not tissue probability.
- ROI must not suppress full-field detection.
- Scanner/image QC is not diagnostic quality assurance.
- Malignancy remains blocked until lesion-linked histopathology has passed its own governance and linkage audit.

## 6. Verification boundary

Unit tests for this supervisor exercise path safety, key handling, governance blocking, command ordering and independent-verification failure. The repository CI suite remains responsible for full-package tests, static analysis, typing/security checks and distribution smoke tests.

A successful `local-run` proves that this local intake run is structurally reproducible and its persisted artifacts match the verifier's rules. It does not establish pixel-decoder interoperability for every vendor transfer syntax, expert anatomical agreement, IBSI conformity, scanner DQE conformity, model performance or clinical validity.
