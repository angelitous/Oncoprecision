# OncoPrecision

Research-first mammography intelligence platform. Clean reconstruction baseline: 2026-12-11.

## Complete pipeline
The canonical full target architecture is in docs/architecture/MASTER_PIPELINE_AND_PHASES.md. It restores the integrated phases AIME, Physics-Aware/Scanner Intelligence, ROI, BCQE, NVCE, MLLE, full-field Detection Intelligence, pathology-linked Malignancy Intelligence, Uncertainty, cross-cutting QC, Evaluation, Research Interface and Hybrid Deployment.

Two engines share infrastructure:
- **Detection Intelligence:** finding detection/localization and, separately, malignancy classification where lesion-linked histopathology exists.
- **Validation & Assurance Intelligence:** acquisition/domain characterization, physics-aware evidence, anatomical integrity, uncertainty, QC, external evaluation and traceability.

Market: Mexico-first collaboration/validation, globally extensible. Deployment: hybrid, local institutional inference and optional central management. PHI/images are not exported by default.

**RESEARCH PROTOTYPE — NOT A MEDICAL DEVICE — NOT FOR CLINICAL USE.** The current code contains engineering primitives, not trained cancer-detection or malignancy models. See docs/STATE.md for exact status.

## Quick start
Python 3.11+:
    python -m venv .venv
    python -m pip install -e ".[dev]"
    pytest
    ruff check --select E4,E7,E9,F,B src tests
    python -m oncoprecision --version

## Source map
- src/oncoprecision/: Python research package.
- docs/architecture/MASTER_PIPELINE_AND_PHASES.md: canonical module/phase map.
- docs/integration/MASTER_CONSOLIDATION_PLAN.md: canonical branch/PR consolidation, preservation rules and pathway integration gates.
- docs/decisions/ADR-0040-canonical-integration-line-for-all-pathways.md: no-rebuild integration policy and authoritative PR chain.
- docs/STATE.md: implementation status.
- docs/validation/MASTER_VALIDATION_MATRIX.md: full-platform acceptance matrix and INCAN release gates.
- docs/product/MVP_0_1_INTEGRATION_ASSESSMENT.md: MVP phase/status crosswalk and staged release pathway.
- docs/development/MVP_INTEGRATED_DEVELOPMENT_SYSTEM.md: dependency-aware execution and anti-vibe-coding rules.
- docs/development/CONTINUOUS_CODE_ASSURANCE.md: mandatory code bug-hunting and review policy.
- docs/research/: scientific charter and protocol.
- docs/governance/: privacy and integrated development rules.
- legacy/: inert historical Colab export; not imported or executed.

All substantive source changes are saved in GitHub with tests or an explicit blocker. No essential code lives only in chat, notebooks or untracked local files.


## MVP 0.1 build plan

