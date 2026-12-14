# OncoPrecision — Dataset Connectivity Engine

**Status:** E0.28 engineering increment; read-only connector probes.  
**Scope:** Mammography source discovery and access verification. This is not a dataset downloader, ingestion pipeline, clinical system, or training authorization.

## Connector model

The connector registry is separate from the canonical task/dataset compatibility catalog. It records source-specific access mechanisms without asserting task eligibility or flattening different annotation semantics.

| Source | Connector | Registry state | Probe contract | Ingestion status |
|---|---|---|---|---|
| Mammo-MX | Zenodo record metadata API | CONNECTOR_IMPLEMENTED | Verify record ID, DOI, CC-BY-4.0 metadata and metadata-file inventory only. | Not implemented by this probe. |
| VinDr-Mammo | PhysioNet CLI access check | ACCESS_PENDING | Run \`physionet access vindr-mammo --version 1.0.0 --json\`; never run download. | Not implemented. Longitudinal patient identity remains unverified. |

The `access` status command can exit successfully even when requirements remain pending. The probe therefore checks both JSON fields `authenticated` and `can_download`, and only records `CONNECTIVITY_VERIFIED` if both are literal `true`. See the [PhysioNet CLI access contract](https://github.com/MIT-LCP/physionet#physionet-access).
| CBIS-DDSM | TCIA NBIA v4 collection metadata | ACCESS_PENDING | Requires a short-lived token in \`TCIA_NBIA_ACCESS_TOKEN\`; requests collection names only. | Source-native CSV/DICOM/ROI audit adapter integrated; no remote import. |
| INbreast | Local source audit adapter | BLOCKED | No remote endpoint is assumed. A local source can only be audited after access, release and written reuse terms are verified. | Audit only; no lawful-use or training admission. |
| EMBED Open Data | AWS S3 HeadBucket | ACCESS_PENDING | Run \`aws s3api head-bucket\` using HITI-provisioned credentials; no listing or object download. | Not implemented. Non-commercial-only research; model/weight/embedding release or commercialization prohibited. |

The state vocabulary is explicit: \`NOT_ASSESSED\`, \`ACCESS_PENDING\`, \`CONNECTOR_IMPLEMENTED\`, \`CONNECTIVITY_VERIFIED\`, \`SAMPLE_INGESTION_VERIFIED\`, \`FULL_INGESTION_VERIFIED\`, and \`BLOCKED\`. A metadata/access probe can reach only \`CONNECTIVITY_VERIFIED\`; it cannot claim sample or full ingestion.

## Safety properties

- HTTP probes use HTTPS with a provider hostname allowlist, bounded response size, bounded timeout and a fixed user agent.
- Zenodo probing reads the record metadata API only. It does not follow file links.
- TCIA probing uses the current NBIA v4 collection metadata service with an operator-provided bearer token. Patient, study, series and image endpoints are not called.
- VinDr probing invokes the current PhysioNet CLI `access` command and parses its JSON. It requires both `authenticated=true` and `can_download=true`; an exit code of zero alone is not access evidence. It never invokes `download`.
- EMBED probing issues S3 \`HeadBucket\` only. It does not list objects or read image data.
- Provider CLI output, account identity and credentials are not serialized in reports.
- INbreast is blocked until written reuse terms and a pinned source release are documented; public availability or a third-party mirror is not treated as a license.
- Reports are written outside the Git checkout. DICOM, crosswalks, DUA documents, tokens, keys and medical artifacts do not belong in Git.

## Usage

Inspect the registry without network access:

\`\`\`powershell
oncoprecision-connectivity catalog
\`\`\`

Probe the public Zenodo record metadata:

\`\`\`powershell
oncoprecision-connectivity probe --dataset mammo-mx-17740027
\`\`\`

After requesting NBIA API credentials from TCIA and obtaining a short-lived bearer token, set it only in the process environment and probe collection metadata:

\`\`\`powershell
$env:TCIA_NBIA_ACCESS_TOKEN = "<short-lived-token>"
oncoprecision-connectivity probe --dataset cbis-ddsm
Remove-Item Env:TCIA_NBIA_ACCESS_TOKEN
\`\`\`

After the operator has completed the PhysioNet account and DUA workflow:

\`\`\`powershell
physionet access vindr-mammo --version 1.0.0 --json

The `access` status command can exit successfully even when requirements remain pending. The probe therefore checks both JSON fields `authenticated` and `can_download`, and only records `CONNECTIVITY_VERIFIED` if both are literal `true`. See the [PhysioNet CLI access contract](https://github.com/MIT-LCP/physionet#physionet-access).
oncoprecision-connectivity probe --dataset vindr-mammo
\`\`\`

For EMBED, complete HITI Lab account registration, application review and credential issuance first; configure the HITI-provided AWS credentials through the AWS CLI and run:

\`\`\`powershell
oncoprecision-connectivity probe --dataset embed-open-data
\`\`\`

A multi-source probe is available:

\`\`\`powershell
oncoprecision-connectivity probe --dataset all --output-json D:/OncoPrecisionData/reports/connectivity-probe.json
\`\`\`

It writes a minimized status/evidence report only. Failed access checks return a non-zero exit code.

## Current authorization and scientific boundaries

- **Mammo-MX:** the public Zenodo record can be inspected, but local AIME admission, privacy review and patient grouping still need independent evidence. Reader density and BI-RADS labels are not pixel masks or histopathology.
- **VinDr-Mammo:** PhysioNet access requires a registered user and signed DUA. Public study/exam identifiers do not establish longitudinal patient identity; the access probe does not solve that issue.
- **CBIS-DDSM:** TCIA metadata discovery does not establish participant-to-DICOM PatientID linkage. The local importer requires an externally verified participant crosswalk and preserves source annotation roles.
- **INbreast:** the reviewed literature does not provide sufficiently verified written reuse terms. Written rights and coordinate/patient-linkage audits remain outstanding.
- **EMBED:** HITI Lab requires a portal account, approved application and issued credentials for 90 days. Its DUA restricts use to non-commercial research in an academic/non-profit organization, prohibits sharing/distribution/publication/reproduction of data, and prohibits release or commercialization of models, weights or embeddings produced using EMBED. It is therefore incompatible with a commercial model release absent alternate written permission.

## Independent GO decisions

The report implements separate decisions for database connectivity, real-data ingestion and model training. All are **NO by default**. A successful provider probe cannot promote ingestion or training. Database GO also requires the complete approved-source set and independent evidence for source rights, privacy/security, patient identity/grouping, storage and identity ports, data contracts, experiment provenance and CI on the exact code head.

The software gate evaluator accepts literal evidence flags for deterministic behavior. Those flags are not cryptographic verification of legal documents; the governance owner must independently validate the underlying source agreements and institutional approvals before treating a gate as satisfied.

## External provider documentation

- Zenodo record API: https://developers.zenodo.org/#records
- TCIA API guides: https://www.cancerimagingarchive.net/tcia-api-guides/
- Current NBIA v4 API reference: https://cbiit.github.io/NBIA-TCIA/
- PhysioNet VinDr-Mammo: https://physionet.org/content/vindr-mammo/1.0.0/
- HITI Lab EMBED Open Data access: https://docs.hitilab.com/docs/datasets/embed/open-data-faq
- HITI Lab EMBED download instructions: https://docs.hitilab.com/docs/datasets/embed/open-data-download
- INbreast publication: https://pubmed.ncbi.nlm.nih.gov/22078258/


