# Module 04 → Module 05 Experiment Registry handoff

**Event schema:** \`OP-EXPERIMENT-INGEST-1.0.0\`  
**Adapter:** \`bcqe/experiment_adapter.py\`  
**Delivery:** immutable local outbox, idempotent by SHA-256

## Contract

Module 04 writes one \`experiment.run.completed\` event that contains:

- experiment identity derived from canonicalized task-result content;
- dataset ID/version, source commit, environment ID, and split/group-manifest hash;
- task IDs and result-envelope references;
- SHA-256 hashes for each result and referenced artifact;
- reference type and evaluation scope for each result;
- target module \`05\` and stable idempotency key.

The adapter verifies that each task result is an OP-TC04 result, checks its artifact references, requires source-code/config provenance, and rejects subject keys that look like the raw six-digit Mammo-MX identifier.

## Outbox workflow

\`\`\`python
from pathlib import Path
from bcqe.experiment_adapter import build_experiment_event, write_outbox_event

event = build_experiment_event(
    result_paths=list(Path("runs/TC04").glob("image_*/result.json")),
    run_context={
        "dataset_id": "Mammo-MX",
        "dataset_version": "zenodo-17740027-v1.0.0",
        "code_commit": "<pinned-commit>",
        "environment_id": "<locked-environment-id>",
        "split_manifest_sha256": "<sha256-of-group-or-split-manifest>",
    },
)
event_path = write_outbox_event(event, "runs/TC04")
\`\`\`

The output is written to \`runs/TC04/module05_outbox/<idempotency_key>.json\`. Repeated writes with the same event return the existing file. The event contains only pseudonymous identifiers, hashes, result metadata and relative artifact names; source DICOM and original filenames are not copied.

## Live registration boundary

The inspected \`sprint/S1\` baseline did not expose a Module 05 Experiment Registry API/client. Therefore this increment does **not** claim successful live registration. It establishes an explicit client contract:

\`registry_client.register_experiment(event) -> dict\`

A real Module 05 client can be injected through \`register_with_module05\`. It must persist the idempotency key, reject conflicting content under the same key, and return a receipt. Do not replace this with a guessed HTTP endpoint.

For the B0 pilot, \`split_manifest_sha256\` represents the deterministic patient-group/sample manifest with all cases marked \`UNASSIGNED\`; this is **not** a train/validation/test split. Supervised experiments must supply a genuine patient-level split manifest.


## Runtime schema enforcement

The adapter uses the repository-local, allow-listed Draft 2020-12 schemas. It validates each result envelope before reading its artifact references, validates the assembled Module 05 event before returning it, and validates again at the outbox/live-client boundary. Remote schema resolution is not used.

The generated annotation, model and public aggregate manifest types are validated at their production points:
- TissueSeg validates each expert/adjudicated pixel annotation record against `tc04-tissue-annotation.v1.schema.json`.
- The D1-D4 ordinal model validates `to_manifest()` output against `tc04-density-model-manifest.v1.schema.json`.
- The real-data B0 runner validates its aggregate-only public summary against `tc04-b0-aggregate-summary.v1.schema.json`; it enforces a minimum of five distinct patients and excludes subject/image identifiers.

The CI checks that all seven registered schemas compile and exercises these producer/consumer paths. Invalid, incomplete, or unknown-schema payloads fail closed before export or handoff.

## Patient-linked privacy boundary

The event schema includes stable pseudonymous subject/image keys and image/artifact hashes so a registry can preserve experiment grouping and provenance. These values are linkable pseudonyms, not anonymous data. Therefore `register_with_module05` now rejects clients that do not explicitly declare `privacy_scope = "LOCAL_RESTRICTED"`.

A successful client response must validate against `tc04-module05-registry-receipt.v1.schema.json` and must echo the exact `idempotency_key` and `experiment_id` submitted. The receipt marks `privacy_scope = "LOCAL_RESTRICTED"`. No central/cloud transfer is implemented. A central registry must use a distinct aggregate-only schema that contains no stable subject keys, image hashes, per-image result references, or patient-level artifacts.

## Cross-module input boundary

The normalized Module 01/02/03 input envelope and consumer adapter are documented in `docs/integration/module01-03-to-module04-input.md`. The upstream schema is `tc04-upstream-input.v1.schema.json`; the receipt schema increases the registered runtime schema count to seven.
