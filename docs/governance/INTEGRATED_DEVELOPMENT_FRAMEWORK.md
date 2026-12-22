# Integrated Scientific Research & Engineering Framework

**Status:** Active operating framework  
**Version:** 1.0  
**Date:** 2026-12-11  
**Applies to:** the clean reconstruction and all subsequent research/feature branches  
**Current implementation line:** `rebuild/research-platform-20261211` (open PR #4 to `main`)

## 1. Purpose and authority

This document integrates the research, engineering, infrastructure, testing, collaboration and economic decisions made for OncoPrecision into the existing reconstruction line. It is not a second roadmap or a parallel architecture.

The repository is the durable source of truth for active code, tests, protocols, architecture decisions, dataset manifests that contain no protected data, experiment records and project state. A decision made in chat, a Claude conversation, a notebook or a local scratch file is not considered integrated until its durable result is recorded in the repository.

This framework governs how work is selected and accepted. It does not silently change the scientific scope or gate status already recorded in `docs/STATE.md`, `docs/research/RESEARCH_PROTOCOL.md` or accepted ADRs. Where a new technical decision changes those documents, update them in the same implementation change.

## 2. Research and product frame

OncoPrecision is a research-first computational mammography platform with two connected but distinct engines:

1. **Detection Intelligence:** candidate finding detection and localization. This task requires spatial reference annotations and patient-level evaluation.
2. **Validation & Assurance Intelligence:** DICOM/pixel integrity, acquisition/domain characterization, anatomical ROI integrity, QC, uncertainty, abstention, domain-shift monitoring, reproducibility and traceability.

Malignancy classification is a separate research task. It may be evaluated only in a cohort with verified lesion- and patient-linked histopathology. BI-RADS is a radiological assessment and must not be substituted for pathology. Missing annotations are unknown, not negative. An ROI candidate must not be used as an absolute exclusion boundary for full-field lesion analysis.

The academic objective is a defensible thesis with explicit questions, reference standards, protocols, statistical analysis, limitations and reproducible evidence. The technology objective is a maintainable research platform. Commercial exploration is a separate objective: it must not cause clinical claims or weaken scientific acceptance criteria.

**Product boundary:** RESEARCH PROTOTYPE — NOT A MEDICAL DEVICE — NOT FOR CLINICAL USE. No trained detector/classifier or clinical performance is claimed by the current foundation.

## 3. Decision standard

Material decisions must be made on technical and scientific criteria, not familiarity, popularity or model-generated preference. Each material decision must identify:

- the problem and the requirement it serves;
- the evidence and source version/date;
- alternatives considered, including the option to defer;
- the chosen option and why it is fit for this stage;
- expected compute, storage, operational and monetary cost;
- privacy, safety, licensing, scientific and maintenance risks;
- measurable acceptance criteria and how they will be verified;
- consequences, limitations and a revisit trigger.

Use these evidence labels for claims supporting decisions:

- **VERIFIED:** confirmed directly by an authoritative specification, source inspection or reproducible test in the relevant environment.
- **SUPPORTED:** supported by peer-reviewed literature, a recognized standard or a proven implementation, but not yet verified in this project context.
- **HYPOTHESIS:** plausible proposal requiring an experiment or implementation before it can be treated as evidence.

Do not turn a hypothesis into a capability claim. Record material architectural choices as ADRs under `docs/decisions/`. Record experimental claims in the research protocol/results, not only in an ADR. Record current implementation and gate status in `docs/STATE.md`.

## 4. Architecture and infrastructure boundaries

Start with the existing modular Python package and explicit stage contracts. Do not introduce microservices, a database, a cloud vendor, a GPU dependency or a distributed orchestration layer until an actual requirement justifies it.

| Layer | Approved role | Boundary / current decision |
|---|---|---|
| GitHub repository | Source control for code, tests, documentation, workflows, ADRs and non-identifying manifests | Not a repository for DICOM, PHI, patient tables, private model weights or research datasets |
| GitHub Actions | Continuous integration, lint, unit/regression tests, packaging, synthetic-data checks and orchestration | Standard runners are not treated as persistent servers or assumed GPU training machines |
| Relational database (PostgreSQL preferred candidate) | Persistent structured metadata, annotation references, cohorts, experiment tracking or model registry when those needs are specified | A temporary PostgreSQL service may run in CI if selected for integration tests. Engine and persistent provider remain unapproved until the data model, security/residency, operations and cost are evaluated |
| Object storage | Controlled storage for DICOM, derived images, datasets, masks, checkpoints and other large artifacts | Must be external to Git; select provider only after access, residency, encryption, cost, backup, licensing and institutional requirements are known |
| Compute | CPU for ingestion, deterministic QC and small experiments; GPU for workloads whose measured requirements justify it | Use local/institutional hardware or an external GPU runner/service. GitHub Actions may trigger and collect results, but standard CI is not the default long-running training host |
| Experiment tracking | Versioned manifests linking code, dataset, patient split, configuration, seed, environment, metrics and artifacts | Store non-identifying metadata in Git/registry; store large or restricted artifacts in controlled storage |
| Application/deployment | Hybrid target: local/institutional inference with optional central management | No PHI/image export by default; deployment design does not imply clinical readiness |

**Database decision:** PostgreSQL is the preferred relational candidate to evaluate when persistent relational data are needed; it is not yet an approved deployment choice. GitHub Actions can start an ephemeral PostgreSQL service for tests if the project adopts PostgreSQL. GitHub itself does not provide a permanent production database. Select the engine and managed or self-hosted provider only after a data model, security requirements, residency constraints, backup plan, operational burden and cost comparison exist.

**Storage decision:** Git stores software and non-identifying metadata only. Actual images and protected data remain in institutionally approved or otherwise controlled storage. A dataset's license must be checked separately for access, redistribution, commercial use and derived model weights.

**Compute decision:** use the least expensive environment that can run the required experiment reproducibly. Do not buy or rent GPU capacity until profiling establishes the memory, throughput and runtime requirement. Standard GitHub runners may run data-free checks and small CPU tasks; large image-model training belongs on appropriate local, institutional or external GPU compute.

## 5. Data lifecycle and model-training gates

The intended research flow is:

1. controlled dataset intake and provenance/license verification;
2. patient/examination/image linkage and annotation-semantic verification;
3. DICOM decoding and integrity checks;
4. image/acquisition characterization without destructive modification of source pixels;
5. derived representations, ROI candidates and QC with provenance;
6. expert annotation/reference adjudication where required;
7. versioned dataset manifest and patient-grouped partitioning;
8. frozen research protocol, endpoints, exclusions and statistical plan;
9. training and model selection on training/validation partitions only;
10. sealed test evaluation and, where possible, independent-center evaluation;
11. model/artifact registration with code, data, split and environment lineage.

Training on clinical cohorts remains blocked until all relevant data gates are satisfied: source and license are verified; patient grouping and linkage are reliable; annotation semantics and reference standards are documented; duplicates and leakage are addressed; split manifests are frozen and hashed; endpoints and analysis are prespecified; test data remain sealed; and required research approvals/access controls exist.

Synthetic fixtures validate software behavior. They do not establish clinical efficacy, representativeness or diagnostic performance. Never create synthetic labels and present them as clinical ground truth. Do not train, tune thresholds or select models on the held-out test set.

## 6. Verification and evidence model

Testing must enable implementation progress, not become a repetitive audit loop. Each cycle should deliver a functional vertical slice or a concrete, named blocker with an alternative workstream.

| Level | What it demonstrates | Typical mechanism |
|---|---|---|
| Unit | A function or contract behaves as specified | pytest with deterministic synthetic fixtures |
| Integration | Components and external interfaces work together | pytest plus ephemeral PostgreSQL/service containers when the corresponding integration exists |
| DICOM/data integrity | Pixel decoding, transfer syntax, dimensions, photometric interpretation, metadata and provenance behave correctly | Synthetic fixtures plus controlled, approved sample data outside public CI |
| Pipeline/regression | A supported end-to-end research path preserves prior behavior and emits traceable outputs | GitHub Actions and reproducible local/institutional runs |
| Research evaluation | A defined model or method achieves measured performance against a valid reference on a specified cohort | Frozen protocol, patient-level splits, denominators, confidence intervals and documented limitations |
| External evaluation | Findings generalize to independent patients/sites/devices under prespecified analysis | Separate external cohort and locked analysis |
| Clinical/regulatory evidence | A system meets its intended clinical and applicable regulatory requirements | Separate quality, risk, prospective evidence and authorization pathway |

Engineering tests passing means only that the tested software contracts passed. They do not mean a model is scientifically useful or clinically validated. Reports must state dataset, partition, patient/image/lesion denominators, missingness, metrics, uncertainty intervals, exclusions and deviations as applicable.

A failed test must result in one of: a corrective code change, a new regression test, an evidence-backed design change, or a documented blocker. Do not repeat the same audit without changing code, data, protocol or the question being tested.

## 7. AI-assisted collaboration and execution

The available tools have different permissions and must not be conflated:

- **Claude.ai connected to GitHub (without Claude Code):** use it to read the repository content made available by its GitHub connection, reason about architecture, research implementation options, draft code and propose file changes or reviews. This connection alone must not be assumed to execute repository commands, run CI, train a model, commit or push.
- **GitHub Actions:** executes the automated workflows defined in the repository. Its results, logs and artifacts are the evidence of workflow execution; a model's assertion that a test passed is not evidence.
- **ChatGPT with the authorized GitHub integration:** may inspect and make supported repository changes through the connected GitHub actions. Every write must target the intended branch, be recorded as a commit and be followed by the relevant CI or execution evidence. Tool access does not provide GPU or persistent database capacity.
- **Human project owner/researcher:** approves scientific scope, data access, intended use, protocol changes, acceptance of evidence and high-impact merges. AI-generated code or literature summaries are proposals until checked against source material and project tests.

For Claude-generated changes, use a patch/file proposal or a clearly identified set of edits; integrate them into a named branch; inspect the diff; run CI; and record the outcome. Do not attribute execution to Claude unless Claude actually ran the command in an execution-capable environment and produced inspectable output.

AI systems may assist with literature discovery and implementation, but primary papers, standards, dataset licenses and official technical documentation must be checked directly. Never fabricate citations, benchmark results, patient counts or test outcomes.

## 8. Cost, thesis and product discipline

Keep the first implementation economically lean. Prefer mature, maintained libraries and free/low-cost infrastructure when they satisfy requirements. Before introducing a paid service or dependency, document the requirement, alternatives, estimated recurring and variable cost, data location, security controls, exit strategy and operational burden.

Prioritize work that can serve both the thesis and the platform, but keep their evidence standards distinct. A thesis result is not automatically a commercial claim; a usable research component is not automatically a medical device; and a commercial opportunity does not justify bypassing dataset rights, ethics, validation or applicable regulation.

## 9. Current integration into the active development line

This framework is integrated into the existing clean reconstruction branch, not a new parallel project.

- **R0 — clean foundation:** PASS as recorded in project state.
- **R1 — DICOM/data integrity:** IN PROGRESS; expand malformed-input, transfer-syntax, photometric interpretation, dimensions and provenance coverage.
- **R2 — anatomical baseline:** NOT STARTED; requires verified annotations and an explicit benchmark.
- **R3 — detection baseline:** NOT STARTED; requires patient-grouped cohort and spatial reference annotations.
- **R4 — malignancy cohort:** BLOCKED until lesion/patient-linked histopathology is verified.
- **R5 — assurance engine:** IN PROGRESS; existing QC/ROI/uncertainty primitives need reference-based evaluation.
- **R6 — generalization:** NOT STARTED; requires independent-domain data and a prespecified analysis.
- **R7 — research demo:** IN PROGRESS; current DICOM-to-profile-to-ROI-candidate path is descriptive and review-required.
- **R8 — clinical/regulatory pathway:** NOT STARTED and outside the current research-prototype claim.

The next implementation sequence remains: strengthen DICOM/data-integrity fixtures; verify candidate dataset provenance, license, patient linkage and annotation definitions; define expert annotation/adjudication; freeze cohorts, patient-level splits and endpoints; then implement and evaluate a narrowly scoped baseline. Do not begin model training merely because the training infrastructure can be prepared.

## 10. Definition of done

A substantive work item is complete only when it has:

1. a stated problem, intended behavior and acceptance criteria;
2. an evidence-backed technical/scientific rationale;
3. an implementation in the correct repository branch;
4. relevant tests and recorded CI/execution results, or an explicit blocker;
5. data, privacy, license and safety handling consistent with governance;
6. documentation of limitations and reproducibility information;
7. an updated project state and a clear next action.

The target is rigorous forward progress: working components, reproducible experiments and defensible claims—not documentation volume, unbounded audits or unverified model sophistication.


## 11. MVP release tiers and continuous code assurance

The executable MVP release tiers are defined in docs/validation/master_validation_matrix.json and explained in docs/product/MVP_0_1_INTEGRATION_ASSESSMENT.md. They supersede the use of a single 25-module gate when assessing staged MVP 0.1 progress. The broader FULL_PLATFORM gate remains a distinct future target.

The mandatory code-review, static-analysis, regression, security and PR traceability rules are defined in docs/development/MVP_INTEGRATED_DEVELOPMENT_SYSTEM.md and docs/development/CONTINUOUS_CODE_ASSURANCE.md. Every source change requires relevant tests plus same-PR updates to docs/STATE.md, the master pipeline and machine-readable validation matrix. A green CI is not scientific, physical or clinical validation.

The automated checks execute on repository events. AI-assisted code review is performed when invoked during the development/review interaction; no unattended background ChatGPT monitoring is claimed.
