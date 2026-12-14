# Local Research Platform — Modules 01–05

**Runtime:** `oncoprecision_platform` 0.1.0  
**API:** FastAPI on loopback only  
**Persistence:** SQLite + content-addressed local artifact store  
**Status:** executable research control plane; not a clinical system.

## Implemented modules

| Module | Executable component | Current scope |
|---|---|---|
| 01 — Data Intelligence | `identity.py`, dataset routes and `PlatformStore.register_dataset` | immutable dataset/version manifest, access-basis reference, HMAC-SHA256 patient grouping and patient-level partition manifest |
| 02 — Image Intelligence | `dicom.py`, DICOM/ROI routes | native-scale single-frame MG decoding, safe geometry checks, DICOM pixel-padding exclusion, technical QC, ROI/hash/provenance and MLO pectoral review state |
| 03 — Detection Intelligence | candidate routes and `PlatformStore.register_candidate` | source-image-bound 2D bounding boxes and masks with UNVERIFIED / REVIEWER_VERIFIED / ADJUDICATED / EXPERT provenance states; this is a reference registry, not a trained detector |
| 04 — Tissue & Quantitative Characterization | existing `bcqe` package + platform FCM route | validated Module 01/02/03 input bundle → exploratory FCM B0 → immutable result envelope and local artifacts |
| 05 — Experiment Intelligence | `LocalModule05RegistryClient` and local SQLite registry | content-addressed event validation, idempotent registration, immutable payload, local-only registration receipt |

There are no guessed HTTP endpoints for services that are not independently deployed. The modules run behind one local control-plane API and share explicit contracts.

## Install and start on Windows

Run from a clean checkout. PowerShell commands:

```powershell
python -m pip install -r requirements-tc04.txt

$env:OP_API_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(48))"
$env:OP_SUBJECT_HMAC_KEY = python -c "import secrets; print(secrets.token_urlsafe(48))"
$env:OP_DATA_ROOT = Join-Path $env:LOCALAPPDATA "OncoPrecision\platform-data"
$env:ONCOPRECISION_CODE_COMMIT = git rev-parse HEAD
$env:ONCOPRECISION_ENVIRONMENT_ID = "local-research"
python -m oncoprecision_platform
```

The API listens on `http://127.0.0.1:8765`. OpenAPI documentation is available at `/docs`. `OP_API_TOKEN` and `OP_SUBJECT_HMAC_KEY` must each contain at least 32 bytes. They are read from process environment and are never written to the database. Keep the same HMAC key across dataset sessions when stable patient pseudonyms are required.

Set `OP_DATA_ROOT` to a location **outside the Git checkout**. On Windows, ensure the folder inherits restrictive user-only NTFS ACLs and resides on an encrypted volume. On Linux/macOS, the service attempts mode 0700 for directories and 0600 for files. The artifact store itself is not encrypted; the original DICOM contains source metadata and must be treated as sensitive.

The CLI refuses a non-loopback bind host. All API routes except `/healthz` require `Authorization: Bearer <OP_API_TOKEN>`. There is one local administrator token, not multi-user RBAC. Do not expose this API through a public tunnel, reverse proxy, or cloud ingress.

## Data and execution flow

### 1. Module 01 — register dataset and patient groups

First derive a HMAC patient-group manifest from source subject identifiers. Raw identifiers are processed in memory and are not returned or persisted:

```http
POST /v1/datasets/derive-patient-groups
Authorization: Bearer <token>
Content-Type: application/json
```

```json
{
  "dataset_id": "Mammo-MX",
  "dataset_version": "zenodo-17740027-v1.0.0",
  "source_subjects": [
    {"source_subject_id": "source-id-001", "partition": "UNASSIGNED"},
    {"source_subject_id": "source-id-002", "partition": "UNASSIGNED"}
  ]
}
```

The response contains only HMAC-SHA256 subject keys and partitions. The subject-key formula is intentionally compatible with the existing Mammo-MX B0 runner. Study keys use a separate namespace. A subject cannot be assigned to more than one partition in the same manifest.

Register the immutable dataset record:

```http
POST /v1/datasets
Authorization: Bearer <token>
Content-Type: application/json
```

Body shape:

```json
{
  "dataset_manifest": {
    "dataset_id": "Mammo-MX",
    "dataset_version": "zenodo-17740027-v1.0.0",
    "source_id": "zenodo:17740027",
    "license_id": "REVIEWED_LICENSE_ID",
    "access_basis_id": "REVIEWED_ACCESS_BASIS_ID"
  },
  "patient_group_manifest": {
    "dataset_id": "Mammo-MX",
    "dataset_version": "zenodo-17740027-v1.0.0",
    "grouping_method": "HMAC-SHA256_V1",
    "groups": [
      {"subject_key": "<64-hex-hmac>", "partition": "UNASSIGNED"}
    ]
  }
}
```

