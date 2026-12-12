# Development protocol

## Source of truth
All source, tests, research protocols, architecture decisions and active state are committed to GitHub. No essential implementation lives only in chat, Colab or an untracked local folder.

## Branches
- main: accepted baseline.
- rebuild/*: foundation reconstruction.
- research/*: scoped experiments.
- feat/*: approved component implementation.

Use focused commits and PRs. Do not force-push shared branches or commit directly to main during research development.

## Required cycle
1. State problem and evidence.
2. Define behavior and acceptance criteria.
3. Review literature and existing implementations.
4. Implement the smallest complete vertical slice.
5. Add unit/integration tests.
6. Run lint, tests and data-free checks.
7. Record outcomes, limits and next action in docs/STATE.md.
8. Commit to GitHub.

## Experiment record
Record research question, preregistered endpoint, dataset/version/hash, patient-split hash, code commit, model/config/version, seed, environment, metrics/denominators/confidence intervals and deviations.

## No audit loops
An audit must lead to code, a test or a decision. Do not repeat audits without implementing the next actionable item. If blocked by local data/hardware/approval, continue with data-independent components and state the blocker.

## Training gate
No training/tuning on clinical cohorts until provenance, licenses, patient grouping, annotation semantics, split manifest and protocol are verified. Test data remain sealed. Synthetic fixtures are software tests, not clinical evidence.

## Evidence labels
- Engineering-tested: software contracts/tests pass.
- Research-evaluated: specified retrospective cohort/reference supports reported metrics.
- Externally evaluated: independent cohort and prespecified analysis.
- Clinically validated/authorized: only after applicable prospective evidence, quality system and regulatory pathway.
