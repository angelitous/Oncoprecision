# Research Operating System (P0) — current implementation slice

## Purpose

P0 governs how research questions become evidence-linked pathways, protocols and reproducible experiments. It is the first control plane for the MVP, not a replacement for the existing domain engines.

## Implemented vertical slice

The first machine-validated pathway is dataset-intake-governance. It binds the typed governance admission contract, controlled-folder intake and AIME pre-decode gate, regression tests for synthetic rights/linkage/file-level failures, and the corresponding master validation matrix row.

The seed evidence registry contains only repository-internal evidence. Its VERIFIED level means the source/provenance was inspected in the repository at the recorded commit; it does not mean external legal documents are authentic or scientific claims have clinical validity.

## Contracts

- Evidence registry: stable evidence IDs, source type, source reference/version, claim, scope, evidence level, review date/role and limitations.
- Pathway: research question, problem, population/image domain, intended use, mechanism, observables, method, outputs, consumers, dependencies, failure modes, acceptance criteria, evidence IDs, source/test paths and validation-matrix module.
- Protocol: hypothesis, population, eligibility, dataset/reference standard, endpoints, split/grouping policy, analysis plan, stop conditions, sealed-test policy, status and optional immutable content hash.
- Cross-document checks: evidence references resolve; repository paths are safe and present; source/test paths are declared in the matrix; pathway module ID exists; protocol belongs to pathway.
- Scope controls: research-cohort protocols must group by patient and keep test access sealed. Synthetic software fixtures and phantom repeat blocks use their own grouping policies.

## CLI

Run from the repository root:

    oncoprecision research validate-workspace --evidence-registry docs/research/registry/evidence_registry.json --pathway docs/research/pathways/dataset-intake-governance/PATHWAY.json --protocol docs/research/pathways/dataset-intake-governance/PROTOCOL.json --matrix docs/validation/master_validation_matrix.json --repo-root . --output-json validation-output/research-os-p0.json

Exit code 0 means contracts and repository traceability checks pass. Exit code 2 means the workspace is not valid. A passing result is not a scientific benchmark or external validation.

## Deliberately not implemented yet

At the initial P0 cut, external source retrieval/audit and end-to-end experiment registration were future work. The current P0 includes strict source/evidence registries, bounded metadata retrieval, protocol freeze snapshots, an immutable ExperimentManifest contract, a local SQLite event ledger and the MVP-0B.1 evidence-bound bundle gate. Remaining work includes signed preregistration/freeze evidence, WORM/trusted timestamps, report regeneration/statistical runners, and independent source/reference validation for the scientific pathways. ROI, BCQE, Detection, pathology-linked Malignancy and Physics/QA remain subject to their separate reference-data and external validation gaps.


## Expanded P0 implementation scope — 2026-12-12

The catalog now contains five scientific pathways beyond the existing dataset-intake/governance pair. ROI separates whole-breast and MLO pectoral masks; BCQE separates BI-RADS reader agreement, 2D tissue masks and VBD; Detection uses reader localization and patient-level splits; Malignancy remains BLOCKED pending lesion/specimen pathology; Physics/QA separates physical measurands, calibration, uncertainty and physicist sign-off.

The source-audit registry records primary URLs/DOIs, version/date, review depth, rights/DUA and limitations. Seed entries are browser-reviewed with null raw-byte hashes. The retriever accepts only allowlisted HTTPS metadata pages up to 2 MiB and never downloads PDFs or clinical dataset payloads.

The Experiment Registry binds frozen protocol, dataset/split, preprocessing/config, commit/tree, environment, seeds, endpoints, reference standard and statistical plan. SQLite events are append-only/hash-chained; primary-endpoint changes require a new protocol/experiment.

P0 remains PARTIAL. No real ROI masks, BCQE pixel-reference cohort, detection model, pathology-linked cohort or physical phantom measurements are claimed. Freeze receipts are unsigned and SQLite is not WORM.


## MVP-0B.2 — execution and result evidence

The local registry now completes the execution lifecycle only after it has validated a strict result report against the immutable experiment manifest, verified bundle and execution-context receipt. A successful result must contain the exact preregistered endpoint inventory and reference-standard ID; the primary endpoint must be evaluable. Every result artifact is constrained to a safe run-root-relative path and re-hashed for exact byte size and SHA-256.

The verified run API independently revalidates the original bundle before RUN_STARTED. The result-registration API atomically writes artifact events, RESULTS_RECORDED and RUN_COMPLETED. The generic event API cannot forge verified run starts, result receipts or successful completion. A separate verify-results command reopens the report and files to detect post-registration file drift.

This increment does not supply model training/inference, reader, physical acquisition or endpoint-specific scientific analysis runners. A pathway-specific runner must generate the report and artifacts. Existing automated evidence is synthetic software-contract evidence only; real research cohorts, expert reference standards and physical reference measurements remain separate gates. See the execution contract and ADR-0026.


## MVP-0B.3 — first executable pathway adapter

The initial deterministic adapter is limited to the synthetic dataset-intake/governance pathway. Its runner ID, version and assertion inventory are declared in the hash-bound experiment configuration. It rechecks bundle/manifest linkage, config/seed binding, split-audit reconciliation, endpoint/reference-standard binding and intake/source verification.

The integrated experiment run-pathway command starts the verified run, executes the allowlisted adapter, writes a deterministic runner summary and the strict result-report 1.0, records the results through the registry and reopens the files for post-registration byte verification. A completed run with failed assertions remains auditable and returns a non-zero CLI exit code. This adapter does not load arbitrary Python modules or execute configured commands.

The endpoint fractions are software-contract measures only. There is no model, patient cohort, expert annotation, pathology reference, physical scanner or phantom acquisition in this runner. ROI, BCQE, Detection, Malignancy and Physics/QA require separate pathway-specific adapters and admissible references. Source inputs are revalidated before output generation but are not frozen into an immutable snapshot for the full process. See docs/research/PATHWAY_EXECUTION_ADAPTER_CONTRACT.md and ADR-0027.
