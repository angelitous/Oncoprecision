# Local autonomous research training and calibration

**Scope:** local retrospective research only. This is a governed research workflow, not a clinical decision-support or medical-device workflow.

## What is automated

The local supervisor connects the canonical OncoPrecision components:

1. Reads a strict local configuration and a DatasetRecord.
2. Requires external institutional governance attestations before mammography pixel audit.
3. For Mammo-MX D1-D4, checks full archive coverage, source metadata/acquisition hashes, AIME image hashes and patient pseudonyms. A partial B0-only archive is not training-eligible.
4. Creates or verifies deterministic patient-grouped train / validation / sealed-test partitions.
5. Carves a second, patient-disjoint calibration holdout out of the validation patients. One subset is used for checkpoint selection and a separate subset is used only for probability calibration.
6. Calls the existing task-specific trainer. For density it trains the existing BCQECNN baseline, selects the checkpoint on model-selection validation, fits scalar temperature scaling on the disjoint calibration holdout, freezes both, then accesses the sealed test exactly once.
7. Stores model/checkpoint/calibration/evaluation/run-manifest artifacts locally and writes a campaign report.
8. Records campaign fingerprints, attempts, leases, retry outcomes and a local hash-chained event history in SQLite. Repeated cycles do not repeat an already completed campaign with the same fingerprint.

The supervisor never downloads datasets, calls a cloud training service, or places medical images/checkpoints in Git. It does not automatically promote an artifact into clinical service.

## Pathway-specific behaviour

| Task | Automatic behaviour | Calibration / promotion |
|---|---|---|
| Mammo-MX reader density D1-D4 | Full source audit, patient split, BCQECNN training, separate validation calibration holdout, one sealed test evaluation | Temperature scaling only when minimum calibration support is met. Candidate remains pending canonical Experiment Registry verification and independent review. |
| BCQE FCM B0/B1 | Calls canonical unsupervised FCM pipeline if its own governance, compatibility and frozen protocol checks pass | Not a probability classifier. No probability calibration. Output remains exploratory memberships, not tissue truth. |
| Detection | Calls canonical detector only when source spatial manifest, patient split, source compatibility and frozen protocol are admissible | No general-purpose calibration adapter is activated by this supervisor. Candidate remains pending independent review. |
| ROI / supervised tissue / lesion segmentation | Calls canonical mask trainer only with the required adjudicated mask manifest and task-specific protocol | No production promotion or clinical interpretation. |
| Histopathology / malignancy | Not included in the supervisor task allowlist | Remains blocked by the canonical compatibility and pathology-linkage rules. |
| Physics / equipment QA | Not a model-training task | Requires traceable phantom acquisition and qualified physicist review; it is not learned from mammography labels. |

## Calibration contract

The D1-D4 trainer uses a patient-level split with four logical groups:

- **TRAIN:** gradient updates.
- **VALIDATION_MODEL_SELECTION_SUBSET:** checkpoint selection, early stopping and learning-rate scheduling.
- **VALIDATION_CALIBRATION_HOLDOUT:** scalar temperature fitting only. These patients are disjoint from model-selection patients.
- **SEALED TEST:** not read until the checkpoint and temperature are frozen; one evaluation per dataset/split control receipt.

The calibration helper rejects any partition other than VALIDATION_CALIBRATION_HOLDOUT. If the holdout has fewer than 10 patients, fewer than 20 images, insufficient class coverage, invalid probabilities or mismatched provenance hashes, the calibrator uses the identity transform and reports NOT_CALIBRATED_INSUFFICIENT_VALIDATION_COHORT. A non-improving fit also retains the identity transform and is not promotable.

The calibration report is bound to SHA-256 values for the dataset manifest, patient split, model checkpoint, frozen protocol and calibration patient set. Scalar temperature scaling adjusts confidence; it does not improve ranking, representation learning or external-domain generalization. Calibration must be reassessed after a dataset-version, scanner-domain, prevalence, preprocessing, model or protocol change.

## Required human/institutional evidence

For the Mammo-MX D1-D4 path, the local JSON evidence file has four externally reviewed gates:

- rights_and_license_reviewed
- local_authorization_approved
- privacy_and_deidentification_reviewed
- density_label_semantics_verified