The detailed build spec and phase instructions are under \`docs/product/\`:
- \`MVP_0_1_BUILD_SPEC.md\`
- \`MVP_PHASE_INSTRUCTIONS_P0_P5.md\`
- \`MVP_PHASE_INSTRUCTIONS_P6_P10.md\`
- \`MVP_PHASE_INSTRUCTIONS_P11_P15.md\`
- \`MVP_EXECUTION_BACKLOG.md\`

These define the end-to-end research MVP, exact phase tasks, tests, acceptance gates and release tiers. They preserve existing metrology/phantom work and distinguish engineering implementation from physical and clinical validation.


## MVP release readiness

Run the staged release checks, for example:
    oncoprecision validate-master-validation-matrix --target-tier MVP-0A
    oncoprecision validate-master-validation-matrix --target-tier MVP-0D
    oncoprecision validate-master-validation-matrix --target-tier MVP-0E
    oncoprecision validate-master-validation-matrix --target-tier FULL_PLATFORM

A valid matrix can still report NOT_READY. The result does not authorize clinical use or establish physical/clinical validation.


## Research Operating System (P0)

The first machine-validated P0 slice binds an internal evidence registry, one controlled dataset-intake pathway and its synthetic software protocol. Validate it from the repository root:

    oncoprecision research validate-workspace --evidence-registry docs/research/registry/evidence_registry.json --pathway docs/research/pathways/dataset-intake-governance/PATHWAY.json --protocol docs/research/pathways/dataset-intake-governance/PROTOCOL.json --matrix docs/validation/master_validation_matrix.json --repo-root .

A passing result establishes document-contract and repository traceability only. It does not establish external scientific, legal, physical or clinical validity. See docs/research/RESEARCH_OPERATING_SYSTEM_P0.md and ADR-0022.


## Research catalog and experiment control

Validate the six-pathway catalog:

    oncoprecision research validate-catalog

Retrieve bounded publisher metadata (no PDFs or dataset payloads):

    oncoprecision research retrieve-source --url https://pubmed.ncbi.nlm.nih.gov/42813998/ --output-json .oncoprecision/source-metadata.json

Freeze a reviewed protocol snapshot:

    oncoprecision research freeze-protocol --protocol docs/research/pathways/roi-anatomy/PROTOCOL.json --source-commit <full-git-sha> --rationale "..." --approver-role "Principal investigator"

Validate and register experiments through the evidence-bound bundle workflow:

    oncoprecision experiment validate-bundle --manifest experiments/study.manifest.json --bundle experiments/study.bundle.json --intake-run-dir runs/dataset-intake --source-dir data --repo-root .
    oncoprecision experiment register-verified --manifest experiments/study.manifest.json --bundle experiments/study.bundle.json --intake-run-dir runs/dataset-intake --source-dir data --repo-root .
    oncoprecision experiment start-verified --manifest experiments/study.manifest.json --bundle experiments/study.bundle.json --intake-run-dir runs/dataset-intake --source-dir data --repo-root . --run-id study-v1-run-001 --runner local-research-runner --host-class linux-x86-64
    # The pathway-specific runner writes result-report.json and its artifacts.
    oncoprecision experiment record-results --experiment-id study-v1 --result-report runs/study-v1-run-001/result-report.json --run-root runs/study-v1-run-001
    oncoprecision experiment verify-results --experiment-id study-v1 --result-report runs/study-v1-run-001/result-report.json --run-root runs/study-v1-run-001
    oncoprecision experiment verify --experiment-id study-v1

The execution/evidence contract validates provenance and bytes; it does not implement model training/inference or determine scientific truth. See docs/research/EXPERIMENT_BUNDLE_CONTRACT.md, docs/research/EXPERIMENT_EXECUTION_CONTRACT.md and docs/decisions/ADR-0026-verified-experiment-execution-and-result-evidence.md.

Malignancy remains BLOCKED until lesion-to-specimen pathology linkage is approved. See docs/research/RESEARCH_PATHWAY_METHODS.md and SOURCE_AUDIT_AND_RETRIEVAL.md.

## Deterministic synthetic pathway execution

The first executable adapter is deliberately limited to the synthetic dataset-intake/governance pathway. It loads an allowlisted runner contract from the hash-bound experiment configuration, revalidates the bundle, evaluates bundle/config/split/endpoint/intake assertions, writes a deterministic runner summary and the MVP-0B.2 result report, then records and re-verifies the result evidence:

    oncoprecision experiment run-pathway --manifest experiments/study.manifest.json --bundle experiments/study.bundle.json --intake-run-dir runs/dataset-intake --source-dir data --repo-root . --run-id study-v1-run-001 --host-class windows-x86-64 --run-root runs/study-v1-run-001 --registry .oncoprecision/experiments.sqlite3

The runner ID and assertion list come from the frozen config; no arbitrary module or command can be executed. The output is a software assertion fraction, not model/diagnostic/clinical/physical performance. A recorded run with assertion failures is still retained for audit and returns a non-zero CLI code. See docs/research/PATHWAY_EXECUTION_ADAPTER_CONTRACT.md and ADR-0027.

## Persisted intake verification

Every new dataset-intake run writes `run_integrity_manifest.json` and then writes `intake_report.json` as the final completion marker. The independent verifier reopens the persisted bundle; it does not rerun DICOM processing.

Verify internal run integrity:

```powershell
oncoprecision intake verify-run `
  --run-dir ".\runs\dataset-intake" `
  --output-json ".\runs\verification-report.json"
```

Also compare the current source-folder inventory (SHA-256, byte size and duplicate multiplicity):

```powershell
oncoprecision intake verify-run `
  --run-dir ".\runs\dataset-intake" `
  --source-dir ".\data" `
  --output-json ".\runs\verification-report.json"
```

