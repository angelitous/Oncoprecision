# VinDr-Mammo access and dataset integration

**Connector:** PhysioNet CLI  
**Dataset:** VinDr-Mammo v1.0.0  
**DOI:** 10.13026/br2v-7517  
**License:** PhysioNet Restricted Health Data License 1.5.0  
**Status:** connector and schema adapter implemented; real acquisition awaits the licensee's local access approval.

## Access boundary

VinDr-Mammo is a restricted PhysioNet dataset. The individual licensee must sign the dataset's Data Use Agreement and must not share access with another person. OncoPrecision never accepts PhysioNet passwords or personal access tokens as command-line parameters, never writes them to Git, and does not relay them to a different host.

Authentication is performed on the licensee's own workstation using the official PhysioNet CLI browser sign-in. Dataset files are stored outside the Git checkout, on a protected local disk. DICOMs and CSV records are never uploaded to GitHub Actions or committed to this repository.

Official source and agreement:
- https://physionet.org/content/vindr-mammo-1.0.0/
- https://physionet.org/content/vindr-mammo/view-dua/1.0.0/
- https://physionet.org/content/vindr-mammo/view-license/1.0.0/
- https://github.com/MIT-LCP/physionet

## Expected source structure

The connector consumes the original provider layout unchanged:

~~~text
vindr-mammo-1.0.0/
├── metadata.csv
├── breast-level_annotations.csv
├── finding_annotations.csv
└── images/
    └── <study_id>/
        └── <image_id>.dicom
~~~

The provider documents 5,000 exams with four standard projections per exam (R/L × CC/MLO), breast-level labels and lesion boxes. The provider-defined training/test split is retained; this adapter does not re-split or convert source labels.

### Mappings into OncoPrecision

| Original source | OncoPrecision contract |
|---|---|
| study_id | exam / grouping key; remains local |
| image_id | image key and DICOM filename stem |
| series_id | DICOM series cross-reference |
| laterality | image anatomy metadata |
| view_position | CC/MLO view metadata |
| breast_birads | breast-level assessment target |
| breast_density | breast composition target |
| split | original training/test split; preserved |
| finding_categories | finding taxonomy |
| finding_birads | finding-level assessment |
| xmin,ymin,xmax,ymax | lesion bounding box in source pixel coordinates |
| height,width | declared image geometry; cross-checked against decoded DICOM |

CSV source files are never rewritten. Unknown columns are preserved at source and ignored by the first adapter until explicitly mapped. Bounding boxes are checked for finite order and image-bound compliance. Rows are joined by image ID and study ID; study splits must be consistent. Four-view completeness is audited without silently dropping cases.

## Installation and local sign-in

From the repository root on Windows PowerShell:

~~~powershell
py -3 -m pip install -e ".[dev,datasets]"
py -3 -m oncoprecision.data_intelligence.cli login
py -3 -m oncoprecision.data_intelligence.cli access --dataset vindr-mammo
~~~

The login command uses the official browser/device authorization. Do not paste a password or token into ChatGPT, issue text, repository files or shell history.

The PhysioNet command-line utility stores its local sign-in in the current user's configuration directory. To revoke it, use:

~~~powershell
physionet logout
~~~

## Acquisition workflow

The default data directory is outside the repository:
- Windows: LOCALAPPDATA/OncoPrecision/datasets (the CLI creates vindr-mammo-1.0.0 beneath it)
- Other platforms: XDG_DATA_HOME/oncoprecision/datasets or ~/.local/share/oncoprecision/datasets (the CLI creates vindr-mammo-1.0.0 beneath it)

Set a different external drive before running if preferred:

~~~powershell
$env:ONCOPRECISION_DATA_ROOT = "D:\OncoPrecisionData"
~~~

Inspect the dataset catalog and a safe acquisition plan:

~~~powershell
py -3 -m oncoprecision.data_intelligence.cli catalog
py -3 -m oncoprecision.data_intelligence.cli plan --dataset vindr-mammo --profile annotations
py -3 -m oncoprecision.data_intelligence.cli plan --dataset vindr-mammo --profile all
~~~

The annotations profile retrieves only the three CSV files. The all profile retrieves those files plus all DICOM objects. The full profile is large (20,000 mammograms); make sure the destination has sufficient disk space.

Check access before downloading:

~~~powershell
py -3 -m oncoprecision.data_intelligence.cli access --dataset vindr-mammo
~~~

Run the official PhysioNet dry-run first:

~~~powershell
py -3 -m oncoprecision.data_intelligence.cli acquire --dataset vindr-mammo --profile all
~~~

Only start the download when the access check reports can_download: true and the plan is correct:

~~~powershell
py -3 -m oncoprecision.data_intelligence.cli acquire --dataset vindr-mammo --profile all --execute
~~~

The downloader uses the PhysioNet client for resumable transfer and provider SHA-256 verification. The adapter then audits the source CSVs, annotation joins, splits, four-view groups and DICOM path completeness. It creates an acquisition/audit manifest outside Git. No raw IDs or pixel data are written into the manifest summary printed to the terminal.

For a first, lower-bandwidth connector check, use --profile annotations --execute. The annotation-only audit does not claim that DICOM images have been acquired.

## Image Intelligence connection

After acquisition and source checksum verification:

~~~powershell
py -3 -m oncoprecision.data_intelligence.cli audit
py -3 -m oncoprecision.data_intelligence.cli sample-decode --sample-size 64 --seed 20261214
~~~

The sample decoder loads actual DICOMs through the central Image Intelligence reader and compares decoded matrix dimensions with the original breast-level annotation CSV. Its output identifies evidence as REAL_IMAGE_UNVERIFIED_PHYSICS; it does not claim physical detector validation.

The record iterator returns one DICOM path with the original breast assessment, density, view, laterality, split and attached finding boxes. The loader joins each source record to the central Image Intelligence DICOM reader and checks matrix dimensions and annotation consistency. Its task-target contract exposes breast assessment/density for classification, source boxes for detection, and explicit NOT_AVAILABLE flags for pixel masks and phantom measurements. Detection, tissue segmentation, classification and downstream experiment adapters can consume the same source record without duplicating dataset downloads.

**Split caveat:** the provider split is at the study/exam level. A stable patient identifier is not exposed by this connector, so patient-level independence is NOT verified. The adapter preserves the original train/test assignments and never claims patient-disjoint validation.

## Other datasets in the catalog

- **Mammo-MX:** reuse the existing Zenodo acquisition script; do not create a second downloader.
- **CBIS-DDSM:** local-import contract is registered. The remote source, release identity and applicable access terms must be verified before an automated downloader is added.
- **INbreast:** local-import contract is registered. Written access terms and source provenance are required before remote acquisition is automated.

These entries are not marked downloaded or connected to a live source. A future adapter must implement the same source identity, access control, manifest, checksum and schema-validation contracts.

## Evidence and limitations

- CI fixtures are synthetic and explicitly identified as synthetic.
- No real VinDr data is copied into this repository or CI.
- No remote acquisition is attempted until the licensee has authorized local PhysioNet access and explicitly runs the acquisition command.
- A successful CSV audit does not prove DICOM decodability; sample-decode is a separate gate.
- DICOM decode does not constitute anatomy ground truth, phantom QA or clinical validation.