Only a responsible institutional reviewer may set these to literal JSON true, after checking the underlying evidence. The supervisor computes the remaining technical gates itself after the audit and split checks:

- source_integrity_verified
- patient_linkage_verified
- patient_grouped_partition_verified

The JSON file is an operator attestation, not an authenticated approval. The application does not establish that an ethics approval, consent, license, DUA or institutional authorization document is genuine. A missing/false gate causes a BLOCKED result **before the pixel audit begins**.

## Local Windows setup

Use a dedicated local folder outside the Git repository for data, local state, frozen protocol copies and runs. Example:

~~~text
D:\Mammo-MX\                         # source archives and extracted DICOMs
D:\OncoPrecision\governance\         # local record, evidence, frozen protocol
D:\OncoPrecision\state\              # SQLite supervisor ledger and split manifest
D:\OncoPrecision\runs\               # checkpoints, metrics, calibration, reports
C:\Users\<user>\Oncoprecision\       # source code only
~~~

Install the package in a virtual environment. PyTorch is intentionally optional; choose a CPU or CUDA build that matches the local hardware and approved institutional environment.

~~~powershell
cd C:\Users\<user>\Oncoprecision
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev,training]"
~~~

For a CPU-only installation, use the PyTorch CPU wheel index and pin compatible Torch/TorchVision versions as in the repository's model-smoke workflow. Do not install a CUDA build unless its runtime and driver are supported by the host.

## Prepare the real Mammo-MX D1-D4 run

1. Place the complete licensed source acquisition and its verified acquisition manifest in the local data folder. The entire cohort coverage required by the source audit must be present; B0 alone is a pilot and is not trainable.
2. Copy `examples/mammo-mx-dataset-record-template.json` outside Git. Complete its exact source version, license, rights holder, permitted use, consent/ethics applicability, de-identification state, local authorization reference and responsible intake attribution. Obtain an ACCEPTED DatasetRecord under the institution's governance process; the template intentionally starts in PENDING/UNKNOWN and cannot admit a dataset.
3. Copy `examples/mammo-mx-density-evidence-template.json` outside the repository. A reviewer records the four external gate booleans only after independently reviewing their evidence.
4. Review `docs/research/pathways/bcqe-composition/DENSITY_AGREEMENT_PROTOCOL.json`. It is a DRAFT. Do not change it to FROZEN in Git to simulate an approval.
5. When a genuine institutional approval and protocol freeze exist, create an external frozen copy using:

~~~powershell
python scripts/freeze_density_protocol.py --draft docs/research/pathways/bcqe-composition/DENSITY_AGREEMENT_PROTOCOL.json --output D:\OncoPrecision\governance\mammo-mx-density-protocol.frozen.json --approved-by "<responsible protocol approver>" --freeze-record-reference "<institutional approval / protocol registration reference>"
~~~

The command records the approver and external reference; it does not authenticate them. The frozen copy is written outside Git and is hash-bound to each training run.

6. Copy examples/local-training-supervisor.config.example.json outside Git and edit its local paths. Do not put a secret in the JSON file.
7. Generate a high-entropy identity key in an institution-approved local secret manager or user-scoped environment store. Expose it to the process as ONCOPRECISION_IDENTITY_KEY (minimum 32 UTF-8 bytes). Use the same protected key/version for stable internal pseudonyms. Never commit it, place it in a dataset manifest, or pass it as a command-line argument.

### Read-only preflight (run this first)

Before running the supervisor, execute its read-only preflight:

~~~powershell
python -m oncoprecision.training.supervisor preflight --config D:\OncoPrecision\governance\local-training-supervisor.json
~~~

A blocked result exits with code 2 and lists the exact missing gates. A `PREFLIGHT_PASS` means only that the local DatasetRecord, four external attestations, identity-key availability, B0-B6 archive hashes/scope and frozen-protocol receipt passed this preliminary check. It does **not** mean the images passed AIME, metadata/patient linkage was reconciled, or training is authorized.