Exit codes: `0` for `VERIFIED` or `VERIFIED_WITH_WARNINGS`; `1` for `FAILED`; `2` for `INCOMPLETE` or `NOT_VERIFIABLE`. Without `--source-dir`, source correspondence is `NOT_REQUESTED` and a warning is emitted: the verifier establishes internal consistency of the stored run, not correspondence with the current DICOM source directory. The local SHA-256 sidecar is unsigned and mutable; it does not provide authenticity against an actor able to rewrite the entire run, nor prove de-identification, clinical validity or regulatory conformity. See `docs/architecture/MVP_0A_RUN_INTEGRITY_CONTRACT.md`.


## On-demand dataset streaming and bounded cache

The optional `oncoprecision-streaming` subsystem indexes remote image references and annotations in an external SQLite catalog, then retrieves one DICOM file only when a pathway requests it. A SHA-256 content-addressed LRU cache enforces a hard byte ceiling, deduplicates objects and protects active processing through expiring leases. Original data remain at the source; only local temporary copies are evicted.

Install the optional PhysioNet connector with `python -m pip install -e ".[dev,remote-data]"`. See `docs/research/STREAMING_ASSET_LIFECYCLE.md` for authorization requirements, catalog import, cache controls and the Python processor API. VinDr-Mammo retrieval requires accepted AIME/DUA evidence and live PhysioNet access. Its current patient-level training gate remains blocked because a verified longitudinal patient key is not available. No real-data training is claimed.


## Autonomous local image worker

The local worker consumes already catalogued, authorized **training-split** image references. It uses the existing AIME DICOM reader, the streamed per-image BCQE B0/B1 exploratory processor, the active Experiment Registry run context, the durable artifact writer and the bounded SHA-256 cache. It is **per-image exploratory processing, not cohort model training**.

One-time local setup:

1. Install the optional PhysioNet connector: python -m pip install -e ".[remote-data]".
2. Copy examples/autonomous-worker.config.example.json to a private configuration file outside the repository. Replace every placeholder with the local paths, active verified experiment ID/run root, accepted DatasetRecord, DUA attestation and existing PhysioNet executable. Keep the file and governance evidence out of Git.
3. Verify access with oncoprecision-streaming check-vindr-access --dataset-record <path> --dua-attestation <path>. This probes the saved PhysioNet session; it does not download an image.
4. Start with a single job: oncoprecision-streaming worker --config <private-config.json> --once. Inspect the durable queue with oncoprecision-streaming queue-status --config <private-config.json>.
5. Start the continuous worker with oncoprecision-streaming worker --config <private-config.json> --poll-seconds 30, or install the Windows user-logon task:

    .\scripts\windows\Install-OncoPrecisionAutonomousWorker.ps1 -RepositoryRoot "C:\path\to\Oncoprecision" -WorkerConfigPath "D:\OncoPrecisionPrivate\worker.config.json"

The queue is persisted in SQLite. Jobs use deterministic idempotency keys, atomic claims, expiring leases and bounded retry/backoff. Restarting the worker reclaims expired jobs; completed jobs are not re-enqueued as new work. The disk guardian may remove only eligible, unleased raw-image cache objects. It never deletes source data, durable run artifacts, checkpoints, the queue or the Experiment Registry. Keep a minimum free-space reserve appropriate to the machine; the example defaults to 10 GiB.

To check cache consumption:

    oncoprecision-streaming cache-status --max-cache-gb 2
    oncoprecision-streaming queue-status --config "D:\OncoPrecisionPrivate\worker.config.json"

The first real image still requires accepted dataset rights/DUA evidence and the user's authenticated PhysioNet session. CI uses synthetic DICOM fixtures and a fake provider only. VinDr study IDs are not verified longitudinal patient IDs, so the worker does not enable patient-level VinDr model training.

## Registry-backed Mammo-MX cohort BCQE

The existing cohort trainer is separate from the streamed single-image worker. It fits B0/B1 centers on **TRAIN patients only**, applies fixed-center inference to VALIDATION and does not open TEST DICOM pixels. TRAIN sampling and VALIDATION inference now use the patient-balanced MammoMXCohortFeatureDataLoader: it reads one image at a time, yields bounded image mini-batches, leases each DICOM through the shared SHA-256 cache and evicts the temporary cache copy after feature extraction. The original source file is never deleted. When Registry integration is requested, the orchestrator requires the exact active verified bundle and run, rather than creating another split or another Experiment Registry.

