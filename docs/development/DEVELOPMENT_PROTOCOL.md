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


## GitHub-first deliverables and evidence (mandatory)

GitHub is the durable review surface and source of truth for all project work. A task is not delivered merely because it ran on a local machine or was described in chat.

- **Code:** commit all implementation, scripts, schemas, tests and reproducibility helpers to the active feature/integration branch. Keep canonical code in `src/`, `scripts/`, `tests/`, schemas and workflows; `solutions/` indexes and explains it instead of duplicating it.
- **Results:** commit generated non-secret result JSON, metrics, tables, benchmark summaries, validation reports, plots/overlays that are permitted to redistribute, and run receipts under `solutions/<workstream>/<deliverable>/`. Preserve raw machine outputs when useful; also provide a concise human-readable README with command, environment, commit, test results, artifact inventory, denominators and limitations.
- **Reproducibility:** include exact commands, configuration templates without secrets, dataset/source version, manifest and artifact hashes, random seeds, code commit, environment and test/CI URLs. A result without its input/protocol/code lineage is marked INCOMPLETE, not successful.
- **Publication:** push the branch and verify the remote SHA. Open/update a PR for each coherent vertical slice. Record exact-head CI status; never claim CI or runtime success from a local message alone.
- **Large/public datasets and binaries:** preserve authoritative source, exact release/version, license/attribution and checksums. Re-host public files in the repository or GitHub Release/LFS when redistribution is allowed and storage limits are suitable. For large source corpora, prefer a reproducible acquisition manifest and exact retrieval command over duplicating the corpus in ordinary Git history. This is a storage/reproducibility decision, not a claim that a public dataset is private.
- **Security boundary:** never commit authentication credentials, passwords, private signing keys or HMAC/identity secrets. Resolve unclear redistribution terms before publishing. Do not place non-public clinical data in a public repository.
- **No silent omissions:** if an artifact cannot be published, the solution README must name the artifact, reason, authoritative location and checksum/reference where available.

Every completed work item must update the relevant source/tests plus `solutions/`, `docs/STATE.md`, and the governing backlog/matrix/architecture when its status changes. No audit-only loop: each work cycle must produce code, a test, a decision or a specific blocker.


### MVP scope and hospital delivery authority

The complete MVP 0.1 and P0–P15 instructions are already the approved product scope. The GitHub solutions ledger is a delivery/evidence mechanism, not a smaller MVP or competing roadmap. The owner-selected integrated/API-first route governs how the complete MVP is exposed locally; it does not authorize dropping scientific pathways or release tiers. Hospital handoff means a controlled retrospective technical/research evaluation package, not clinical use.
