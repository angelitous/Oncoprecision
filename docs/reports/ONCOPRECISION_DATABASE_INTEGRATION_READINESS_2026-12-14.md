# ONCOPRECISION — DATABASE INTEGRATION READINESS REPORT

**Assessment date:** 2026-12-14  
**Repository:** \`angelitous/Oncoprecision\`  
**Implementation branch:** \`rebuild/database-connectivity-20261214\`  
**Base:** \`feat/platform-integration-e026-20261214\` at \`6728daaae8f01bfc4a907df2a70fad537bbd5693\`  
**Product status:** research prototype only; not a medical device; not for clinical use.

## Executive decision

\`GO_FOR_DATABASE_CONNECTIVITY: NO\`  
\`GO_FOR_REAL_DATA_INGESTION: NO\`  
\`GO_FOR_MODEL_TRAINING: NO\`

This increment integrates the CBIS-DDSM/INbreast source-audit adapters and adds source-specific read-only access probes. It does not claim a real database or dataset connection: the new probes have not been executed with approved provider credentials, institutional governance evidence is incomplete, and no authorized sample has been ingested.

## 1. Implemented components

- Added a versioned connectivity registry and required state vocabulary for Mammo-MX, VinDr-Mammo, CBIS-DDSM, INbreast and EMBED.
- Added a bounded HTTPS Zenodo probe that checks the Mammo-MX record ID, DOI, license metadata and metadata-file inventory without following file links.
- Added a current NBIA v4 collection-metadata probe for CBIS-DDSM. It requires an operator-provided bearer token and never requests patient, study, series or image metadata.
- Added restricted-source access checks for PhysioNet and HITI Lab's EMBED S3 bucket. Neither command invokes download or object listing.
- Integrated the source-native CBIS-DDSM and INbreast audit adapters from the existing development branch. These produce audit indexes only; they do not establish rights or canonical training admission.
- Added CLI commands \`oncoprecision-connectivity catalog|probe\` and \`oncoprecision-source audit-cbis-ddsm|audit-inbreast\`.
- Added synthetic unit tests for metadata parsing, auth gates, safe command invocations, error states and fail-closed GO decisions.
- Reports are minimized and must be written outside Git. No DICOM, crosswalk, credential, DUA or research data is committed.

## 2. Repository and branch state

\`main\` remains at \`6f6d5ea23a8f8b743bd290093bdd06d3be37287f\` and was not modified. PR #20 remains open/draft and is not merged. PR #18 remains open/draft and is not merged. This implementation is additive on top of the PR #20 platform-integration branch; no divergent branch was force-merged.

## 3. Modules 01–05 integration status

| Module | Status | Evidence boundary |
|---|---|---|
| 01 Data Intelligence & Dataset Foundation | PARTIAL | Unified source catalog, AIME governance, source audit adapters and read-only probes exist. No full real import. |
| 02 Image Intelligence & Validation | PARTIAL | DICOM reader and synthetic technical-QC tests exist. Codec, privacy and physical validation remain incomplete. |
| 03 Detection Intelligence | PARTIAL | Candidate, spatial annotation and synthetic benchmark infrastructure exist. Real cohort admission and training remain blocked. |
| 04 Tissue & Quantitative Characterization | PARTIAL | BCQE/FCM baseline and partial NVCE/MLLE/TissueSeg/Density pathways exist; scientific reference validation remains incomplete. |
| 05 Experiment Intelligence & Platform Integration | PARTIAL | Local experiment registry/provenance and E0.26/E0.27 runtime exist; module-to-module runtime conformance is not fully verified. |

## 4. TC04 six-pathway status

| Pathway | Status | Main blocker |
|---|---|---|
| BCQE + FCM | PARTIAL | Intensity clustering is unsupervised; no anatomical tissue interpretation without independent references. |
| NVCE | INCOMPLETE | Feature definitions exist in prior work; stability and cross-dataset evaluation remain incomplete. |
| MLLE | PARTIAL | 2D measurement engine and geometric phantoms exist; verified masks and PixelSpacing validation remain required. |
| TissueSeg | BLOCKED for real training | Expert-approved masks, adjudication and governance are not admitted. |
| Density D1–D4 | PARTIAL | Reader ordinal task only; not tissue masks or pathology. |
| TC04 orchestration | PARTIAL | Contracts and experiment handoff exist; full real-data pathway validation is absent. |

## 5. Dataset-specific connectivity status

| Dataset | Status | Connector/probe | Outstanding evidence |
|---|---|---|---|
| Mammo-MX | CONNECTOR_IMPLEMENTED | Zenodo record metadata API; existing local audit/B0 path | Live probe from operator environment, AIME admission, privacy review and verified patient grouping. |
| VinDr-Mammo | ACCESS_PENDING | PhysioNet CLI access check; existing annotation audit | Registered account, signed DUA, local authorization and stable patient-level linkage. |
| CBIS-DDSM | ACCESS_PENDING | NBIA v4 collection metadata probe; local CSV/DICOM/ROI audit adapter | NBIA token, source rights/AIME admission, pinned release and participant-to-DICOM PatientID crosswalk. |
| INbreast | BLOCKED | Local XML/DICOM audit adapter | Written reuse terms, pinned release, patient crosswalk and coordinate semantics. |
| EMBED Open Data | ACCESS_PENDING | AWS S3 HeadBucket probe | HITI Lab approved application, current temporary credentials, DUA review, release pin and task compatibility. DUA prohibits commercial model/weight/embedding release. |

No dataset is CONNECTIVITY_VERIFIED, SAMPLE_INGESTION_VERIFIED or FULL_INGESTION_VERIFIED by this implementation commit. Connector code being present is not proof of a successful live connection.

## 6. Access and licensing status

- Mammo-MX is discoverable through its public Zenodo record. The recorded CC-BY-4.0 license requires attribution and remains subject to local AIME/privacy review.
- VinDr-Mammo uses PhysioNet Restricted Health Data License/DUA 1.5.0; access is restricted to registered users who sign the dataset-specific agreement. The license restricts use to lawful scientific research.
- CBIS-DDSM is distributed through TCIA; the exact collection citation/use policy and AIME evidence must be retained for the pinned release.
- INbreast has no sufficiently verified written reuse terms in the current source dossier. Public availability or a third-party mirror is not authorization.
- EMBED Open Data requires a HITI Lab portal account, approved application and issued credentials for a 90-day access window. Its DUA limits use to non-commercial research within an academic/non-profit organization, prohibits sharing/distributing/publishing/reproducing data, and prohibits release or commercialization of models, weights or embeddings generated using EMBED. This makes EMBED unsuitable for a commercial product's model-training lineage absent alternate written permission.

## 7. Data integrity and patient leakage

- CBIS-DDSM adapter requires an external participant-to-DICOM patient crosswalk and preserves ROI-mask coordinates on the original ROI-mask pixel grid.
- INbreast adapter retains source polygons and does not infer coordinate origin/orientation from unverified fields; missing contours remain UNKNOWN.
- VinDr study/exam IDs are not accepted as stable longitudinal patient IDs.
- Mammo-MX patient tokens and local identity mapping remain subject to verified crosswalk, AIME and privacy review.
- No real data was imported in this increment; leakage resistance on real patient-level records is NOT VERIFIED here.

## 8. Test and CI evidence

New synthetic tests cover metadata parsing, provider command invocation shape, source-adapter reconciliation, negative/error states and fail-closed GO decisions. On the code-bearing commit `e4f4702ac191b856c82f74910646a8ee863e2414`, GitHub Actions run [49414401218](https://github.com/angelitous/Oncoprecision/actions/runs/49414401218) passed the complete assurance job: **845 passed, 9 skipped** (all nine skips were Torch-dependent tests because Torch was not installed in the CI development environment), 73% overall branch coverage, Ruff, mypy, Bandit, compileall, source/wheel build, clean wheel install and CLI smoke tests. The production dependency audit passed in the same run. Detection/U-Net synthetic CPU smoke run [49414401314](https://github.com/angelitous/Oncoprecision/actions/runs/49414401314) also passed. The subsequent `14b7456` and report-update commits are documentation/state-only and do not alter the tested source or tests; the exact final documentation head's CI must still be observed before release. These are software/synthetic validations, not real-source connectivity, authorized sample ingestion or training evidence.

## 9. Governance gate matrix

| Gate | Status | Reason |
|---|---|---|
| R0 clean foundation | PASS on prior integrated branch | Existing package and CI foundation. |
| R1 intake/AIME | PARTIAL | External rights, privacy and real source verification incomplete. |
| R2 image/physics/QC | PARTIAL | Technical engines exist; codec/physical validation incomplete. |
| R3 ROI/anatomy | PROTOTYPE | Expert masks and anatomical validation pending. |
| R4 BCQE | PARTIAL | FCM baseline; no tissue-ground-truth claim. |
| R5 NVCE/MLLE | PARTIAL / INCOMPLETE | Feature and measurement validation incomplete. |
| R6 detection | PARTIAL | No real cohort admission or verified patient linkage for relevant source. |
| R7 malignancy | BLOCKED | No audited lesion-to-patient-to-specimen histopathology mapping. |
| R8 uncertainty/QC | PARTIAL | OOD/calibration/uncertainty policy incomplete. |
| R9 generalization | PARTIAL | External patient cohort evidence missing. |
| R10 research demo | PARTIAL | No validated full real-data workflow. |
| R11 hybrid deployment | NOT STARTED | External persistence/PACS/identity deployment not connected. |
| Legacy G0–G6 | See separate S1 snapshot below | G0–G6 names and status meanings come from sprint/S1 at cc2be5b601d5118b225d4b3daf0c03870c81c987 (2026-12-12); they are not aliases for R0–R11. |

### Legacy S1 gate snapshot — G0–G6 (not interchangeable with R0–R11)

Source: docs/STATE.md on sprint/S1, commit cc2be5b601d5118b225d4b3daf0c03870c81c987 (2026-12-12). These are the last explicitly recorded states in that S1 branch; they have not been re-evaluated by the E0.28 connectivity commit.

| Gate | Original meaning | Last recorded status | Recorded blocker / acceptance condition |
|---|---|---|---|
| G0 | Sealed asset | INCOMPLETE | Persistent local quarantine, verified external Git bundle/backup, legacy suite in isolated offline sandbox and G0 tag remained pending. |
| G1 | Reproducible core | BLOCKED | Reproducible source package and validated legacy CI were absent; close G0, finish D1–D4/D6–D7 and golden tests. |
| G2 | Data integrity | NOT STARTED | Mammo-MX acquisition had not run; source hashes, license/provenance and DICOM validation required. |
| G3 | Patient independence | NOT STARTED | No validated patient key; patient-level grouping and partitions required. |
| G4 | Sealed test | NOT STARTED | No sealed external test partition with separate access, permissions and hash controls. |
| G5 | Harness and baselines | NOT STARTED | No preregistered evaluation harness, metrics, thresholds and strong baseline with patient-grouped analysis. |
| G6 | Model provenance | NOT STARTED | Model/split/configuration provenance and artifact hashes/contracts were missing. |

The S1 record explicitly warns that passing ephemeral CI did not equal persistent quarantine, offline backup or sandbox verification. Do not infer a G0–G6 PASS from the newer E0.28 connector tests. Current integration-state decisions remain governed by the separate R0–R11 matrix above.

## 10. Outstanding blockers

1. Execute live metadata/access probes from the operator's authorized environment and retain minimized evidence.
2. Obtain and verify source-specific access agreements and institutional approval.
3. Establish and independently verify patient-level crosswalks where required.
4. Pin exact source releases, checksums and annotation semantics.
5. Implement resumable, integrity-verified ingestion only after explicit approval.
6. Validate DICOM transfer syntaxes/codecs and privacy controls on authorized representative samples.
7. Complete runtime conformance across Modules 01–05; current storage ports are local reference implementations, not connected PostgreSQL/S3/PACS services.
8. Run the complete CI suite on this exact commit and record the result.

## 11. Reproducibility evidence

The connector registry is versioned JSON; probe results include connector ID, status, UTC timestamp, endpoint and minimal evidence. No raw provider output, credentials or medical artifacts are retained. Existing Experiment Intelligence remains the single experiment/run authority; no duplicate registry was introduced.

## 12. Exact next actions

1. Run \`oncoprecision-connectivity catalog\` after installing this branch.
2. Run the Mammo-MX public metadata probe and save the report outside Git.
3. Request TCIA NBIA API credentials and run the CBIS collection probe with a short-lived token.
4. Complete PhysioNet account/DUA and HITI Lab application/credential workflows before restricted-source probes.
5. Resolve INbreast written terms before local audit. Treat EMBED as research-only and exclude it from any commercial model release unless HITI Lab explicitly grants different written terms.
6. For approved sources, create a verified access/rights dossier and patient-linkage evidence before sample ingestion.
7. After those gates pass, implement source-specific resumable importers and run authorized-sample validation. Only then consider separate GO decisions for ingestion and training.

