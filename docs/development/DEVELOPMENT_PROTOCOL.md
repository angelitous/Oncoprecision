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


## Integrated scientific decision and collaboration rules

The binding project-wide policy is documented in [INTEGRATED_DEVELOPMENT_FRAMEWORK.md](../governance/INTEGRATED_DEVELOPMENT_FRAMEWORK.md) and ADR-0002.

### Branch and source-of-truth rules

- The active clean reconstruction is `rebuild/research-platform-20261211`, currently proposed to `main` through PR #4.
- Until PR #4 is accepted, `main` is the integration target, not the active reconstructed research baseline.
- Use `rebuild/*` for reconstruction, `research/*` for scoped experiments and `feat/*` for approved component work.
- Do not create a second competing architecture or force-push the shared reconstruction branch.
- Code, tests, protocols, ADRs, non-identifying manifests and state must be saved in GitHub. A chat, Claude conversation or notebook is not a durable project record.

### Required decision record

For material choices, record the problem, evidence label (VERIFIED / SUPPORTED / HYPOTHESIS), source/version, alternatives, cost, risks, acceptance criteria and revisit trigger. No technology, model, dataset or service is selected solely because it is popular or suggested by an AI system.

### AI collaboration boundaries

- Claude.ai connected to GitHub without Claude Code is used for repository-context research, architecture reasoning, code proposals and review. Do not assume that this connection can execute commands, run tests, train models, commit or push.
- GitHub Actions is the execution environment for committed CI workflows. CI logs and statuses—not conversational statements—prove that a workflow ran.
- The authorized ChatGPT GitHub integration may perform supported repository reads/writes. Write operations must target an explicit branch, create a traceable commit and be followed by applicable validation.
- The project owner retains control of scientific scope, data access, protocol changes and high-impact merges. AI output is a proposal until verified.

### Execution cycle

1. Define a concrete problem and acceptance criteria.
2. Check authoritative documentation, standards, primary literature and mature implementations.
3. Record an ADR when the decision changes architecture, data policy, scientific endpoint or operating model.
4. Implement the smallest complete vertical slice.
5. Add unit, integration, regression or data-contract tests appropriate to the change.
6. Run CI and record the exact commit, workflow, result and limitations.
7. Update docs/STATE.md and identify the next implementation action.
8. Keep moving on independent workstreams when a data, approval or hardware dependency blocks one path.

An audit must end in a code change, a test, a decision or a specific blocker. Do not repeat unchanged audits. Training gates in the research protocol remain mandatory.


## Continuous code assurance — mandatory

Every code change follows the complete diff-review and automated assurance process in docs/development/CONTINUOUS_CODE_ASSURANCE.md. CI runs Ruff correctness/bug-pattern/import checks, Mypy, Bandit, compile checks, pytest with branch-coverage reporting, package build/clean-install smoke tests and production dependency audit. PRs changing source also require tests, docs/STATE.md, the master pipeline and matrix updates. An independent reviewer inspects the full diff and records Critical/High/Medium/Low findings. ChatGPT review is performed when invoked during development; it is not an unattended background monitor.
