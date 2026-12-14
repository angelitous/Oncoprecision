# MVP-0A.1 — Run Integrity & Reproducibility Contract

**Status:** software implementation candidate; validation state must follow the CI evidence recorded on the implementation commit.  
**Scope:** local research-only dataset-intake runs produced by the existing OncoPrecision pipeline.  
**Schema:** run-integrity manifest `1.0`; supported dataset, pixel, dossier and intake-report schemas `1.0`.

## 1. Confirmed architecture

The implementation retains one processing route. The verifier is a post-processing assurance boundary; it is not a second intake implementation.

```mermaid
flowchart TD
    A[Local DICOM folder] --> B[Dataset intake and SHA-256 inventory]
    B --> C[Dataset governance and admission]
    C -->|ACCEPTED| D[AIME DICOM read and pixel decode]
    C -->|REJECTED or REQUIRES_REVIEW| Q[Retain governance evidence; ABSTAIN before AIME]
    D --> E[Stored and modality pixel representations]
    E --> F[Scanner characterization]
    E --> G[Image technical QC]
    F --> H[Per-file processing outcomes and study dossiers]
    G --> H
    Q --> H
    H --> I[Persist JSON and NPY artifacts]
    I --> J[Write run_integrity_manifest.json]
    J --> K[Finalize research_output with final report]
    K --> L[Write intake_report.json last]
    L --> M[Independent intake verify-run]
    M --> N[Verification report]
```

| Component | Input | Persisted output | Integrity invariant |
|---|---|---|---|
| Intake | Local folder, dataset record, protected identity key | `dataset_manifest.json` | Unique binary content has SHA-256 and duplicate multiplicity; paths and original identifiers are not emitted. |
| Governance | Dataset record and intake inventory | `governance_report.json`, `dataset_validation.json` | Admission is ACCEPTED, REJECTED or REQUIRES_REVIEW; only PASS proceeds to AIME. |
| Identity | DICOM patient/study/series/instance identifiers plus HMAC key | Pseudonymous fields in manifest/dossiers | Stable keyed linkage; not anonymity. |
| AIME | Accepted DICOM instances | Structured image records and pixel representations | Stored decoded values remain the source representation; derivatives have explicit lineage. |
| Scanner | Image acquisition metadata | `scanner_registry.json` and dossier references | Scanner class is not proof of unique physical device identity or calibration. |
| Image QC | Decoded pixels and metadata | Per-image and aggregate QC records | Technical QC is not diagnostic-quality assessment. |
| Dossier | Source entries, file outcomes, images, scanner and QC | `study_dossiers/*.json`, `study_dossiers_manifest.json` | Each unique source hash belongs to exactly one dossier; each dossier hash matches the producer convention. |
| Pixel persistence | Stored/modality arrays | `pixel_representation_manifest.json`, `pixel_representations/*.npy` | Each 2D NPY is reopened without pickle and checked for dtype, shape and pixel digest. |
| Run sidecar | Persisted JSON/NPY files and report base | `run_integrity_manifest.json` | Canonical sidecar hash binds the artifact inventory; path references remain in-root. |
| Verifier | Persisted run directory; optional source directory | Verification report JSON | Independent filesystem checks; no processing objects or DICOM decoder are required. |

## 2. Execution and compatibility

The legacy command remains:

```powershell
oncoprecision intake --input-dir ".\data" --dataset-record ".\dataset-record.json" --registry ".\registry.json" --output-dir ".\runs\dataset-intake"
```

Independent verification:

```powershell
oncoprecision intake verify-run --run-dir ".\runs\dataset-intake" --output-json ".\runs\verification-report.json"
```

Optional comparison with the original source folder:

```powershell
oncoprecision intake verify-run --run-dir ".\runs\dataset-intake" --source-dir ".\data" --output-json ".\runs\verification-report.json"
```

The verifier reads persisted artifacts only. It does not call `analyze_dataset_directory`, `ingest_directory`, `read_dicom`, scanner characterization or QC engines. Legacy schema-1.0 runs without a run sidecar remain inspectable with a warning; new runs must include and reference the sidecar.

## 3. Hashing contracts

### 3.1 Dataset manifest

The verifier reconstructs the existing producer hash over the dataset manifest payload, excluding only `created_utc` and `manifest_sha256`, using sorted-key compact UTF-8 JSON with `ensure_ascii=False` and `allow_nan=False`.

