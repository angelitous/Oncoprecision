# ADR-0041 — Safe operator CLI for remote Mammo-MX preflight and bounded audit

- **Status:** ACCEPTED — operator interface contract; exact-head CI and real endpoint verification remain pending.
- **Date:** 2026-12-22.
- **Authority:** \`docs/STATE.md\`, \`docs/architecture/MASTER_PIPELINE_AND_PHASES.md\` and the remote Mammo-MX source/audit contracts.
- **Implementation:** PR #49 Draft, \`feat/mammo-mx-remote-bcqe-asset-loader-20261222\`.

## Context

Mammo-MX is distributed as thirteen ZIP archives. The no-mirror acquisition design must not silently download the complete source archives or expose a broad, destructive acquisition option as the default operator workflow. The remote implementation already provides:

- pinned Zenodo record/archive and Metadata.csv descriptors;
- bounded Metadata.csv download with published MD5, exact byte-length and SHA-256 verification;
- HTTP Range reader with actual \`206\`, exact \`Content-Range\`, strong ETag and no full-body fallback;
- central-directory-only archive indexing;
- HMAC-protected remote asset catalog;
- direct local-header-offset member retrieval, bounded SHA-256 cache and expiring leases;
- resumable per-image remote AIME/DICOM audit journal.

An operator still needs a deterministic command to confirm endpoint capability and, separately, explicitly initiate/restart the bounded image audit.

## Decision

### 1. The installed command defaults to a non-destructive preflight

Add \`oncoprecision-mammo-mx-audit\` and the script shim \`scripts/research/run_mammo_mx_remote_audit.py\`.

Without \`--execute-audit\`, the command may only:
1. read the small pinned Zenodo record JSON;
2. download Metadata.csv in memory and verify exact size, publisher MD5 and SHA-256;
3. make one one-byte HTTP Range request against each of the thirteen archive endpoints;
4. emit a sanitized report with final host, strong-ETag fingerprint, archive size, metadata hash and pass/block reason.

Default preflight **must not** build ZIP central-directory indexes, create or mutate the protected remote catalog, instantiate the image cache, retrieve a DICOM member, invoke AIME pixel decoding, train a model or access TEST.

### 2. Image audit requires explicit operator intent and a bounded cap

Only \`--execute-audit\` may proceed after every archive endpoint passes preflight. Execution requires:
- a valid Mammo-MX DatasetRecord with \`ACCEPTED\` admission and \`PASS\` academic research-use gate;
- an external identity-key file containing at least 32 bytes and a non-secret key-version label;
- external protected catalog database, bounded cache root, append-only audit journal and output directory;
- positive cache byte ceiling and \`--max-images-per-invocation\` limit.

The default image cap is 100 new assets per invocation. A run exceeding the cap returns \`PARTIAL\`; an operator can invoke the same command again with the same release, key version, catalog and journal to resume from the durable receipts.

Any failed one-byte Range/ETag/Content-Range probe blocks before central-directory indexing or source-image access. No full ZIP fallback is allowed.

### 3. Keep source data, credentials and patient linkage outside Git

Catalog, cache, journal, reports and identity key must remain outside the repository. Path symlinks/ancestor symlinks are rejected. On POSIX, group/other access bits on the identity-key file are rejected. Python's portable file-mode API does not verify Windows DACLs; Windows identity-key ACL protection is an operator prerequisite and is not claimed as a software-verified property.

The command reports reason codes and sanitized counts/hashes. It must not log raw ImageID, PatientID, ZIP member path, local DICOM path or identity key bytes.

### 4. Keep audit separate from training and clinical authority

The command only acquires and audits remote members. It does not freeze/promote the FCM protocol, create clinical eligibility, open TEST, or grant rights/ethics/consent authorization. The remote FCM runner remains blocked until a legitimate frozen/preregistered protocol and complete Experiment Bundle are supplied. Malignancy remains blocked.

## Consequences

- Operators can test the exact endpoint Range behavior before any DICOM member retrieval.
- Bounded resumable work is explicit and has a known maximum number of new image members per invocation.
- A failed endpoint or governance record cannot fall through into ZIP indexing or AIME.
- The command can be installed via the project package entry point or used through its repository script shim.
- The command's synthetic tests validate software control-flow only. They do not prove actual Zenodo endpoint availability, real dataset suitability, patient linkage or clinical validity.

## Validation requirements

\`tests/test_remote_audit_cli.py\` must prove:
- default invocation does not create catalog/cache/journal or call the remote audit;
- a failed endpoint probe blocks before ZIP indexing and image audit;
- execution-only options cannot silently activate processing without \`--execute-audit\`;
- an explicit audit passes the per-invocation cap to the resumable audit coordinator.

Exact-head Linux/Windows CI and an operator-network preflight for all thirteen endpoints remain release gates.
