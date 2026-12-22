# MVP 0.1 — Phase instructions P11–P15

This guide covers uncertainty, QC orchestration, evaluation, local research interface and hybrid deployment. These phases are cross-cutting; their contracts must be introduced early and completed as upstream modules become available.

---

## P11 — Uncertainty & Integrity Engine

### Objective
Represent different sources of uncertainty separately and make the system aware of when it is operating outside its validated domain.

### Current state
Normalized FCM membership entropy exists. Physics/DQE modules contain metrological uncertainty tools, empirical Type A covariance, Type B inventory and GUM/JCGM 101 work. Image/model uncertainty, OOD and risk/coverage integration remain incomplete.

### Build instructions
1. Create typed uncertainty records with explicit \`uncertainty_kind\`:
   - acquisition/data quality;
   - FCM membership ambiguity;
   - segmentation boundary/softmax uncertainty;
   - detector/model epistemic uncertainty;
   - probability calibration uncertainty;
   - reference/reader ambiguity;
   - out-of-distribution/domain shift;
   - metrological uncertainty for MTF/NPS/DQE.
2. Keep uncertainty units and interpretations explicit. Do not combine them into one universal confidence score.
3. Preserve normalized FCM entropy as cluster ambiguity only.
4. For segmentation, retain pixel-level probability/ensemble disagreement maps and derive boundary-focused summaries. A single scalar is insufficient to describe which anatomical border is uncertain.
5. For detection:
   - first calibrate candidate scores on validation data;
   - then evaluate a small ensemble (for example, independently seeded models) if GPU cost permits;
   - report between-model localization/score disagreement;
   - otherwise mark epistemic uncertainty NOT_AVAILABLE rather than mislabel test-time augmentation variation as epistemic uncertainty.
6. Add domain/OOD checks using scanner profile and validated image/feature distributions. Thresholds are learned/selected on development/validation cohorts and frozen before test.
7. Add controlled stability tests under technically plausible transforms. Preserve source representation and document each perturbation.
8. For metrology, connect the existing Type A/Type B/GUM and empirical Monte Carlo outputs only to the exact DQE/MTF/NPS result and measurement scope.
9. Implement selective prediction and risk-coverage curves. Report both accepted-case error and coverage/review rate.
10. Define uncertainty consumers: ROI may request review, detector may abstain, QC may flag domain shift. No uncertainty metric proves absence of malignancy.

### Tests and acceptance
- Missing uncertainty is NOT_AVAILABLE/null, not zero.
- FCM entropy distinguishes certain and ambiguous memberships.
- Model calibration is fit on validation only.
- OOD thresholds are versioned and evaluated on held-out domains.
- Risk-coverage report includes coverage, accepted-case performance and abstention/review fraction.
- Physical uncertainty is tied to exact measurement inputs, hashes and scope.

### Output
\`UncertaintyProfile\` with separate component fields, method/version, calibration/domain references and status.

---

## P12 — QC Orchestrator (cross-cutting)

### Objective
Supervise every stage from data intake through deployment, with deterministic, versioned and auditable rules.

### Current state
Typed QC states/checks and event-style aggregation exist. Full rule registry, policy versioning and reference-based validation remain incomplete.

### Build instructions
1. Standardize \`StageEvent\`:
   - case/run/stage IDs;
   - input/output artifact refs and hashes;
   - stage/model/config version;
   - source representation and scanner profile;
   - metrics/uncertainty refs;
   - rule IDs and versions;
   - status, reason, warnings and UTC time.
2. Keep the state enum:
   - PASS — technical checks for this stage passed; not proof of clinical correctness;
   - WARNING — known limitation or non-critical issue;
   - REVIEW_REQUIRED — expert/reference review required;
   - ABSTAIN — no conclusive downstream result;
   - BLOCKED/NOT_AVAILABLE — prerequisites or required module/cohort absent (use an explicit typed result if the current contract requires extension).
3. Define policy files in \`configs/qc/\`, schema-validated and versioned. Each rule specifies stage, image representation, modality/domain, metric, operator, threshold, threshold source/evidence, severity, action and expiry/review date.
4. Split policies into:
   - technical hard stops;
   - data/governance gates;
   - image technical warnings;
   - equipment/phantom review;
   - anatomical reference review;
   - model/domain uncertainty;
   - task-specific result eligibility.
5. Dynamic behavior may select an already validated policy by scanner/domain profile. It must not autonomously learn new clinical limits or silently change thresholds from incoming cases.
6. Any threshold change requires an ADR or protocol update, retrospective replay on a fixed regression cohort, reviewer approval and a new policy version.
7. Recovery actions are bounded and idempotent. Retry only a named transient error; do not automatically re-run all models until a green result is produced.
8. Implement a pipeline reducer that aggregates stage events but preserves individual status. One downstream task can abstain while another remains available.
9. Add critical invariant: a candidate lesion outside ROI is retained and creates a discordance event.
10. Add a full audit trace explaining why each stage ran, was skipped, abstained or was reviewed.

### Tests and acceptance
- Same inputs/config/policy produce the same decision.
- Every rule decision has a rule ID/version and evidence source.
- Missing dataset right, invalid DICOM or unsupported image stops before model processing.
- ROI error never converts a detector candidate into a negative.
- A stage can be REVIEW_REQUIRED while another independent stage continues.
- Historical reports remain interpretable under their original policy version.

### Output
A per-case QC trace, pipeline summary and machine-readable stage events.

---

## P13 — Evaluation, Benchmark & Evidence Engine

### Objective
Produce reproducible, statistically interpretable results across segmentation, composition, detection, malignancy, physical QA and QC.

### Current state
Metric primitives, patient split checking, experiment manifest and extensive DQE/metrology reports exist. Unified cohort runners, statistical uncertainty and subgroup reports remain to be completed.

### Build instructions
1. Define one immutable experiment manifest containing:
   - research question and protocol version;
   - dataset manifest hash;
   - split manifest hash;
   - code commit;
   - model/algorithm/config hash;
   - random seed/environment;
   - primary endpoint and operating point;
   - start/end time and output artifact hashes.
2. Build a runner under \`src/oncoprecision/evaluation/\` that reads these manifests, not hard-coded paths or notebook variables.
3. Report metrics by task:
   - ROI: Dice, IoU, HD95/boundary distance, pixel sensitivity/precision, lesion coverage and posterior/peripheral coverage.
   - BCQE: agreement with pixel references if available; otherwise explicitly exploratory cluster/composition summaries.
   - NVCE: feature stability/repeatability and domain shift.
   - MLLE: measurement agreement/repeatability and unit validity.
   - Detection: FROC, sensitivity per lesion/patient, FP/image, AP where suitable, class/view/vendor subgroups.
   - Malignancy: AUROC/AUPRC, sensitivity/specificity, Brier/reliability and prevalence-aware PPV/NPV.
   - Equipment QA: continuous measures, uncertainty, repeatability, evidence and sign-off state; no acceptance inference without approved criteria.
   - QC: fault-detection rate, false alerts, OOD, risk-coverage and review/abstention rates.
4. Use patient-clustered bootstrap where multiple images/views/exams per patient exist. Report 95% intervals and all denominators.
5. Compare methods on identical locked cases. Do not tune thresholds, choose models or alter preprocessing after looking at test.
6. Stratify by vendor/model/software/view/representation/density only where subgroup sizes support stable interpretation.
7. Preserve failed cases, exclusions, unknown labels and missingness in report outputs.
8. Produce machine-readable JSON/CSV and human-readable HTML/PDF summary with protocol deviations and limitations.

### Tests and acceptance
- Synthetic known-answer datasets validate metric calculations.
- Patient split checker fails on any cross-split pseudonym.
- Experiment report contains exact dataset/split/config/commit hashes.
- Every metric has denominator, unit and definition.
- Missing reference standard prevents the corresponding metric/claim.
- Report generation is deterministic from frozen inputs.

### Output
A cohort-level benchmark dossier and case-level result package reproducible from manifests.

---

## P14 — Research Interface & Reporting

### Objective
Let researchers, radiologists and medical physicists inspect what the system did at every stage.

### Build instructions
1. Use a local-only interface as the first MVP. A Streamlit research viewer is an acceptable starting point; keep the service/business logic outside the UI so another client can replace it.
2. Add case list with pseudonymous case key, dataset/source, view/laterality, scanner profile and data-rights state.
3. Add source/derived representation selector. Clearly label stored pixels, modality-transformed and VOI-transformed images.
4. Provide pan/zoom/window-level and native-resolution inspection.
5. Add overlays for:
   - valid pixel/breast/pectoral ROI;
   - BCQE component maps and uncertainty;
   - lesion candidates and reference annotations;
   - tile grid/coordinate mapping;
   - MTF/NPS/DQE curves and phantom ROI when relevant.
6. Add a QC timeline by stage. Each event expands to metric, policy, source, version, warning and action.
7. Show separate clinical-label types: BI-RADS, reader annotation and histopathology. Never merge into one class label.
8. Add provenance panel: dataset hash, source image hash, transform chain, model/config version, commit and experiment ID.
9. Export a research dossier (JSON + HTML/PDF). Every page must identify RESEARCH ONLY / NOT FOR CLINICAL USE until the regulatory intended-use pathway is completed.
10. Do not display patient identifiers or direct file paths. Require local institutional authorization if real institutional data are used.

### Tests and acceptance
- Overlays align to the source image coordinate system.
- Switching representations does not mutate source image or reuse incorrect masks.
- Every shown result links to its stage event and provenance.
- Exported reports contain no PHI, patient IDs, original DICOM UIDs or absolute paths.
- UI handles ABSTAIN/NOT_AVAILABLE without filling in a negative value.

### Output
Local research dashboard and reproducible case dossier.

---

## P15 — Hybrid Deployment & Product Infrastructure

### Objective
Run the research workflow locally in an institution-controlled environment and preserve a path to a managed product.

### Build instructions
1. Separate:
   - training/experiment code;
   - inference/runtime package;
   - data storage and manifest registry;
   - local API/viewer;
   - optional central management plane.
2. Start with local deployment: Python package + local API/service + optional Streamlit UI. Containerize only after dependency and GPU requirements are stable.
3. Keep DICOM, model weights trained on restricted data, HMAC key and patient map on a controlled local/institutional volume.
4. Use local inference for the first institutional proof. No image/PHI upload to a central cloud.
5. Central management may store signed software/model/configuration versions, non-identifying operational events and aggregate telemetry only when specifically authorized.
6. Add model/configuration signatures, checksums, rollback and release notes.
7. Use least-privilege access, encrypted volumes/transit, audit logs, retention/deletion and backup/restore test.
8. Do not add PostgreSQL, object storage provider, cloud GPU or orchestration until actual concurrency, storage, security, residency and cost requirements are measured. The existing JSON registry/artifact model is sufficient for a single-operator research MVP; evaluate persistent relational storage when a multiuser need exists.
9. PACS/DICOMweb is a later adapter requiring a partner's test environment and interface specification.
10. Profile inference latency/memory on representative non-sensitive samples before hardware selection. GitHub Actions runs CI and synthetic tests, not long training jobs.
11. Document intended use and regulatory classification before any clinical workflow or sale. Technical deployment is not authorization.

### Tests and acceptance
- Clean local install from a tagged commit.
- Start/stop/restart preserves manifests and audit events.
- Model/config rollback works and is traceable.
- Network test shows no outbound image/PHI transfer by default.
- Missing model, codec or required configuration causes an explicit failure/abstention.
- Security, retention, backup and incident procedure are documented.

### Output
Versioned local/hybrid research deployment package with release manifest and operational runbook.