Before calling the runner, create and validate the complete experiment bundle with the existing Research OS commands, then register and start it:

    oncoprecision experiment validate-bundle --manifest <manifest.json> --bundle <bundle.json> --intake-run-dir <intake-run> --source-dir <source-data> --repo-root .
    oncoprecision experiment register-verified --manifest <manifest.json> --bundle <bundle.json> --intake-run-dir <intake-run> --source-dir <source-data> --repo-root . --registry <experiments.sqlite3>
    oncoprecision experiment start-verified --manifest <manifest.json> --bundle <bundle.json> --intake-run-dir <intake-run> --source-dir <source-data> --repo-root . --run-id <run-id> --runner local-bcqe-fcm --host-class windows-x86-64 --registry <experiments.sqlite3>

The frozen experiment config must contain parameters.bcqe_fcm with the exact parameter object returned by build_bcqe_fcm_configuration() and a complete parameters.training_result_adapter. The latter must bind endpoint IDs/statements to the exact frozen endpoint contract, run-manifest metric paths, units, methods, sample-size denominators and artifact inventory. The primary endpoint cannot be invented or filled in after execution. The run environment, code commit/tree, random seeds, data manifest, split, audit and protocol snapshot must all match the immutable manifest.

Then execute the patient-grouped cohort pathway inside the existing run root:

    python scripts/training_orchestrator.py run --task bcqe-unsupervised-composition --dataset mammo-mx-17740027 --repo-root "." --data-root "D:\MammoMX\admitted" --dataset-manifest "D:\MammoMX\admitted\bcqe_density_dataset_manifest.json" --dataset-record "D:\MammoMX\admitted\dataset_record.local.json" --output-dir "D:\OncoPrecisionRuns\<run-id>\bcqe_fcm" --evidence "D:\MammoMX\admitted\training-evidence.json" --experiment-id "<experiment-id>" --experiment-registry "D:\OncoPrecisionRuns\experiments.sqlite3" --experiment-bundle "experiments\mammo-mx-bcqe.bundle.json" --experiment-run-root "D:\OncoPrecisionRuns\<run-id>" --seed 20261215

Use the values and seeds frozen in the actual bundle; the example is a command shape, not a ready-to-run experiment. The frozen parameters.bcqe_fcm object includes image_batch_size (default 4); pass --image-batch-size with the same value. In Registry mode, --resource-cache-dir and --resource-cache-max-gb select the external bounded cache used by the cohort DataLoader, while --minimum-free-gb and --max-run-artifact-gb configure disk protection. Set ONCOPRECISION_IDENTITY_KEY from the local secret store used by AIME; do not place it in shell history, source files or CLI arguments. The orchestrator rejects parameter, seed, runtime, code, dataset, split or protocol drift. It runs the disk-budget guard before/after cohort execution and submits the task run to the existing Training Result Adapter / Experiment Registry.

The cohort run remains exploratory FCM: it does not create tissue ground truth, density predictions or clinical performance claims. A successful Registry receipt proves only that the preregistered endpoints and artifacts match their declared contracts and hashes.

## Automation boundaries

The current autonomous MVP has two connected execution paths: (1) a resumable per-image streaming worker for authorized image processing and (2) the existing Mammo-MX patient-grouped cohort B0/B1 FCM runner with Registry-bound result evidence. They share local storage protection and the existing Experiment Registry, but their scientific scopes remain distinct.

Other pathways (density CNN, supervised tissue-mask U-Net, detection, NVCE, MLLE, pathology-linked malignancy and physical phantom QA) must continue to use their own source adapters, split units, frozen protocols and endpoint contracts. They are not silently routed through BCQE FCM. VinDr patient-level training remains blocked pending independently verified longitudinal patient grouping. No real dataset image retrieval, cohort run, R2 activation or Windows Task Scheduler execution is claimed by synthetic CI.


## Foundation interoperability contracts v1

Validate portable Dataset, Image, Task, Experiment and Result contracts against the packaged Draft 2020-12 schemas:

