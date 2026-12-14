# Continuous Code Assurance — mandatory engineering control

**Applies to:** all source, tests, schemas, workflows, experiments and documentation changes in OncoPrecision.  
**Authority:** the MVP 0.1 Build Specification and the Integrated Development Framework.  
**Status:** mandatory for every implementation PR.

## 1. Rule

No source-code change is complete until its diff has been independently reviewed, its relevant tests and regression tests pass, static/security analysis passes, and the repository's architecture/state/validation records are updated.

This rule applies to AI-generated code exactly as it applies to human-written code. A plausible explanation, successful import, passing single test or statement by an AI that a change is correct is not proof.

## 2. Continuous execution model

GitHub Actions runs deterministic checks on every push to reconstruction branches and every PR targeting main. The required checks are intended to include:

- Ruff correctness and bug-pattern rules (including unused-import detection).
- Mypy type/contract analysis over the currently typed validation/control modules; package-wide typing is being expanded incrementally.
- Bandit static security analysis.
- pip-audit dependency vulnerability analysis.
- Python compile/package-build and clean-install smoke tests.
- Full pytest suite with branch-coverage reporting.
- PR change-traceability check for tests, architecture, matrix and state updates.

The CI workflow does not decide scientific correctness. It does not inspect the clinical suitability of a dataset, validate a medical physics measurement or approve clinical use.

An independent reviewer (ChatGPT/Claude/human) must inspect the complete Git diff for every PR. The reviewer is invoked as part of the development/review interaction; no claim is made that ChatGPT continuously monitors a repository in the background.

## 3. Required change traceability

For a change under src/oncoprecision/ or scripts/:

- at least one relevant test file must change;
- docs/STATE.md must be updated;
- docs/architecture/MASTER_PIPELINE_AND_PHASES.md must be updated;
- docs/validation/master_validation_matrix.json must be updated.

Changes to package dependencies in pyproject.toml require an ADR or explicit development-governance rationale. Changes to DICOM/physics/data/ML semantics also update the relevant protocol, QA or data-governance document.

A waiver is not implicit. If a change truly cannot have a conventional test, the PR must state why, add the closest executable verification available and obtain explicit owner review before merge.

The CI contract check also rejects committed DICOM, patient data, model weights/checkpoints, NumPy research arrays and private keys/certificates.

## 4. Severity and blocking policy

| Severity | Examples | Action |
|---|---|---|
| Critical | PHI/secret exposure, patient leakage, false negative from ROI hard exclusion, fabricated pathology/metrology result, silent data corruption | Immediate stop; fix and add regression test. |
| High | Incorrect units/geometry, incorrect measurement equation, unbounded retry, silent fallback, changed API semantics without migration | Blocks merge until corrected. |
| Medium | Unhandled realistic edge case, unstable numeric boundary, incomplete validation/provenance, resource leak | Fix or document explicit owner-approved disposition. |
| Low | Naming, readability or nonfunctional cleanup | Track; do not disguise it as a blocking defect. |

## 5. Static-analysis policy

Ruff is the fast correctness baseline, including syntax/import errors and selected bug-pattern rules. Mypy is the gradual type-checking gate; type coverage can expand as legacy contracts are typed. Bandit scans Python source for common security mistakes. pip-audit checks the installed dependency graph for published advisories.

A scan result must be triaged. Do not silence a finding with a broad ignore, blanket exclusion or arbitrary suppression. Every suppression must have a narrow scope, reason and revisit condition.

Coverage is reported by branch. It is not initially treated as a substitute for test quality or reference validity. After a measured baseline is reviewed, coverage floors should be set by package/critical module rather than selecting an arbitrary high global threshold.

## 6. Required test design

For a numerical/image/physics change, prefer:
1. independent known-answer or hand-calculable fixtures;
2. boundary and malformed-input tests;
3. invariants and conservation/unit/shape checks;
4. metamorphic or property tests where appropriate;
5. regression fixtures for discovered defects;
6. integration tests across the real caller/callee contracts.

For data governance, DICOM and model training, include negative cases, PHI/logging checks, patient leakage checks, unsupported input behavior and explicit UNKNOWN/ABSTAIN behavior.

A test that only mocks the changed method or copies its formula is not sufficient evidence of correctness.

## 7. Diff-review protocol

The reviewer reads the full diff and relevant surrounding code, then:
- follows data flow from source to output and back to provenance;
- inspects all exception/fallback paths and default values;
- checks units, coordinate transforms, image representation and numerical conditioning;
- examines patient grouping, labels, data-rights gates and test-set isolation;
- checks deterministic seeds, hidden mutable state, concurrency and resource lifetime;
- looks for duplicate modules, unnecessary dependencies, dead code and untested claims;
- verifies that tests fail for the intended defect before the fix where feasible;
- records findings as Critical/High/Medium/Low and confirms that fixes add regression coverage.

## 8. No silent technical debt

A failed check must end in a corrective commit, a new test, an evidence-backed design change, or a specifically named blocker. Do not repeatedly rerun an unchanged failing suite. Do not downgrade a module's evidence state simply to make CI or the matrix green.

## 9. Merge and release gate

All required CI checks must pass; the full diff must have an independent review; and module state, matrix, master pipeline and STATE must agree. The repository owner retains final approval for research endpoints, datasets, access, intended use and merge. A green CI is engineering evidence only, not research efficacy, physical metrology validation or clinical authorization.


### Initial Ruff triage
The first expanded Ruff run exposed inherited import-order findings across the reconstruction baseline. Import-order sorting (I001) is not a correctness gate in this stage and is not enabled globally to avoid unrelated repository-wide churn. Bug-pattern checks remain enabled. Explicit zip length semantics and unused loop-variable findings discovered during the first run are corrected with narrow changes and regression coverage.


## Runtime and type-check target
The package metadata retains its declared minimum Python 3.11. The current Mypy target matches the CI interpreter (Python 3.12) because current NumPy stubs use type syntax parsed for Python 3.12. This static-analysis setting does not prove compatibility with Python 3.11; a separate minimum-runtime CI matrix job is required before that minimum is considered continuously verified.


### Mypy coverage boundary
The active Mypy CI gate currently targets `src/oncoprecision/validation/matrix.py` and `scripts/ci/validate_change_contract.py`. A wider scan found 184 legacy typing findings in 17 modules, so package-wide Mypy is not claimed. These findings are handled incrementally with bounded contracts/tests rather than hidden with global suppression (ADR-0020).
