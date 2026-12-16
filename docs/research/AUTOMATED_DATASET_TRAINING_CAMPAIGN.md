# Sequential dataset-specific training campaign

**Scope:** MVP 0.1, P0–P15. This controller runs the existing dataset/task compatibility and training-adapter architecture in a single sequential campaign. It does not create a new trainer, label registry, source downloader or Experiment Registry.

## What it does

1. Loads all six dataset source profiles and all registered compatibility bindings from the canonical Data Catalog.
2. Evaluates every dataset/task pair separately. It combines source-adapter readiness, task/reference compatibility, literal-boolean evidence gates, DatasetRecord/AIME admission and the task-specific adapter implementation state.
3. Resolves local manifests, patient-grouped splits, frozen protocols and task-specific training options.
4. Dispatches eligible jobs one process at a time, in canonical dataset order and then compatibility-registry task order.
5. Records completed, failed, blocked and not-configured decisions in one campaign report. A failed task does not stop later tasks unless \`continue_on_failure=false\`.
6. Continues through blocked datasets instead of trying to force them into an incompatible model.

A campaign plan is read-only. Training starts only with the \`run\` command. Exploratory FCM additionally requires the explicit \`--allow-exploratory\` switch.

## Dataset-specific routing already encoded

| Dataset | Permitted route in the current registry | Not permitted or still blocked |
|---|---|---|
| Mammo-MX | Scientific fit: reader-density ordinal CNN (D1-D4) is a potential task after audit; B0/B1 FCM remains exploratory | Operational source status: IMPLEMENTED_AUDIT_ONLY. Both task pairs are blocked until version-pinned Zenodo ZIP-member range retrieval, bounded-cache re-fetch and a streaming cohort loader exist. D1-D4 are not tissue masks; no supervised tissue U-Net, anatomy-mask training or lesion detection |
| VinDr-Mammo | Reader-box source audit | Detection remains blocked until patient-level longitudinal identity and a train-ready source adapter exist; boxes are not pathology |
| CBIS-DDSM | Source/case audit; possible lesion tasks after source adapter and participant crosswalk | Digitized-film domain stays separate; current source adapter is audit-only; pathology needs exact specimen linkage |
| INbreast | Rights/coordinate/source audit; potential spatial candidates | Written rights and source importer/annotation adapter are not ready; no training dispatch |
| Local expert-mask cohort | Separate U-Net runs for whole-breast, pectoral, tissue-component or lesion masks | Requires admitted local cohort, dual-reader annotations, adjudication and frozen target-specific protocol |
| Phantom/repeat blocks | Separate physical QA/metrology workflow | Not an ML training dataset; needs calibrated measurements, independent blocks and qualified physicist review |

The full authoritative list is the task/dataset compatibility registry and training-adapter registry. This controller never changes their decision states.

## Windows operation

Initialize the existing local environment from the repository root. The density CNN and U-Net/detector trainers need the optional training runtime; do not install the detection extra unless an eligible source adapter and detection task are actually ready.

```powershell
.\scripts\windows\Start-OncoPrecision.ps1 -Action Setup -WithTraining
```

Copy \`examples/dataset-campaign.config.example.json\` to a private location, for example:

\`\`\`powershell
$Config = "$env:LOCALAPPDATA\\OncoPrecision\\config\\dataset-campaign.json"
New-Item -ItemType Directory -Force (Split-Path $Config) | Out-Null
Copy-Item .\\examples\\dataset-campaign.config.example.json $Config
\`\`\`

Edit that private file with the actual paths for each admitted dataset. Do not put source paths, dataset records, patient manifests, credentials, DUA documents or evidence files in Git. Path values in the example are null intentionally.

Plan the entire campaign:

\`\`\`powershell
.\\scripts\\windows\\Start-OncoPrecision.ps1 -Action PlanDatasetCampaign -DatasetCampaignConfigPath $Config
\`\`\`

Run eligible jobs sequentially:

\`\`\`powershell
.\\scripts\\windows\\Start-OncoPrecision.ps1 -Action RunDatasetCampaign -DatasetCampaignConfigPath $Config
\`\`\`

The FCM opt-in is recorded in the plan but never overrides source readiness. Mammo-MX stays blocked while its source profile is IMPLEMENTED_AUDIT_ONLY. If testing the exploratory policy flag, you can set it explicitly:

\`\`\`powershell
.\\scripts\\windows\\Start-OncoPrecision.ps1 -Action RunDatasetCampaign -DatasetCampaignConfigPath $Config -AllowExploratory
\`\`\`

The plan/report is written beside the private campaign config, with \`.plan.json\` or \`.run.json\` appended. The controller refuses to overwrite an existing report or output directory.

## Required inputs and gates

For each dataset, supply its accepted AIME DatasetRecord, literal-boolean evidence JSON, local source root and pinned source manifest. For each task, supply its own patient-grouped split, frozen protocol (for detection and mask tasks), new output directory and task-specific parameters. The split must be created before tiling/crops and must match the exact dataset version. The controller does not create patient identities or infer missing labels.

The DatasetRecord must be ACCEPTED. Every source and task evidence gate must be literal JSON \`true\`; strings such as \`"approved"\` never pass. VinDr's DUA/user access, INbreast written rights, CBIS participant mapping, local dual-reader masks and phantom evidence are separate requirements. A public catalog entry is not authorization.

BCQE FCM requires an active Experiment Registry binding (experiment ID, bundle and run root). The current generic density/detection/mask result-registration adapters are not all connected to the Experiment Registry yet; those task-result integration gaps remain visible and are not silently represented as registered runs.

## Safety and interpretation

- No dataset is automatically downloaded. The operator supplies lawfully obtained local source folders and credentials; restricted PhysioNet data are never fetched by the campaign.
- Full-field detection remains independent from ROI. Unknown/unannotated findings are not converted into negative labels.
- FCM is exploratory fuzzy clustering, not supervised tissue segmentation, a tissue diagnosis or calibrated probability.
- A supervised tissue model requires actual pixel-level adjudicated tissue masks. Density labels and lesion boxes are not substitutes.
- Malignancy is blocked without lesion-patient-specimen-pathology linkage and its own trainer.
- Phantom QA runs separately from patient-image training.
- Training outputs are research-only. CI/synthetic tests and a successful training process are not clinical validation.

## Current repository state

The campaign enumerates all six datasets and 18 registered dataset/task bindings. Mammo-MX is now IMPLEMENTED_AUDIT_ONLY for campaign execution: the CNN/FCM algorithms exist, but current cohort paths still require a complete local DICOM tree, and the shared remote provider is VinDr/PhysioNet-specific. Its DatasetRecord also remains PENDING / REQUIRES_REVIEW. VinDr, CBIS-DDSM and INbreast are audit-only; the local expert-mask cohort is not acquired/admitted; phantom data require physical evidence. No Mammo-MX task can dispatch by setting evidence booleans or using the FCM opt-in. E0.20.18 is the explicit source-streaming integration gate.