```powershell
oncoprecision validate-contract --input .\contracts\dataset.json
oncoprecision validate-contract --input .\contracts\experiment.json --contract-type EXPERIMENT --output-json .\validation\experiment-contract-report.json
```

Schema resources are available in the installed wheel; validation does not depend on a source checkout. A structural PASS confirms contract shape and selected cross-field invariants only. Dataset rights/admission, patient linkage, task/dataset compatibility, frozen protocol/splits and execution/result evidence remain governed by their existing authoritative modules. This command does not download data, create labels or execute a model.


## Optional AIME Dataset/Image/Task contract bundle

The standard AIME intake path remains unchanged. To also produce versioned Foundation Contract v1 artifacts from the completed intake, pass `--emit-contracts`:

```powershell
oncoprecision intake `
  --input-dir "D:\MammoMX\admitted" `
  --dataset-record "D:\MammoMX\dataset-record.json" `
  --registry "D:\OncoPrecisionData\datasets.json" `
  --output-dir "D:\OncoPrecisionRuns\intake-001" `
  --emit-contracts `
  --identity-key-version "local-key-v1" `
  --contract-evidence-json "D:\OncoPrecisionPrivate\contract-evidence.json"
```

The evidence JSON contains only a top-level `evidence` object of audited literal booleans and an `evidence_refs` array of non-identifying `ref_id`/`kind`/`sha256` records. Keep the file, source data and identity secret outside Git and outside command-line arguments. The key-version flag is a public version label, not the HMAC secret.

The output contains `contracts/dataset.json`, `contracts/images/`, `contracts/tasks/`, `contracts/validation_report.json` and `contracts/bundle_manifest.json`. All contract files and their bundle receipt are included in the intake run-integrity artifact inventory and checked by the existing verifier. Only images actually processed by AIME receive Image contracts. A structural contract PASS does not grant dataset rights or make a task train-ready; inspect the Dataset/Task decision and blockers. If contract generation fails, intake preserves its audit outputs, writes a failure receipt and returns exit code 2.


## Windows local runtime entrypoint

The single Windows operational entrypoint delegates to the existing services; it does not create parallel workers, queues, storage or experiment registries.

From the repository root:

```powershell
.\scripts\windows\Start-OncoPrecision.ps1 -Action Setup
.\scripts\windows\Start-OncoPrecision.ps1 -Action Check
.\scripts\windows\Start-OncoPrecision.ps1 -Action Catalog
```

`Setup` reuses `.venv` and installs the editable package with development dependencies. Optional connectors/extras are explicitly requested with `-WithRemoteData`, `-WithTraining` or `-WithDetection`. The pinned detection extra is restricted by this launcher to Python 3.11/3.12; it will not replace an existing newer virtual environment. Setup does not download a dataset or start training.

### Mammo-MX cohort run

Copy `examples/mammo-mx-cohort-run.config.example.json` to a private JSON file outside the repository and replace the placeholders with the already admitted local paths and active Experiment Registry/bundle/run identities. The same AIME identity key must already be available as `ONCOPRECISION_IDENTITY_KEY` in the PowerShell process; its value is not placed in the JSON file.

```powershell
.\scripts\windows\Start-OncoPrecision.ps1 -Action RunMammoMX -MammoMxRunConfigPath "D:\OncoPrecisionPrivate\mammo-mx-run.config.json"
```

This action dispatches only the existing `bcqe-unsupervised-composition` task for `mammo-mx-17740027`. It requires an existing dataset manifest, admitted DatasetRecord, evidence file, active experiment, exact frozen bundle and run root. It does not create an experiment, split or protocol. The cohort runner reads the governed local Mammo-MX source root; the streaming worker is not used as a substitute.

### Per-image streaming worker

The per-image worker is separate and requires its existing private worker config (for example, an authorized PhysioNet/VinDr setup):

```powershell
.\scripts\windows\Start-OncoPrecision.ps1 -Action StorageReport -WorkerConfigPath "D:\OncoPrecisionPrivate\worker.config.json"
.\scripts\windows\Start-OncoPrecision.ps1 -Action WorkerOnce -WorkerConfigPath "D:\OncoPrecisionPrivate\worker.config.json"
.\scripts\windows\Start-OncoPrecision.ps1 -Action InstallWorkerTask -WorkerConfigPath "D:\OncoPrecisionPrivate\worker.config.json"
```

No real dataset retrieval occurs during Setup or Check. A real worker run still requires accepted governance evidence, provider access and already catalogued training-split assets. The application remains a research prototype and is not for clinical use.


### Mammo-MX metadata-only acquisition

The first acquisition step can verify the pinned source without downloading cohort archives:

```powershell
.\scripts\windows\Start-OncoPrecision.ps1 -Action AcquireMetadata
```

This retrieves only Zenodo `Metadata.csv`, validates record 17740027 / DOI 10.5281/zenodo.17740027 / version 1.0.0 / CC BY 4.0 and the published MD5, calculates a local SHA-256 and writes a metadata-only acquisition manifest outside Git. It does **not** download ZIP archives or DICOM, admit the dataset into AIME, approve local/privacy governance, create a patient-grouped split or enable training. Keep the CSV private: it contains coded image/patient identifiers and clinical attributes.

The BCQE FCM cohort path remains blocked until full B0–B6 archive coverage, DICOM-to-metadata reconciliation, accepted AIME DatasetRecord, privacy/local authorization, patient HMAC linkage, patient-grouped partition and a frozen FCM protocol are independently verified.

### Prepare the local AIME admission draft

After a successful metadata-only acquisition, create the local DatasetRecord and non-identifying source receipt:

```powershell
.\scripts\windows\Start-OncoPrecision.ps1 -Action PrepareAdmission
```

This verifies the local Metadata.csv size, publisher MD5 and SHA-256 again, checks the metadata-only manifest contract and writes `dataset_record.local.json` plus `metadata_source_receipt.json` beside the metadata file. The DatasetRecord is deliberately `PENDING` / `REQUIRES_REVIEW`; academic/commercial permissions, rights holder, local authorization, consent/ethics and de-identification remain `UNKNOWN`. The action refuses to overwrite an existing local governance record. It does not run AIME over DICOM, grant rights, mark any of the six task evidence gates true or enable pixel processing/training. The CSV, local record and receipt remain outside Git.




## GitHub-first delivery ledger

GitHub is the durable source of truth for OncoPrecision code, tests, protocols, decisions, reproducible results and publishable artifacts. The authoritative product scope remains the complete MVP 0.1 defined in docs/product/MVP_0_1_BUILD_SPEC.md, P0–P15 phase instructions, docs/integration/MASTER_CONSOLIDATION_PLAN.md, the master architecture and validation matrix. This delivery policy does not create a smaller or competing MVP.

The owner-approved delivery direction is an integrated, API-first local/hybrid research prototype, with speed as the execution priority. API-first describes the integration and access route; it does not remove any MVP module or release tier. Continue from existing source/PR history, integrate tested capabilities and preserve the separate patient-image and phantom/physics pathways.

The solutions/ directory is the index of every completed MVP workstream, reproducible run, result, benchmark and release artifact. Canonical source stays in src/, scripts/, tests/, schemas and workflows; solutions/ carries the result, provenance, commands, CI evidence, artifact inventory, limitations and links to canonical source.

Every delivery must identify source branch/PR/commit; dataset and exact version/license; protocol and split references; environment/configuration/seeds; commands; tests and exact-head CI; output files and SHA-256; metric definitions/denominators; exclusions/deviations; limitations; and next gate. A local run is not a delivered result until its publishable artifacts and evidence are pushed and the remote SHA is verified.

Public datasets and redistributable artifacts should be uploaded to GitHub when their exact license, attribution requirements and repository/release storage limits permit. For large public corpora, use an appropriate GitHub Release/LFS arrangement or preserve an exact acquisition command, source version and checksums with an explicit artifact-location record. Do not silently omit generated results. Authentication tokens, passwords, private signing keys and HMAC/identity secrets must never be committed; unclear redistribution terms must be checked before publication.

A hospital-facing package is for technical/research evaluation only until separate clinical, regulatory, privacy and institutional authorization requirements are met. The prototype must expose implemented module outputs and explicit BLOCKED/NOT_AVAILABLE/REVIEW_REQUIRED states; it must never fabricate a model result or turn a missing output into a negative finding.

See solutions/README.md, ADR-0041, the MVP build specification and the master consolidation plan.