It independently checks:
- `file_count = sum(entry.duplicate_count)`;
- `unique_content_count = len(entries)`;
- every unique `file_sha256` appears once;
- the existing source-content digest is recomputed from sorted SHA-256 and byte-size pairs;
- non-empty study pseudonyms map to one patient pseudonym, series pseudonyms map to one study, and instance pseudonyms do not map to different source hashes.

A repeated binary file increases duplicate multiplicity; it does not become a second DICOM instance.

### 3.2 Pixel representations

The verifier reopens each referenced NPY using `numpy.load(..., allow_pickle=False)`. The array must be a non-object, two-dimensional NumPy array. It checks:
- declared representation and image references;
- exact dtype string and dimensions;
- expected content-addressed path `pixel_representations/{pixel_sha256}.npy`;
- pixel digest using the existing convention: SHA-256 over `dtype.str`, `repr(shape)` and contiguous C-order bytes.

The sidecar additionally hashes the exact NPY file bytes. A pixel-content hash is not proof that the image is de-identified.

### 3.3 Study dossier

The dossier digest uses the same canonical JSON convention as the producer, excluding `generated_utc` and `dossier_sha256`. The verifier checks dossier-manifest identity/hash/count references; complete, non-overlapping source-hash coverage; patient/study pseudonyms against source entries; image-to-source relationships; scanner-profile references; QC presence; and derived-pixel lineage.

### 3.4 Intake report and run-integrity sidecar

The JSON artifact records in the sidecar use canonical JSON digests after removing nested `created_utc` and `generated_utc` values. This keeps semantic artifact hashes stable when equivalent runs have different creation timestamps. It intentionally hashes parsed JSON content rather than whitespace or key ordering.

NPY records use exact file-byte SHA-256 and byte size. The report is a special record: the sidecar stores the canonical digest of the report base, excluding `generated_utc`, `integrity_manifest_sha256` and `report_sha256`. The final intake report then adds the sidecar hash and computes `report_sha256`, excluding only `generated_utc` and `report_sha256`. This avoids a circular hash dependency while still binding the report core to the sidecar.

For backward compatibility, `research_output.json` continues to embed the complete final `intake_report.json` verbatim. Its sidecar record uses `CANONICAL_RESEARCH_OUTPUT`: it removes only the top-level `intake_report` subobject before canonical JSON hashing. The report base is independently anchored by the special `CANONICAL_REPORT_BASE` record, and the verifier compares the embedded report base with the final report. This preserves the legacy serialization contract without introducing a circular dependency.

The sidecar does not hash itself. Its own canonical `manifest_sha256` is verified, and the final report references that digest. The final report artifact inventory lists the sidecar and final report; the sidecar inventory covers every other listed artifact plus the canonical report-base record. The final report is written last and remains the run-completion marker. The reported artifact count counts unique persisted paths rather than repeated validation checks.

## 4. Reference consistency

The verifier confirms that:
- final report dataset, source and duplicate counts match the dataset manifest;
- dataset validation points to the same manifest, counts and duplicate multiplicity;
- research output embeds the same dataset manifest and validation record;
- research output embeds the complete final intake report verbatim, and its report base agrees with the final report;
- the report's embedded copy is separately tied to the canonical report-base record while the remaining research-output payload is sidecar-hashed;
- every unique source hash has exactly one processing disposition in research output and in exactly one dossier;
- each dossier processing summary matches its per-file status counts and each processing record matches its source hash, intake status and pseudonymous identity;
- report processing-status and reason-code counts are recalculated from file-level dispositions rather than trusted as declared counts;
- the report's AIME decoded-image count and aggregate QC match research output, while scanner class/unresolved counts match the scanner registry;
- every image references an admitted source hash and the pseudonymous patient/study/series fields in the dataset manifest;
- every pixel representation matches its image representation declaration, including source-file hash, dtype, shape and pixel digest;
- every declared image representation has exactly one record in the pixel manifest;
- every dossier source hash exists exactly once in the dataset-wide dossier partition;
- dossier dataset/source-manifest lineage, image, scanner, QC and derived-pixel references resolve;
- artifact inventory and sidecar inventory agree.

Governance review/rejection is a valid persisted outcome. In those cases a run can be internally consistent with zero AIME images and zero NPY artifacts; verification does not convert a governance abstention into admission.

## 5. Optional source verification

When `--source-dir` is supplied, the verifier walks regular files, calculates SHA-256 and byte size, and compares the multiplicity of each `(sha256, byte_size)` pair against the dataset manifest. It reports only MATCH/MISMATCH and does not serialize source filenames or absolute paths.

