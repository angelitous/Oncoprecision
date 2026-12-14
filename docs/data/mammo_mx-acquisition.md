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

## Limits

- The DICOM reader supports only its declared single-frame 2D mammography scope; unsupported transfer syntaxes/objects fail closed.
- DICOM header/tag inspection is not a pixel-level anonymity certificate.
- ImageID's patient token and PatientID are used only for in-memory linkage and are not written into the audit outputs.
- HMAC pseudonyms are controlled linkage tokens, not anonymous data.
- The downloader and audit do not themselves establish local authorization, ethics approval or clinical validity.
- Full cohort acquisition is a large download; the software does not download it automatically unless `--all-cohorts` is explicitly selected.
