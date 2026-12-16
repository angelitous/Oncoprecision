# OncoPrecision MVP 0.1 — Execution Backlog

**Authority:** \`docs/product/MVP_0_1_BUILD_SPEC.md\`  
**Detailed instructions:** \`MVP_PHASE_INSTRUCTIONS_P0_P5.md\`, \`P6_P10.md\`, \`P11_P15.md\`.  
**Rule:** reuse existing tested modules; do not rewrite a capability merely to create a new file. Every epic ends with code/tests/evidence/status update.

## E0 — Research and development control
- [x] E0.1 Create separate machine-readable pathways/protocols for ROI, BCQE, full-field detection, pathology-linked malignancy and physical QA; retain dataset-intake/governance.
- [x] E0.2 Link pathway source/test paths and module IDs to the master validation matrix; validate the six-pathway catalog.
- [ ] E0.3 Record evidence levels and a reproducible baseline report for current CI.
- [ ] E0.4 Freeze research-only intended-use statement, data rights and model claim boundaries.
- [x] E0.5 Integrate MVP-0A through MVP-0E release tiers into the machine-readable validation matrix; keep the FULL_PLATFORM gate separate.
- [x] E0.6 Add mandatory continuous code-assurance policy, PR traceability contract and independent full-diff review checklist.
- [ ] E0.7 Establish measured branch-coverage baselines and critical-module floors after the first coverage report is reviewed.
- [ ] E0.8 Configure and verify repository branch protection so required CI checks cannot be bypassed.
- [ ] E0.9 Reduce the recorded Mypy debt of the legacy CLI/DQE/NPS modules by module-specific contracts and tests; expand the CI target only after each slice passes.
- [x] E0.10 Implement strict machine-readable evidence, pathway and protocol contracts with cross-reference validation, patient-grouped cohort split rules and protocol-lock integrity.
- [x] E0.11 Add strict experiment manifests, local append-only run events, artifact hashes, deviations and verification.
- [x] E0.12 Add external source-audit ledger and allowlisted bounded metadata retrieval.
- [x] E0.13 Add immutable protocol snapshots/freeze receipts and new protocol/experiment identity for primary endpoint changes.
- [x] E0.14 Add verified experiment run receipts, strict endpoint/result-report binding, file hash/size validation, atomic result and successful terminal events, and post-registration artifact re-verification.
- [x] E0.15 Deliver the first allowlisted deterministic synthetic pathway adapter for dataset-intake/governance; keep clinical model/reader/physical runners out of scope until their data and references are approved.
- [ ] E0.16 Capture an immutable run-input snapshot and bind the exact consumed source/intake/configuration bytes for the full execution lifetime; current adapter revalidates before writing outputs but does not lock the filesystem during execution.

### E0.20 — Multi-dataset, multi-pathway training and benchmark integration
- [x] E0.20.1 Define task families, targets, reference-standard types, model/analysis methods, primary metrics and grouping units for ROI, BCQE, NVCE, MLLE, detection, lesion segmentation, pathology-linked malignancy, physical QA and uncertainty.
- [x] E0.20.2 Add a task/dataset compatibility registry separating Mammo-MX, VinDr-Mammo, CBIS-DDSM, INbreast, local expert-mask cohorts and phantom/repeat-block data.
- [x] E0.20.3 Add a fail-closed eligibility evaluator: POTENTIAL_AFTER_AUDIT pairs require each explicit evidence gate to be literal true; blocked reference-standard pairs cannot train.
- [x] E0.20.4 Retain the Mammo-MX reader-density CNN as one BCQE auxiliary task adapter, not the whole MVP training system.
- [ ] E0.20.5 Implement a shared manifest-driven task-run contract that binds task, source dataset/version, source/reference semantics, patient/block split, model/config, code/environment, seeds and output artifacts to the existing Experiment Registry (no parallel registry).
- [ ] E0.20.6 Complete ROI whole-breast/pectoral mask adapters and U-Net baseline after dual-reader annotation/adjudication.
- [ ] E0.20.7 Complete BCQE B0/B1/B2 FCM comparative runners and B3 supervised tissue segmentation only after expert tissue masks exist.
- [ ] E0.20.8 Complete NVCE feature registry, nested patient-level feature selection, stability/domain analysis and validation-only probability calibration.
- [ ] E0.20.9 Complete MLLE unit-safe 2D measurements and repeatability/agreement evaluation.
- [ ] E0.20.10 Complete source-specific VinDr/CBIS-DDSM/INbreast spatial annotation adapters, full-field/tiling coordinate contracts and a patient-grouped detection baseline with FROC.
- [ ] E0.20.11 Complete lesion-segmentation adapters only where pixel contours/masks are available and adjudicated.
- [ ] E0.20.12 Keep malignancy BLOCKED until image-lesion-patient-specimen-pathology linkage and label adjudication pass; then build a separate lesion classifier.
- [ ] E0.20.13 Integrate task-specific uncertainty, QC/abstention, patient-clustered evaluation and reproducible dossiers without pooling incompatible reference standards.
- [ ] E0.20.14 Implement cross-dataset training/domain adaptation only as a separate preregistered experiment with label harmonization and held-out-source evaluation.
- [ ] E0.20.15 Validate physical QA separately using approved phantom acquisition blocks, traceable measurements and qualified physicist review.

**E0.20 gate:** the shared registry/orchestrator does not make every pathway trainable. Each task must pass its own source, annotation/reference, rights, patient linkage and evaluation gates. A blocked task must emit BLOCKED/NOT_AVAILABLE.

## E1 — Data Intake & Governance
- [ ] E1.1 Audit Mammo-MX version, license, dictionary, patient key and annotation fields.
- [ ] E1.2 Audit VinDr-Mammo rights, patient grouping, spatial boxes, class counts and negative-label semantics.
- [ ] E1.3 Audit candidate pathology cohort and exact lesion/patient linkage for malignancy.
- [ ] E1.4 Implement source adapters to canonical patient/exam/image/finding/reference records.
- [ ] E1.5 Reconcile patient/exam duplicates and create non-identifying dataset manifest.
- [ ] E1.6 Verify no PHI, raw UID, absolute path or HMAC key enters logs/repository.
- [x] E1.7 Extend the dataset-rights contract with explicit holder, use scope, redistribution/research conditions, authorization date/evidence, responsible intake party and consent/ethics/de-identification states; retain fail-closed three-state admission.
- [x] E1.8 Preserve one processing outcome and stable reason code per unique source hash, including partial AIME failures.
- [x] E1.9 Emit a pseudonymized patient/study dossier with source/derived hash lineage, scanner references, per-file outcomes, QC and a final run report.
- [x] E1.10 Implement independent `intake verify-run` over persisted run artifacts, NPY pixel hashes, dossier/report references, path safety, per-file processing dispositions, report-counter reconciliation and optional source inventory comparison. Verified by push/PR CI, synthetic suite and clean wheel CLI smoke test.

**Gate:** no image is decoded for academic/model processing without the validated rights gate.

## E2 — AIME / DICOM
- [ ] E2.1 Complete malformed Part 10, SOP identity and transfer syntax tests.
- [ ] E2.2 Expand codec tests only for codecs required by chosen data sources.
- [ ] E2.3 Test BitsStored/HighBit/signedness, dimensions, padding and NumberOfFrames.
- [ ] E2.4 Test For Processing/For Presentation support and representation semantics.
- [ ] E2.5 Verify modality and VOI derivative provenance and source immutability.
- [ ] E2.6 Produce a support matrix with tested, unsupported and unverified entries.

**Gate:** supported FFDM pixels decode to reference; unsupported input fails explicitly.

## E3 — Physics / Scanner / Equipment QA
- [ ] E3.1 Integrate scanner-class signature and per-image acquisition facts into the case report.
- [ ] E3.2 Audit equipment QA records, explicit criteria scopes, evidence hashes and physicist sign-off.
- [ ] E3.3 Review uniformity, response/noise, temporal precision and MTF assumptions against the cited IAEA procedure.
- [ ] E3.4 Review NPS/NNPS and seven-level NPS series acquisition invariants.
- [ ] E3.5 Preserve NNPS-based research DQE and IEC W_in/W_out as distinct formulations.
- [ ] E3.6 Integrate IEC DQE pilot kit, repeat-study planner, Type B inventory, empirical Type A and GUM/JCGM 101 results.
- [ ] E3.7 Run an authorized physical pilot and independent physicist calculation review.
- [ ] E3.8 Keep physical/engineering evidence distinct; no equipment acceptance without criteria and sign-off.

**Gate:** all claimed quantitative outputs have traceable physical evidence; unvalidated metrics remain calculated/review-required.

## E4 — Per-image QC
- [ ] E4.1 Consolidate pixel integrity, dimensions, photometric, spacing and clipping.
- [ ] E4.2 Add documented artifact/truncation and image-domain checks.
- [ ] E4.3 Add view/laterality/metadata consistency and representation checks.
- [ ] E4.4 Add versioned per-task rules with evidence source.
- [ ] E4.5 Add regression fixtures and stage-event integration.
- [x] E4.6 Version the technical-QC ruleset and serialize stable rule IDs plus informational/warning/hard-failure severity; cover dimensions, encoding, frame/grayscale integrity, finite values, spacing, intensity summaries and code-value boundary flags.

**Gate:** every supported image gets a task-specific technical QC report. The 1.1.0 ruleset is a technical baseline only; adjudicated artifact/positioning/coverage/noise QC and independent fault benchmarks remain open.

## E5 — ROI / Anatomy
- [ ] E5.1 Define whole-breast and MLO pectoral annotation protocol.
- [ ] E5.2 Establish expert annotation/adjudication and versioned mask format.
- [ ] E5.3 Freeze patient-level annotation partitions.
- [ ] E5.4 Benchmark Otsu/largest-component baseline.
- [ ] E5.5 Train one U-Net baseline with original-resolution or coordinate-safe tiling.
- [ ] E5.6 Evaluate Dice/IoU/HD95 plus posterior/peripheral coverage.
- [ ] E5.7 Measure lesion-exclusion rate by ROI.
- [ ] E5.8 Prove out-of-ROI candidates still reach full-field detection.

**Gate:** reference-based ROI evaluation and lesion-preservation test pass.

## E6 — BCQE
- [ ] E6.1 Benchmark intensity-only FCM.
- [ ] E6.2 Add normalized multi-feature FCM.
- [ ] E6.3 Evaluate spatial FCM if justified.
- [ ] E6.4 Define cluster-to-tissue mapping only with valid references.
- [ ] E6.5 Report FCM ambiguity and uncertain fraction.
- [ ] E6.6 Evaluate cross-domain stability/repeatability.

**Gate:** composition claims match the available reference standard; otherwise remain exploratory.

## E7 — NVCE
- [ ] E7.1 Add feature registry and typed schema.
- [ ] E7.2 Implement prespecified first-order, texture, morphology and acquisition feature families.
- [ ] E7.3 Fit transforms/feature selection within training folds only.
- [ ] E7.4 Evaluate feature stability and domain effects.
- [ ] E7.5 Add classifier probability calibration on validation data.

**Gate:** versioned feature panel with no selection leakage.

## E8 — MLLE
- [ ] E8.1 Implement pixel-space geometric measures.
- [ ] E8.2 Add correct PixelSpacing/ImagerPixelSpacing semantics and unit guards.
- [ ] E8.3 Defer object-plane lesion dimensions until magnification/geometry is validated.
- [ ] E8.4 Add repeatability/agreement report.

**Gate:** measurements are reproducible and do not invent physical units.

## E9 — Detection
- [ ] E9.1 Build canonical finding annotation adapter.
- [ ] E9.2 Freeze primary finding class after class-count/annotation audit.
- [ ] E9.3 Implement one full-field/tiled detector baseline.
- [ ] E9.4 Add tile-coordinate round-trip and merge/NMS tests.
- [ ] E9.5 Enforce patient grouping before tile/patch generation.
- [ ] E9.6 Train on train, select on validation and freeze model before test.
- [ ] E9.7 Evaluate lesion-level FROC, FP/image, patient sensitivity and confidence intervals.
- [ ] E9.8 Add false-negative/false-positive reader review and ROI-discordance report.

**Gate:** reproducible detector result on a locked patient-level test set.

## E10 — Malignancy
- [ ] E10.1 Verify histopathology-linked cohort permissions and lesion correspondence.
- [ ] E10.2 Define pathology label mapping with qualified review.
- [ ] E10.3 Build lesion crop/context transform with coordinate provenance.
- [ ] E10.4 Train a simple baseline only on eligible cases.
- [ ] E10.5 Evaluate discrimination/calibration and domain limits.

**Gate:** if pathology linkage fails, module remains BLOCKED; BI-RADS is never substituted.

## E11 — Uncertainty and QC Orchestrator
- [ ] E11.1 Standardize stage-event contract.
- [ ] E11.2 Add versioned QC policy registry.
- [ ] E11.3 Integrate FCM entropy, ROI uncertainty and candidate/ROI discordance.
- [ ] E11.4 Add detector calibration and ensemble disagreement if compute permits.
- [ ] E11.5 Add OOD/domain-shift rules with validation-set thresholds.
- [ ] E11.6 Add risk-coverage/abstention evaluation.
- [ ] E11.7 Test bounded/idempotent recovery and historical policy immutability.

**Gate:** every implemented stage emits a traceable decision without silent negative outputs.

## E12 — Evaluation and reporting
- [ ] E12.1 Add manifest-driven experiment runner.
- [ ] E12.2 Add patient-clustered confidence intervals.
- [ ] E12.3 Add vendor/view/class/representation subgroup reports.
- [ ] E12.4 Generate task-specific ROI, BCQE, NVCE, MLLE, detection, malignancy, phantom and QC reports.
- [ ] E12.5 Regenerate the same report from the same frozen manifests/commit.

**Gate:** reproducible evidence dossier.

## E13 — Research interface and local deployment
- [ ] E13.1 Local image/derived-representation viewer.
- [ ] E13.2 ROI/composition/lesion overlays.
- [ ] E13.3 QC/uncertainty/provenance panels.
- [ ] E13.4 JSON + HTML/PDF research dossier.
- [ ] E13.5 Local runtime/package and release manifest.
- [ ] E13.6 Verify no outbound image/PHI network traffic.
- [ ] E13.7 Document local access, secrets, backup and rollback.

**Gate:** a reviewer can inspect one complete research case locally and reproduce its report.

## PR/merge rule
A phase is not complete because documentation or a class exists. Each PR must update code, tests, \`docs/STATE.md\`, the master pipeline phase status and the machine-readable validation matrix. Synthetic tests demonstrate software correctness only; physical QA, research efficacy and clinical validation require their own evidence.



## Cross-cutting delivery control — GitHub solutions ledger (does not add or reduce MVP scope)

- [ ] D.1 Maintain solutions/ as the discoverable index of every completed MVP phase, integration slice, experiment, benchmark, validation run and hospital-demo release.
- [ ] D.2 For each deliverable, publish source commit/PR, exact commands/configuration, environment, dataset/version/license, protocol/split, test and exact-head CI evidence, output inventory, hashes, denominators, deviations, limitations and next acceptance gate.
- [ ] D.3 Upload generated public/redistributable code and result artifacts to GitHub within applicable license, attribution and storage constraints; large artifacts use an appropriate Release/LFS or a reproducible retrieval record with checksums.
- [ ] D.4 Require every local execution to finish with a solution record and remote-SHA verification; never print a success banner when validation, commit, push or remote verification failed.
- [ ] D.5 Prepare the hospital technical/research evaluation package from the complete MVP 0.1 scope: runnable local/API-first deployment, research viewer/dossier, reproducible workflows, available model/physics outputs, validation evidence, limitations and security/runbook.
- [ ] D.6 Preserve secrets (tokens, passwords, private signing keys and HMAC/identity keys) outside Git; resolve redistribution rights before re-hosting any public-source artifact whose license/attribution is not explicit.

**Delivery gate:** these controls govern evidence publication and do not constitute a new product phase. Product acceptance remains defined by MVP-0A–MVP-0E, P0–P15, the master validation matrix and the integration roadmap.


### E0.20.16 — Sequential dataset-specific training campaign
- [ ] Add a campaign manifest and planner that enumerate every registered dataset/task pair from the canonical Data Catalog, compatibility registry and training-adapter registry.
- [ ] Gate each pair independently on source adapter readiness, rights/access, local authorization, privacy, DatasetRecord/AIME admission, reference semantics, patient linkage and task-specific evidence.
- [ ] Dispatch only existing compatible trainers, one task at a time in dataset order; preserve task-specific splits, frozen protocols, source domains, outputs and metrics.
- [ ] Add explicit opt-in for exploratory FCM, fail-closed unknown-label handling, continue-on-failure policy and a sanitized per-campaign report.
- [ ] Add Windows facade actions for campaign planning and execution; keep paths, credentials and evidence outside Git.
- [ ] Validate campaign plan/run behavior with synthetic tests covering every registered dataset/task pair and positive/negative dispatch decisions.

### E0.20.17 — Complete per-task Experiment Registry result binding
- [ ] Extend the existing Experiment Registry result adapter to density CNN, detector and each U-Net task, binding exact dataset/split/protocol/config/model/code/environment hashes and task-specific results.
- [ ] Verify every successful run's artifact manifest and result receipt before a campaign marks it REGISTERED/COMPLETED.
- [ ] Keep failed, incomplete, blocked and unregistered task outputs distinguishable; do not treat subprocess exit 0 as a verified scientific result.

### E0.20.18 — Mammo-MX Zenodo member streaming for cohort training
- [ ] Implement a version-pinned Zenodo provider for selective HTTP range reads of exact ZIP members from record 17740027; never download or retain the complete 74.6 GB compressed archive or a complete extracted DICOM tree.
- [ ] Build a privacy-safe persistent asset locator catalog from the checksum-verified Metadata.csv and ZIP central-directory metadata. Persist dataset/release IDs, member locator digests, compressed byte ranges, CRC/size/compression metadata, D1-D4 label provenance and HMAC patient grouping; do not persist raw patient tokens in normal logs or telemetry.
- [ ] Retrieve only the requested member into a temporary staging file, verify archive/version identity, member CRC/size and source SHA-256, admit it to the existing bounded content-addressed cache under a lease, and remove staging bytes after cache admission.
- [ ] Reuse the existing BoundedAssetCache, disk budget, artifact store and Experiment Registry; do not introduce another cache, registry or permanent image store. Re-fetch an evicted asset from the same stable locator and verify the same hash.
- [ ] Replace D1-D4 full-tree image resolution with a patient-grouped streaming DataLoader: fetch one image under lease, decode/normalize/resize, batch tensors, release/evict temporary raw bytes, and preserve patient balancing. Keep raw cache use below its configured hard ceiling.
- [ ] Keep test members unopened during source audit, training, validation and checkpoint selection. Resolve the sealed test split only after the model/configuration freeze and consume it once under a separate receipt.
- [ ] Integrate the density trainer's run manifest, checkpoint, training history, evaluation metrics and exact artifact hashes with the existing Training Result Adapter/Experiment Registry before a campaign can call it REGISTERED.
- [ ] Add synthetic tests for range boundaries, ZIP64/central-directory parsing, truncated/invalid ranges, CRC/hash mismatch, malicious member paths, cache churn/refetch, active leases, interruption/retry, sealed-test late resolution and durable-artifact-before-eviction. Then run an authorized minimal source pilot whose measured disk footprint exceeds cache capacity without retaining a full source mirror.

**Source readiness gate:** keep Mammo-MX IMPLEMENTED_AUDIT_ONLY and its D1-D4/FCM campaign pairs blocked until the provider, loader, sealed-test policy and artifact/Registry handoff pass. A metadata-only receipt, source license, accepted DatasetRecord or existing local-cache unit test does not satisfy this gate.

**Campaign integration gate:** a complete campaign is not the same as every task being trainable. The campaign must process all registered dataset/task pairs, run only those whose full gates and local bindings pass, continue past blocked datasets, and retain explicit reasons for all non-dispatched tasks. E0.20.5 remains open until task-specific run/result receipts bind the full experiment contract to the existing Registry.