The preflight does not instantiate the SQLite CampaignLedger, invoke AIME, decode DICOM pixels, create manifests/splits or write run artifacts. It reports `aime_invoked=false`, `pixel_data_decoded=false`, `campaign_ledger_created=false` and `training_started=false`. It reads the acquisition ZIP files only to verify the declared source hashes and cohort scope. Governance JSON values remain operator attestations and are not authenticated by the software.

Only after a `PREFLIGHT_PASS`, explicitly authorize the next source-audit stage by running one supervised cycle:

~~~powershell
python -m oncoprecision.training.supervisor run --config D:\OncoPrecision\governance\local-training-supervisor.json --once
python -m oncoprecision.training.supervisor status --config D:\OncoPrecision\governance\local-training-supervisor.json
python -m oncoprecision.training.supervisor verify-ledger --config D:\OncoPrecision\governance\local-training-supervisor.json
~~~

The one-shot `run` may start the canonical AIME source/pixel audit after the human gates pass. It remains blocked from model training until the full source audit, patient linkage, manifest, task compatibility, patient-grouped split and all protocol requirements pass. A `PREFLIGHT_PASS` is never a training authorization.

### Install as a Windows logon task

After testing the one-shot run, install the task under the local user account that has access to the data and the protected environment variable:

~~~powershell
Set-ExecutionPolicy -Scope Process RemoteSigned
.\scripts\windows\Install-OncoPrecisionAutonomousSupervisor.ps1 -RepositoryRoot "C:\Users\<user>\Oncoprecision" -ConfigPath "D:\OncoPrecision\governance\local-training-supervisor.json"
Start-ScheduledTask -TaskName "OncoPrecision-Local-Research-Supervisor"
~~~

The scheduled task uses the current user and does not store the identity secret in its arguments. It starts at logon and the Windows Task Scheduler restarts it after an unexpected exit. To stop it, use Stop-ScheduledTask. To remove it, use Unregister-ScheduledTask -TaskName "OncoPrecision-Local-Research-Supervisor" -Confirm:$false.

## Linux systemd

The repository includes deploy/systemd/oncoprecision-supervisor.service as a service template. Create the service account, install the package in an isolated virtual environment, create the protected /etc/oncoprecision/supervisor.env and supervisor.json files with restricted permissions, and adjust ReadWritePaths to the institution's local mount points before enabling it. The environment file is not tracked in Git and must be readable only by the service account/root.

## Run a complete synthetic software validation

The repository includes a DICOM generator and a full cycle that uses the canonical DICOM reader, split generator, density CNN trainer, calibration helper, sealed-test receipt and run-manifest writer. It generates 200 synthetic patient groups and 400 synthetic DICOMs; they are not patient images, and their performance metrics are not medical evidence.

~~~powershell
python scripts/synthetic_density_cycle.py --workdir D:\OncoPrecision\synthetic-density-cycle
~~~

On success, the directory contains SYNTHETIC_CYCLE_REPORT.json, a model checkpoint, training history, calibration report, evaluation report, a sealed-test access receipt and a hash-bound run manifest. The report must state SYNTHETIC_SOFTWARE_VALIDATION_ONLY and clinical_validation: false.

GitHub Actions runs this exact synthetic training/calibration cycle on CPU after installing pinned CPU-only PyTorch/TorchVision. The CI artifact is retained for 14 days. The regular test suite separately tests calibration partition rejection, campaign leasing/recovery, event-chain tampering and path/governance blocks.

## Candidate state and limitations

A calibrated D1-D4 run is reported as RESEARCH_CANDIDATE_PENDING_EXPERIMENT_REGISTRY_VERIFICATION, not as a deployed model. The supervisor's local campaign ledger is an orchestration ledger and does not replace the canonical Experiment Registry, signed run attestation, immutable experiment bundle, result receipt or independent scientific review. Promotion into production is intentionally not automated.

A locally completed training run is still not:
- external validation across institutions or scanners;
- a clinical performance claim or medical device;
- a pixel-level tissue segmentation result;
- a histopathology-linked malignancy result;
- calibration for another dataset, scanner domain, prevalence or model version.

The system must remain able to stop, abstain and explain its missing evidence. Pathology/malignancy remains blocked until image-lesion-patient-specimen-pathology linkage and its governance are independently audited.
