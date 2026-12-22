# Local-first Mammo-MX density research: operator runbook

**Scope:** retrospective D1-D4 reader-density agreement research only. This runbook does not authorize clinical use, commercial use, diagnosis, malignancy training, or deployment.

## 1. Prepare the machine

Use Python 3.11+ and Windows PowerShell. Clone this repository and install the training extra:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev,training]"
```

Place the complete, lawfully obtained Mammo-MX release in a directory outside the Git repository. It must contain `Metadata.csv`, `mammo_mx_acquisition_manifest.json`, the complete B0-B6 source archive coverage and the DICOM source tree expected by the acquisition manifest. Do not commit source images, metadata, authorization documents, keys, local configuration, model weights or patient-level outputs.

From the repository root:

```powershell
.\scripts\windows\Prepare-OncoPrecisionResearch.ps1 -DataRoot "D:\Mammo-MX"
```

The bootstrap creates a private workspace under `%LOCALAPPDATA%\OncoPrecision`, copies governance/protocol templates, creates a local supervisor config and generates a 256-bit HMAC identity key in the current Windows user's environment. It does not download data, assert approvals, or accept the dataset.

### Acquire and verify the full public source release

The repository already includes a source-specific acquisition tool. Its default is intentionally only B0 (a pilot), which is insufficient for the full-cohort density campaign. After reviewing the source license and local storage capacity, acquire the complete B0-B6 release outside Git:

```powershell
python scripts/acquire_mammo_mx.py --all-cohorts --data-root "D:\Mammo-MX"
```

The tool verifies the Zenodo record identity, version, declared CC BY 4.0 license, published source checksums, metadata schema and archive extraction safety; it writes the acquisition manifest required by the supervisor. Full-cohort mode downloads 13 ZIP archives (the source tool documents 74.6 GB compressed); extraction requires additional disk capacity. Do not run this on a volume without sufficient free space. The acquisition script reports acquisition only, not governance admission or training eligibility. The bootstrap below must use the exact same data-root path.

For a metadata/source-manifest-only inspection, do not substitute the default B0 pilot for full-cohort coverage; the density supervisor will block it.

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
