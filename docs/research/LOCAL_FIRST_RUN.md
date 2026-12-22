# Local-first Mammo-MX density research: operator runbook

**Scope:** retrospective D1-D4 reader-density agreement research only. This runbook does not authorize clinical use, commercial use, diagnosis, malignancy training, or deployment.

> **IMPORTANT — legacy local-mirror path, NOT the 74.6 GB streaming architecture.** This supervisor profile requires a complete local `data_root` containing the extracted Mammo-MX DICOM source tree. It is not connected to a remote Mammo-MX ZIP/range provider. Do not use this runbook or `Prepare-OncoPrecisionResearch.ps1` for the dataset-size-independent workflow. Do not run `scripts/acquire_mammo_mx.py --all-cohorts`: it downloads the complete 13-archive release (74.6 GB compressed) and extracts the source locally. The canonical streaming target and exact implementation gaps are documented in `docs/integration/ONCOPRECISION_LAB_STREAMING_RECONCILIATION.md`.

## 1. Prepare the machine

Use Python 3.11+ and Windows PowerShell. Clone this repository and install the training extra:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev,training]"
```

This section documents the legacy local-mirror supervisor only. It assumes the complete source DICOM tree already exists on an external volume. It does not create that source tree and is not the temporary-download workflow.

For the intended 74.6 GB dataset-size-independent workflow, stop here. The Mammo-MX remote ZIP/range provider and its AIME/DataLoader handoff have not yet been implemented in `main`; use the reconciliation document as the current engineering authority. Do not run the all-cohorts acquisition command or bootstrap this local-mirror configuration as a substitute.

## 2. Complete the DatasetRecord and evidence dossier

Edit these files outside the repository:

- `%LOCALAPPDATA%\OncoPrecision\governance\mammo-mx.dataset-record.json`
- `%LOCALAPPDATA%\OncoPrecision\governance\mammo-mx-density-evidence.json`

The DatasetRecord must be based on the exact downloaded release and the actual rights-holder/institutional documents. Resolve, at minimum:

- exact source version and source integrity;
- license identity/reference and rights holder;
- explicit permitted academic research scope and redistribution restrictions;
- responsible institutional intake party;
- local institutional authorization and its dated documentary reference;
- consent and ethics determination (APPROVED or documented NOT_APPLICABLE; never assume);
- privacy/de-identification review and its actual evidence.

Run the admission explainer after editing the DatasetRecord; it lists missing academic requirements and shows the separate commercial-use declaration without modifying the record:

```powershell
oncoprecision-admission "$env:LOCALAPPDATA\OncoPrecision\governance\mammo-mx.dataset-record.json"
```

Exit code 0 means the academic DatasetRecord gate is satisfied; 1 means review/blocking remains; 2 means the record is invalid. This is a contract evaluator, not documentary authentication.

The four density evidence booleans may be set to literal `true` only after a responsible reviewer checks the underlying documents: `rights_and_license_reviewed`, `local_authorization_approved`, `privacy_and_deidentification_reviewed`, and `density_label_semantics_verified`. Add concise documentary references in the notes. These booleans are operator attestations; software does not authenticate signatures or institutional authority. If any evidence is unknown, leave it false and the run must remain BLOCKED.

Academic admission does not imply commercial permission. Commercial use remains UNKNOWN unless separately and explicitly authorized by the rights holder. Do not change the commercial field to ALLOWED based on CC BY alone without reviewing attribution, database rights, third-party content, source terms and intended use.

## 3. Review and freeze the protocol

Review `protocols\mammo-mx-density-protocol.DRAFT.json` against the research question, source labels, split design, calibration holdout, sealed test policy and stop conditions. The task predicts source reader density D1-D4. It does not predict BI-RADS B0-B6, lesion pathology, malignancy or tissue segmentation.

Only after the PI/institution has reviewed and approved the protocol, create the immutable local copy. Supply the real approver role/name and a traceable approval-record reference:

```powershell
python scripts/freeze_density_protocol.py `
  --draft "$env:LOCALAPPDATA\OncoPrecision\protocols\mammo-mx-density-protocol.DRAFT.json" `
  --output "$env:LOCALAPPDATA\OncoPrecision\protocols\mammo-mx-density-protocol.frozen.json" `
  --approved-by "REAL APPROVER / ROLE" `
  --freeze-record-reference "INSTITUTIONAL DOCUMENT ID OR CONTROLLED RECORD" `
  --repo-root .
```

The freezer records the supplied approval reference; it does not authenticate the underlying approval. Never fabricate an approver or record identifier.

## 4. Validate before training

```powershell
pytest
ruff check --select E4,E7,E9,F src tests
oncoprecision-supervisor run --config "$env:LOCALAPPDATA\OncoPrecision\local-supervisor.json" --once
```

The first run is a preflight unless every gate is complete. Expected blockers are explicit and fail-closed. The supervisor verifies the source acquisition manifest, audits source metadata and DICOMs, checks dataset-manifest hashes and patient HMAC linkage, generates patient-grouped partitions, checks the frozen protocol and compatibility/adapter registries, and only then dispatches the existing density trainer.

When the gates pass, the density campaign trains locally. Outputs are under `%LOCALAPPDATA%\OncoPrecision\runs\`; campaign state and the hash-chained ledger are under `state\`. Inspect:

```powershell
oncoprecision-supervisor status --config "$env:LOCALAPPDATA\OncoPrecision\local-supervisor.json"
oncoprecision-supervisor verify-ledger --config "$env:LOCALAPPDATA\OncoPrecision\local-supervisor.json"
```

For continuous polling, omit `--once`; stop with Ctrl+C. Retries are bounded by `max_attempts`. A changed source, dataset manifest, split, protocol, governance record, training parameter or code commit changes the campaign fingerprint and creates a distinct campaign.

## 5. Interpretation and release boundaries

- A completed run is a research artifact, not a clinically deployable model.
- A single dataset/internal split does not establish external validity.
- D1-D4 source reader labels are not histopathology and are not tissue masks.
- Malignancy remains blocked until exact patient/lesion/specimen/pathology linkage is separately audited and admitted.
- Do not use test results for model selection or repeat sealed-test evaluation after inspecting outcomes.
- Institutional/ethics/legal approval remains a human responsibility. Software flags are not legal authorization.

## Troubleshooting

- `DATASET_GOVERNANCE_NOT_ACCEPTED`: complete and independently review the DatasetRecord; do not weaken the gate.
- `EXTERNAL_GOVERNANCE_EVIDENCE_MISSING`: resolve the named dossier items from source documents.
- `IDENTITY_KEY_MISSING_OR_TOO_SHORT`: reopen PowerShell after bootstrap or restore the user environment variable securely.
- `MAMMO_MX_FULL_COHORT_ARCHIVES_MISSING`: restore the complete release and verify acquisition manifest coverage.
- `REAL_TRAINING_REQUIRES_FROZEN_PROTOCOL`: perform PI review and freeze the protocol outside the repository.
- `TASK_NOT_EXECUTABLE` / compatibility block: inspect the canonical task compatibility and adapter registries; do not bypass them.