Dataset versions are immutable: the same version and same manifests are idempotent; changed manifest content returns a conflict. The platform records the supplied access/license references; it does not independently adjudicate license rights or dataset access terms.

### 2. Module 02 — DICOM ingestion and ROI

`POST /v1/images` accepts multipart fields:
- `dicom_file`: one mammography DICOM.
- `metadata_json`: dataset ID/version and either precomputed `subject_key`/`study_key`, or source subject/study IDs for in-memory HMAC derivation.

The decoder requires `Modality=MG`, one frame, one sample per pixel, valid 2D pixel data and MONOCHROME1/2. It preserves the native pixel matrix and stored integer scale. No 8-bit conversion, resizing, rescale LUT, or presentation inversion is performed.

It records safe technical metadata only, plus:
- decoded matrix shape/dtype hash;
- source DICOM SHA-256;
- view/laterality/image type;
- PixelSpacing values and structural validation status;
- BurnedInAnnotation / RecognizableVisualFeatures state;
- PixelPaddingValue / PixelPaddingRangeLimit.

Multi-frame/DBT and unsupported image geometries are rejected. Burned-in identifiers or recognizable visual features require review. Unknown privacy flags generate QC warnings. The ROI service accepts a `.npy` 2D binary mask whose dimensions and array hash must match the stored image. Masks overlapping DICOM pixel-padding values are rejected. For MLO, pectoral exclusion must be explicitly recorded as `EXCLUDED` or `NOT_APPLICABLE` before the integrated TC04 gate passes.

`POST /v1/images/{image_sha256}/roi` multipart fields: `mask_file`, `status` (`MODEL`, `EXPERT`, `ADJUDICATED`), `provenance`, `pectoral_exclusion_status`, and optional `annotator_key` (required for expert/adjudicated masks).

### 3. Module 03 — candidate references

`POST /v1/images/{image_sha256}/candidates` accepts a source-image-bound `BBOX_2D` candidate. Bounding boxes are checked against source image coordinates.

`POST /v1/images/{image_sha256}/candidates/mask` accepts a 2D binary `.npy` mask. Candidate masks are checked against image dimensions and DICOM pixel padding. Both paths default to `UNVERIFIED`; verified states require a source reference and pseudonymous annotator key. Candidate verification is never inferred from a model score.

No detector weights, lesion localizer, or model performance claim are included in this module. Model-based detection remains dependent on eligible spatial annotations and the project’s training/evaluation gates.

#### Candidate verification and adjudication ledger

Candidate creation is always `UNVERIFIED`. The create endpoints reject any attempt to set `REVIEWER_VERIFIED`, `EXPERT`, or `ADJUDICATED` directly. Every status promotion must pass through the append-only verification event API:

```http
POST /v1/candidates/{candidate_key}/verification-events
Authorization: Bearer <token>
Content-Type: application/json
```

```json
{
  "expected_current_status": "UNVERIFIED",
  "verification_status": "REVIEWER_VERIFIED",
  "verification_source_id": "annotation-session-qa-001",
  "annotator_key": "<64-hex-pseudonymous-annotator-key>"
}
```

Read the current state and full event chain with:

```http
GET /v1/candidates/{candidate_key}/verification-events
Authorization: Bearer <token>
```

The transition graph is deliberately monotonic:

- `UNVERIFIED → REVIEWER_VERIFIED | EXPERT | ADJUDICATED`
- `REVIEWER_VERIFIED → EXPERT | ADJUDICATED`
- `EXPERT → ADJUDICATED`
- `ADJUDICATED` is terminal; downgrade or replacement requires a new candidate record and provenance.

Each event has a deterministic event ID, sequence number, previous-event pointer and chain hash. Repeating the same request is idempotent; a stale `expected_current_status` returns HTTP 409. SQLite triggers reject event-row updates and deletes. A migration baseline is emitted for pre-existing candidate rows without reconstructing or fabricating reviewer history.

Use opaque, non-PHI `verification_source_id` tokens and a pseudonymous SHA-256/HMAC annotator key. The service cannot establish a person's professional credentials; `EXPERT` records the asserted workflow state, not an independently verified license. This ledger is application-level append-only/tamper-evident storage, not WORM storage, a qualified electronic signature, or a clinical audit system. Candidate verification does not make a candidate a pathology-confirmed ground-truth label.

### 4. Module 04 — execute FCM B0 on a validated bundle

```http
POST /v1/tc04/fcm/{image_sha256}
Authorization: Bearer <token>
Content-Type: application/json
```

Example:

```json
{
  "config": {"max_iter": 80, "chunk_size": 120000},
  "seeds": [42, 43, 44],
  "perturbation_std": 0.005,
  "allow_qc_warning": false
}
```

Execution fails closed unless dataset/group provenance, image and ROI hashes, dimensions, accepted QC, MLO pectoral state, and PixelSpacing requirements for physical measurements are met. FCM maps and result envelopes are stored under the external data root; the API returns hashes and aggregate stability metrics, not patient-level maps.

FCM remains an exploratory intensity partition. Cluster IDs are not tissue labels. This route does not execute Density, TissueSeg, supervised tissue segmentation, or a detector.

#### NVCE — image-derived quantitative feature extraction

```http
POST /v1/tc04/nvce/{image_sha256}
Authorization: Bearer <token>
Content-Type: application/json
```

```json
{
  "noise_levels": [0.001, 0.003, 0.005],
  "random_state": 42,
  "allow_qc_warning": false
}
```

The service reuses the same declared B0 percentile normalization (1st–99th percentile inside the accepted breast ROI) and runs the NVCE catalogue against the normalized signal. The current local adapter computes the image-only descriptors and leaves FCM occupancy features absent until a separately persisted FCM map is explicitly supplied; it does not fill or infer those values. The result records catalogue hash, computed feature IDs, definitions, normalization metadata and single-image perturbation diagnostics. Those diagnostics are not test-retest reliability or population-level reproducibility.

#### MLLE — 2D candidate geometry measurements

```http
POST /v1/tc04/mlle/{image_sha256}
Authorization: Bearer <token>
Content-Type: application/json
```

```json
{
  "require_physical_geometry": true,
  "allow_qc_warning": false
}
```

MLLE measures all Module 03 candidate references attached to the source image. Bounding boxes remain bounding-box measurements and never become lesion-contour areas. Binary masks are measured as connected 2D components. Physical dimensions and areas are emitted only when Module 02 `PixelSpacing` passed the upstream validation contract; setting `require_physical_geometry` to `true` fails closed when that requirement is not met. Each measurement retains the candidate key, verification state and measurement-source type. The output scope is 2D projected geometry, not true 3D tumor size or pathology truth.

Both routes persist a run-specific `result.json` outside the repository. Retrieve it through the authenticated allow-listed artifact route: `GET /v1/runs/{run_id}/artifacts/result.json`.

### 5. Module 05 — register an experiment

`POST /v1/experiments/register-run/{run_id}` reads the local validated TC04 result, builds the versioned Module 04 → Module 05 event, writes a content-addressed outbox record, and registers the event in the local SQLite registry. The receipt must validate against `tc04-module05-registry-receipt.v1.schema.json` and echo the exact idempotency key and experiment ID.

The event contains stable pseudonymous subject/image keys and artifact hashes; these are linkable pseudonyms, not anonymous data. Registration is therefore restricted to `LOCAL_RESTRICTED`. No central/cloud transfer is implemented. The API response returns a receipt and event hash, not the underlying patient-linked payload.

## Persistence and privacy

- Database: `platform.sqlite3` outside Git.
- Binary artifacts: content-addressed by SHA-256 under `artifacts/<prefix>/<digest>`; reads re-verify the digest.
- Runs and outbox: external `runs/` directory with result/artifact references.
- Raw DICOM is preserved locally, including its original metadata. Source filenames are not retained. The service does not upload DICOM, ROI, candidate masks, result maps or pseudonyms.
- The HMAC secret is not stored. If the secret is lost or rotated, existing patient pseudonyms cannot be recomputed.
- One bearer token currently represents the local operator. This is not an enterprise multi-user/RBAC deployment, encrypted database, retention-management service, or clinical-grade audit system.

## Validation

The API tests use synthetic DICOM and masks only. They verify HMAC compatibility, immutable dataset/group manifests, native 12-bit ingestion, multi-frame rejection, burned-in privacy review, padding exclusion, ROI and candidate geometry, FCM execution from a validated Module 02 bundle, Module 05 receipt validation, and registration idempotency.

Install dependencies and run the suite using the command in `README-TC04.md`. CI is an engineering test; it does not close the G0–G6 governance gates.

## Explicit non-claims and blockers

- No real Mammo-MX, VinDr-Mammo, CBIS-DDSM, INbreast or EMBED cohort has been acquired/processed by this new service layer.
- Dataset source/license/access references are stored but not legally or externally verified by the platform.
- No trained detection, malignancy, Density or TissueSeg model is produced.
- No clinical validation, diagnostic use, sensitivity/specificity claim or regulatory approval is implied.
- The local service architecture does not close G0, G1, G2, G3, G4, G5 or G6 in `docs/STATE.md`. Model training remains blocked until the approved governance sequence and written authorization are completed.