Without `--source-dir`, `source_verification` is `NOT_REQUESTED`. The result is not evidence that the present source folder still corresponds to the intake manifest. A supplied but unavailable directory is `NOT_VERIFIABLE`.

## 6. Verification states and exit codes

| Status | Meaning | CLI exit |
|---|---|---:|
| `VERIFIED` | All internal checks pass and requested source comparison matches; no warnings. | 0 |
| `VERIFIED_WITH_WARNINGS` | Integrity checks pass with a declared limitation, such as source comparison not requested or a legacy run without a sidecar. | 0 |
| `FAILED` | A persisted artifact is inconsistent, missing after the completion marker, unsafe, corrupt or has a dangling reference. | 1 |
| `INCOMPLETE` | No final `intake_report.json` completion marker is present, or the run root is inaccessible. | 2 |
| `NOT_VERIFIABLE` | A required schema is unknown or requested source evidence cannot be inspected. | 2 |

A missing final intake report is never reported as a completed run. Unknown schema is not silently interpreted using a newer contract.

## 7. Stable reason codes

The implementation uses stable reason codes including:
- `RUN_REPORT_MISSING`, `RUN_REPORT_INVALID`, `RUN_DIR_NOT_VERIFIABLE`;
- `ARTIFACT_MISSING`, `ARTIFACT_INVALID`, `ARTIFACT_HASH_MISMATCH`;
- `DATASET_MANIFEST_INVALID`, `DOSSIER_HASH_MISMATCH`, `PIXEL_HASH_MISMATCH`, `PIXEL_ARTIFACT_INVALID`;
- `DANGLING_REFERENCE`, `UNSUPPORTED_SCHEMA`;
- `RUN_ARTIFACT_PATH_INVALID`;
- `SOURCE_SET_MISMATCH`, `SOURCE_DIR_NOT_VERIFIABLE`, `SOURCE_VERIFICATION_NOT_REQUESTED`;
- `REPORT_HASH_MISMATCH`, `RUN_INTEGRITY_MANIFEST_MISSING`.

Messages and checks contain no PatientName, PatientID, original DICOM UIDs, HMAC secret, local absolute path or DICOM pixel content.

## 8. Path and file safety

Every artifact reference must be relative to the resolved run root. The resolver rejects absolute paths, Windows drive paths, backslash separators, NUL bytes, `..` traversal, symlink components, non-regular files and extensions other than JSON/NPY. Resolved paths must remain under the run root. Source paths are used only for comparison and are never copied into verification output.

## 9. Limitations and assurance boundary

- SHA-256 provides content consistency and corruption detection, not a digital signature or proof of origin.
- The sidecar is local, unsigned and mutable. An actor with write access to the entire run can rewrite artifacts and recompute the sidecar/report hashes. External signing, trusted timestamps and WORM/object-lock storage are not implemented.
- Canonical JSON hashing deliberately excludes timestamp-only values. JSON formatting changes that preserve the parsed object are not treated as semantic tampering.
- Source-folder verification compares the current directory with the manifest; it cannot prove historical acquisition, chain of custody or source authenticity.
- Hashes do not establish DICOM de-identification, pixel privacy, rights, consent or institutional authorization.
- Scanner characterization does not identify a unique physical device. Image QC is not diagnostic quality. Synthetic E2E tests are software evidence only.
- No real cohort, external decoder comparison, new codec, clinical, regulatory or institutional validation is implied. MVP-0A remains PARTIAL / UNIT_AND_SYNTHETIC_TESTED and not release-ready.

## 10. Test matrix

| Test class | Representative verification |
|---|---|
| Canonical primitives | Canonical JSON SHA-256, file SHA-256, existing array digest convention. |
| Path security | Absolute/drive paths, traversal, backslash path, external symlink. |
| Positive integration | Synthetic authorized DICOM folder, duplicates, full CLI intake, independent source comparison. |
| Governance | ACCEPTED, REQUIRES_REVIEW and REJECTED runs; non-admitted runs do not process AIME pixels. |
| Adversarial integrity | Modify report, dataset manifest, dossier or NPY; remove dossier/NPY/report; recompute only a secondary sidecar hash. |
| Schema and source | Unsupported schema; original-source inventory mismatch; supplied but inaccessible source folder returns NOT_VERIFIABLE rather than FAILED. |
| Privacy | Verification report contains no synthetic patient identifier, name or source path. |
| Determinism | Equivalent source/config/identity key yields consistent dataset, pixel, dossier and final-report hashes. |
| Existing regression | Prior intake, DICOM, AIME representation, scanner, QC, pipeline and experiment-governance tests remain in the full suite. |
