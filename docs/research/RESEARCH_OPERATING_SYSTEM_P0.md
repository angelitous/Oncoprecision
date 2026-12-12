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

External literature/standards/dataset source retrieval and independent source audit; ROI, BCQE, detection, pathology-linked malignancy and physics/QA pathway dossiers; signed preregistration/freeze evidence; immutable experiment manifests/run registry/report regeneration; and statistical analysis runners remain future P0 work.
