# OncoPrecision project memory

## Purpose

This directory contains a compact, recoverable context layer over the canonical repository. It prevents session context from becoming a transcript dump and avoids loading the complete project into every analysis.

The repository remains the system of record. Existing DatasetRecord/governance, DataCatalog, Research OS evidence and source registries, pathway/protocol files, ADRs, validation matrix, source code, tests, and Experiment Registry retain ownership of their data. This layer only indexes and links to them.

## Components

- `ACTIVE_CONTEXT.json`: one small, curated capsule with the active workstream and `active_analysis` record: current research question, objective, status, verified findings, hypotheses, open questions, evidence references and limitations. It also carries decisions, blockers, next actions and canonical source paths.
- `catalog.json`: generated metadata-only file index. Each record contains a stable path-derived ID, type, title, short summary, headings, body-derived keywords, tags, size, line count, and SHA-256.
- `CHECKPOINTS.jsonl`: append-only, hash-chained session checkpoints. It is not loaded by default; the chain is checked by `verify`.
- `src/oncoprecision/project_memory.py`: index, verify, search, show, context, and checkpoint implementation.
- `oncoprecision memory`: CLI entry point.

## Retrieval policy

The active capsule is the only project-wide context loaded by default. The first `memory context` call automatically creates the catalog if it does not exist. Search returns a small set of high-scoring source excerpts within a strict token budget. Full documents are retrieved only by record ID. A SHA-256 mismatch marks the metadata catalog stale; search/show are blocked and context withholds excerpts until the catalog is rebuilt.

The index scans documentation, architecture decisions, registries, schemas, source, tests, scripts, CI definitions, contracts, examples, and integration solutions. It does not scan the `reports/` tree because DICOM privacy/audit reports may contain UIDs or other sensitive derived metadata. It skips raw-data, model, run, cache, secret, legacy and dataset payload directories. It never stores image pixels, patient exports, weights, private run logs, keys, passwords, tokens, or secrets. The project source adapters under `src/oncoprecision/datasets/` remain indexable.

No second experiment registry, dataset registry, or source-of-truth document is introduced. Scientific findings must remain linked to their source record, evidence level, scope, limitations, and reproducible artifact.

## Commands

Run from the repository root after creating/activating the project virtual environment. Install the editable package once:

```powershell
python -m pip install -e .
```

Then use the CLI:

```powershell
# Rebuild the metadata catalog after meaningful repository changes
oncoprecision memory refresh-index

# Load only the compact active context (default 1,200-token budget)
oncoprecision memory context

# Load the active context and retrieve evidence relevant to a question
oncoprecision memory context --query "Mammo-MX sealed TEST cache lease"

# Search the metadata catalog (default 2,400-token budget)
oncoprecision memory search "patient HMAC Mammo-MX"

# Limit a search to a metadata category
oncoprecision memory search "density training" --kind implementation --limit 5

# Retrieve one exact source artifact by its returned record ID
oncoprecision memory show "architecture_decision:docs/decisions/ADR-0039-dataset-size-independent-storage-and-artifact-rehydration.md"

# Verify source hashes, missing records, active context, and checkpoint chain
oncoprecision memory verify
```

In a development checkout that is not installed as a package, use the Python entrypoint already present in the environment: `python -c "from oncoprecision.cli import main; raise SystemExit(main())" memory context`.

## Recording a session checkpoint

Create a small JSON input outside the repository (or in a private, ignored local workspace) with these fields:

```json
{
  "summary": "What changed and what the next session must understand.",
  "completed": ["Verified implementation or analysis result."],
  "decisions": ["Decision that must remain stable."],
  "blockers": ["Unresolved issue or explicit evidence gap."],
  "next_actions": ["Next concrete action."],
  "source_refs": ["docs/STATE.md", "docs/decisions/ADR-0039-dataset-size-independent-storage-and-artifact-rehydration.md"],
  "active_analysis": {
    "analysis_id": "STABLE-ANALYSIS-ID",
    "title": "Current analysis title",
    "research_question": "The exact question being investigated.",
    "objective": "What this analysis is intended to establish.",
    "status": "IN_PROGRESS",
    "verified_findings": ["Only findings supported by linked evidence."],
    "hypotheses": ["Claims still awaiting verification."],
    "open_questions": ["Unresolved question."],
    "evidence_refs": ["docs/STATE.md"],
    "limitations": ["Known scope or evidence limitation."]
  }
}
```

`active_analysis` is optional in a checkpoint input. When supplied, it replaces the active analysis capsule after schema validation; otherwise the current active analysis is preserved.

Append and activate it:

```powershell
oncoprecision memory checkpoint --input-json .\private\session-checkpoint.json
oncoprecision memory verify
```

A checkpoint records the current Git branch/commit, links to the previous checkpoint hash, and updates the active capsule. The checkpoint log is append-only; never edit old records to rewrite history. Keep the checkpoint concise and factual. Distinguish VERIFIED implementation, synthetic evidence, external-source validation, hypotheses, and blockers.

## Resume protocol

1. Run `memory context`.
2. Run one targeted `memory context --query "..."` for the current question.
3. Open only the returned source references that are required to make the next decision.
4. Check source hashes / validation state before relying on old conclusions.
5. At a meaningful milestone, append a checkpoint and refresh the index.

The default context must remain small. Full history, source files, and experimental artifacts are retrieved only when needed.
