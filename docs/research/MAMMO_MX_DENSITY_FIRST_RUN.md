# Mammo-MX D1-D4 first-run workflow

**Task:** `bcqe-reader-density-agreement`  
**Dataset:** `mammo-mx-17740027`  
**Intended use:** retrospective research only.

This runbook exposes the existing metadata acquisition, source auditor, patient-group split creator and ordinal CNN through the Windows runtime entrypoint. It does not grant data rights, approve institutional use, infer patient identity, or train from the metadata-only receipt.

## Windows sequence

Run from the repository root after `Setup -WithTraining`:

```powershell
$DataRoot = "$env:LOCALAPPDATA\OncoPrecision\datasets\mammo_mx\17740027"

# Create a private evidence checklist. Every gate starts false.
.scriptswindowsStart-OncoPrecision.ps1 -Action PrepareMammoMXDensity -DataRoot $DataRoot

# Existing metadata-only path. It does not download DICOM.
.scriptswindowsStart-OncoPrecision.ps1 -Action AcquireMetadata -DataRoot $DataRoot
.scriptswindowsStart-OncoPrecision.ps1 -Action PrepareAdmission -DataRoot $DataRoot

# Optional full-cohort retrieval. This downloads and extracts all B0-B6 archives.
# The published source inventory is approximately 74.6 GB compressed, plus extracted files.
# Ensure sufficient free storage before explicitly confirming.
.scriptswindowsStart-OncoPrecision.ps1 -Action AcquireMammoMXFullCohort -DataRoot $DataRoot -ConfirmFullCohortDownload

# Audit requires an independently reviewed DatasetRecord with AIME admission ACCEPTED
# and the same local ONCOPRECISION_IDENTITY_KEY used for patient pseudonymization.
.scriptswindowsStart-OncoPrecision.ps1 -Action AuditMammoMXDensity -DataRoot $DataRoot

# Create a deterministic patient-grouped split from the accepted full-cohort manifest.
.scriptswindowsStart-OncoPrecision.ps1 -Action SplitMammoMXDensity -DataRoot $DataRoot

# Train only after the source audit, AIME record, evidence and split have passed.
.scriptswindowsStart-OncoPrecision.ps1 -Action TrainMammoMXDensity -DataRoot $DataRoot
```

The full-cohort acquisition command is deliberately explicit. Metadata-only acquisition and a B0-only pilot do not satisfy the four-class full-cohort training contract.

## Local governance inputs

`PrepareMammoMXDensity` creates this private file if it does not already exist:

`%LOCALAPPDATA%\OncoPrecision\datasets\mammo_mx\17740027\analysis-control\mammo-mx-density-evidence.local.json`

It copies the example with all seven source/task gates set to literal `false`. Change a value to `true` only after the corresponding source evidence has actually been checked and recorded by the responsible reviewer:

- `source_integrity_verified`: source release, archive inventory and cryptographic checksums reconciled.
- `rights_and_license_reviewed`: source license and permitted research reuse reviewed for this project.
- `local_authorization_approved`: applicable institutional/local authorization is documented.
- `privacy_and_deidentification_reviewed`: local privacy and pixel-level de-identification review completed.
- `patient_linkage_verified`: the image filename, DICOM PatientID and keyed internal patient identity crosswalk have been validated.
- `density_label_semantics_verified`: D1-D4 source reader-density semantics and mapping are verified.
- `patient_grouped_partition_verified`: patient-grouped train/validation/test split is generated and checked against the admitted dataset manifest.

The local AIME `DatasetRecord` is a separate gate. The existing `PrepareAdmission` action creates a metadata-derived record in `REQUIRES_REVIEW`; it does not approve it. A responsible reviewer must complete the record with supported evidence so its AIME admission status becomes `ACCEPTED`. Do not copy the evidence template's false values to true merely to unblock execution.

## Pipeline invariants

1. All B0-B6 archive files must be acquired and verified; the DICOM inventory must reconcile exactly with Metadata.csv.
2. All source files, patient manifests, DatasetRecords, evidence and model outputs remain outside the Git repository.
3. AIME patient pseudonyms are generated with `ONCOPRECISION_IDENTITY_KEY`; the secret is read from the environment and never written to config or logs.
4. Train/validation/test assignments are grouped by patient, not by image. The split is bound to the exact dataset-manifest SHA-256.
5. D1-D4 are ordinal reader-density labels. They are not pixel masks, tissue composition truth, BI-RADS labels, pathology, or malignancy outcomes.
6. The CNN chooses its checkpoint on validation loss and evaluates the sealed test partition once. The sealed-test receipt prevents accidental reuse within the local dataset root.
7. The trainer writes `best_model.pt`, `training_history.json`, `evaluation.json` and `run_manifest.json` with code/data/split/configuration and artifact hashes. This local density run is not yet registered as a completed task result in the Experiment Registry.
8. A successful research run is not clinical validation, a medical device authorization, or permission for patient-care use.

## Expected blockers

- After metadata-only acquisition, audit remains non-training-eligible because no DICOM cohort is present and the local AIME record is still `REQUIRES_REVIEW`.
- After full data retrieval but before AIME approval, the audit returns `ADMISSION_REQUIRES_REVIEW`.
- After AIME admission but before every literal evidence gate is true, the training orchestrator returns a blocked preflight.
- After successful audit, split generation still requires the complete cohort and every D1-D4 class represented in each split at the patient level.
