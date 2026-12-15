# Mammo-MX acquisition and local evidence gate

**Dataset:** Zenodo record [17740027](https://zenodo.org/records/17740027), DOI [10.5281/zenodo.17740027](https://doi.org/10.5281/zenodo.17740027).  
**Purpose:** retrospective research dataset admission and BCQE density baseline.  
**Boundary:** RESEARCH ONLY — NOT A MEDICAL DEVICE — NOT FOR CLINICAL USE.

## Acquisition modes

The downloader pins Zenodo record 17740027, DOI 10.5281/zenodo.17740027, version 1.0.0 and CC BY 4.0. It checks the complete selected file list and the published MD5 for every selected file before accepting a download. It computes SHA-256 locally, resumes partial downloads when Range requests are supported, CRC-checks ZIPs and rejects traversal, symlinks and files exceeding configured extraction bounds. The BCQE audit independently repeats the pinned MD5, local SHA-256 and file-size checks. DICOM data and metadata remain outside Git.

The default is intentionally a technical pilot:

```powershell
py -3 scripts/acquire_mammo_mx.py --data-root "D:\OncoPrecisionData\MammoMX" --cohorts B0
```

**B0 is only the BI-RADS 0 subset. It is not the complete four-class density cohort and cannot pass the research split gate.**

For the complete published B0–B6 cohort:

```powershell
py -3 scripts/acquire_mammo_mx.py --data-root "D:\OncoPrecisionData\MammoMX" --all-cohorts
```

The Zenodo record lists 13 ZIP archives totalling approximately 74.6 GB compressed, in addition to `Metadata.csv`. Confirm that the target drive has enough room for the ZIPs plus the uncompressed DICOM files before starting. Extraction checks available space archive by archive; real expansion size depends on the contents. Source archive sizes and MD5 values are read from the pinned record and checked before download.

The files are organized locally under `<data-root>\dicom\<archive-stem>\`. The exact source archive list, checksums, acquired version and metadata summary are retained in `mammo_mx_acquisition_manifest.json`. No original patient token, DICOM UID, absolute source path or image is written into Git.

## Local dataset record and governance

Generate a local record template:

```powershell
py -3 scripts/bcqe_density.py create-record-template --output "D:\OncoPrecisionData\MammoMX\dataset_record.local.json"
```

The template deliberately remains `REQUIRES_REVIEW`. It must be completed and approved by the responsible institutional/research authority before pixel-level processing or training. At minimum, verify:

- Exact Zenodo version and file inventory used by this acquisition.
- Rights holder, CC BY 4.0 attribution and data-level research/redistribution conditions.
- Local authorization reference and date; intake-responsible person.
- Local ethics/consent decision for this secondary research project.
- Pixel-level de-identification review, including burned-in text, overlays and any private or identifying tags.
- Explicit academic-use status. Commercial-use status remains separate and is not assumed from academic permission.

The source paper reports its own research registration and consent-waiver decision. That evidence belongs to the original study; it does **not** automatically authorize this repository's users or a new institutional study. A Zenodo public download or CC BY 4.0 license does not replace local privacy/ethics review. See the source paper's [ethics and data-availability sections](https://pmc.ncbi.nlm.nih.gov/articles/PMC12939294/).

Do not set `validation_status=VALIDATED`, `ethics_status=APPROVED/NOT_APPLICABLE`, or `deidentification_status=VERIFIED_FOR_RESEARCH` without the corresponding documentary review. The software records declarations; it does not authenticate the underlying institutional documents.

## Audit sequence

Set a private 32-byte-or-longer identity key outside Git. For PowerShell, one way to generate a random value is:

```powershell
$bytes = New-Object byte[] 32
[System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$key = [Convert]::ToBase64String($bytes)
$env:ONCOPRECISION_IDENTITY_KEY = $key
```

Then run:

```powershell
py -3 scripts/bcqe_density.py audit --data-root "D:\OncoPrecisionData\MammoMX" --dataset-record "D:\OncoPrecisionData\MammoMX\dataset_record.local.json"
```

The admission gate is evaluated before AIME pixel decoding. If the record is unresolved, the audit writes a non-identifying report and returns a blocked status; it does not silently assume approval. After governance approval, the audit uses the existing AIME HMAC-based patient pseudonymization and verifies:

1. Acquisition manifest identity and every downloaded file's SHA-256.
2. The complete metadata schema, allowed BIRADS/density codes and ImageID structure.
3. Exact DICOM-to-metadata linkage. The source's documented six-digit patient token is used only in memory as an HMAC input when DICOM PatientID has been scrubbed; if PatientID remains, it must agree exactly with the filename token. A mismatch blocks admission. The HMAC includes the dataset ID to prevent accidental cross-dataset linking. Neither raw token nor PatientID is serialized.
4. Unique source content and AIME patient/study linkage.
5. Supported single-frame 2D digital mammography SOP classes, pixel decoding and matrix dimensions.
6. Laterality, projection view and image dimensions against the metadata row.
7. Image and pixel hashes, with pseudonymized patient-level class distributions.

A complete cohort audit writes `bcqe_density_dataset_manifest.json` and `bcqe_density_audit_report.json`. A partial archive remains `PILOT_ONLY`; it cannot create a research split or train the four-class model.

## Source / endpoint boundaries

The density endpoint is the reader-provided ordinal category D1–D4 (A–D). BI-RADS examination assessment B0–B6 is retained separately and is **not** used as the density target. These labels are not segmentation masks, pathology, cancer outcomes or volumetric density measurements. No Dice, FROC, malignancy accuracy or VBD result can be inferred from this task.

## Exploratory BCQE FCM path

The complete source audit is shared by the density and unsupervised BCQE pathways, but their label requirements differ:

- **bcqe-reader-density-agreement** requires status=AUDITED and training_eligible=true, including sufficient distinct patients in all four D1–D4 categories for a three-way supervised split.
- **bcqe-unsupervised-composition** requires an accepted source record, full B0–B6 archive coverage, exact source/metadata reconciliation, and a patient-linked image manifest. It can also proceed when the audit status is CLASS_COVERAGE_INCOMPLETE, because D1–D4 are not targets, sampling strata or evaluation references for FCM. A partial archive (PILOT_ONLY) remains blocked.

The FCM runner needs the same ONCOPRECISION_IDENTITY_KEY used during AIME intake. It uses that key only in memory to recreate patient HMACs from the source ImageID tokens, locate train/validation files, and verify their source-file hashes. The key is never written to a manifest, command argument or log. Keep it private and use the exact same value used by the audit.

After the full cohort audit and local governance approval, the current protocol is still DRAFT. Therefore the FCM runner:
- creates a deterministic patient-only train/validation/test partition without using density labels;
- fits B0 intensity FCM and B1 normalized multi-feature FCM on training patients only;
- calculates fixed-center memberships on validation patients;
- does not hash, decode, infer from or visualize test-patient DICOM files until the pathway protocol is frozen;
- emits cluster memberships and ambiguity/stability summaries only. Cluster IDs do not mean adipose or fibroglandular tissue, and fuzzy membership values are not calibrated probabilities.

Run the FCM adapter from the repository root:

~~~powershell
py -3 scripts/bcqe_fcm.py run --data-root "D:\OncoPrecisionData\MammoMX" --dataset-manifest "D:\OncoPrecisionData\MammoMX\bcqe_density_dataset_manifest.json" --dataset-record "D:\OncoPrecisionData\MammoMX\dataset_record.local.json" --output-dir "D:\OncoPrecisionRuns\BCQE-FCM-B0-B1" --repo-root .
~~~

Alternatively, the multi-pathway dispatcher can preflight and invoke only an implemented task adapter using scripts/training_orchestrator.py run. Its evidence JSON must set each task-specific gate to literal true; those declarations must be backed by the local audit/governance records, and the AIME DatasetRecord must independently be ACCEPTED. The dispatcher refuses tissue segmentation, lesion detection, malignancy and other task families that have no executable trainer.

For the supervised density CNN, create a patient-grouped split only after an AUDITED density-eligible report:

~~~powershell
py -3 scripts/bcqe_density.py make-splits --dataset-manifest "D:\OncoPrecisionData\MammoMX\bcqe_density_dataset_manifest.json" --output "D:\OncoPrecisionData\MammoMX\analysis-control\density-split.json"
~~~

Then use scripts/bcqe_density.py train or the dispatcher with task bcqe-reader-density-agreement and split-manifest pointing to that split. The CNN's own sealed-test receipt permits one final test evaluation after validation checkpoint selection. Do not reuse its test result for model or threshold selection.

## Limits

- The DICOM reader supports only its declared single-frame 2D mammography scope; unsupported transfer syntaxes/objects fail closed.
- DICOM header/tag inspection is not a pixel-level anonymity certificate.
- ImageID's patient token and PatientID are used only for in-memory linkage and are not written into the audit outputs.
- HMAC pseudonyms are controlled linkage tokens, not anonymous data.
- The downloader and audit do not themselves establish local authorization, ethics approval or clinical validity.
- Full cohort acquisition is a large download; the software does not download it automatically unless `--all-cohorts` is explicitly selected.


## Metadata-only source verification (no DICOM acquisition)

The CLI provides an explicit metadata-only mode for the first intake step:

```powershell
.\.venv\Scripts\python.exe scripts\acquire_mammo_mx.py --metadata-only --data-root "$env:LOCALAPPDATA\OncoPrecision\datasets\mammo_mx\17740027"
```

Or use the unified Windows entrypoint:

```powershell
.\scripts\windows\Start-OncoPrecision.ps1 -Action AcquireMetadata
```

This mode selects exactly `Metadata.csv`, then verifies the pinned Zenodo record ID, DOI, version, CC BY 4.0 license, published MD5, local size and digest. It writes the standard acquisition manifest with `acquisition_mode=METADATA_ONLY`, an empty selected-cohort list and `dicom_payload_acquired=false`. No cohort ZIP is requested, extracted or staged; no DICOM is opened; no DICOM or training job starts. The manifest retains a local SHA-256 for provenance. Metadata rows and identifiers are not printed.

**Important boundary:** the metadata-only receipt is source/provenance reconnaissance. It is not a complete acquisition manifest, DICOM integrity audit, AIME DatasetRecord admission, local authorization, privacy approval, patient-linkage verification or patient-grouped split. The FCM pathway remains blocked until complete B0–B6 archive coverage and all governance/evidence gates pass.

### Prepare a local AIME governance draft

After metadata-only acquisition, run:

```powershell
.\scripts\windows\Start-OncoPrecision.ps1 -Action PrepareAdmission
```

The action rechecks the local Metadata.csv publisher MD5, source-manifest byte size and SHA-256, and the metadata-only manifest scope. It then creates two private local files: `dataset_record.local.json` and `metadata_source_receipt.json`. The DatasetRecord is initialized with known source identity/version/license metadata only; all local permissions, rights holder, authorization, consent/ethics and de-identification fields remain UNKNOWN and its admission status is `REQUIRES_REVIEW`. The script fails closed if the receipt is not exactly metadata-only and refuses to overwrite either output. This is a governance draft, not AIME pixel intake or permission to process patient images.
 Keep `Metadata.csv` and its manifest outside Git because the CSV contains coded patient/image identifiers and clinical attributes.


### Published metadata row-count reconciliation

The Zenodo record and the linked data paper's abstract, methods and view/laterality table describe 13,659 mammograms. One sentence in the data paper states that `Metadata.csv` contains 13,359 rows. This is an internal source-text discrepancy. The acquisition code does not hard-code either value as a metadata row-count gate: after the publisher checksum is verified, it reports the actual CSV row count and unique `ImageID` count. Preserve the source discrepancy in the audit record and reconcile the checksum-verified CSV row count with the DICOM/image catalogue before declaring full source integrity.
