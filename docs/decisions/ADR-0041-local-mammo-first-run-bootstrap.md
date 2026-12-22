# ADR-0041: Local Mammo-MX first-run bootstrap

- **Status:** Accepted for engineering workflow; does not grant dataset or institutional approval.
- **Date:** 2026-12-22
- **Decision owners:** OncoPrecision engineering; institutional/ethics/legal authorities retain their own approval authority.

## Context

The repository already contains the typed DatasetRecord admission gate, the Mammo-MX acquisition utility, a source-specific audit, the D1-D4 density trainer, frozen-protocol tooling and the local autonomous campaign supervisor. Operators still had to manually assemble paths, external governance files, identity-key environment configuration and a local supervisor JSON. That friction makes the first real research campaign difficult to initiate and increases the risk of putting sensitive state inside the repository.

## Decision

Provide a Windows PowerShell bootstrap and an operator runbook for the existing local supervisor. The bootstrap:

1. Requires a pre-existing local Mammo-MX data directory containing the source metadata and acquisition manifest.
2. Creates a workspace under the user's local application-data directory, outside the repository and source tree.
3. Copies unapproved DatasetRecord/evidence templates and a DRAFT density protocol into that workspace.
4. Generates a 256-bit random HMAC identity key and stores it in the current Windows user's environment.
5. Writes a strict supervisor configuration for the existing D1-D4 density campaign.
6. Leaves admission and human-review attestations unresolved; it never fills or flips an approval field.

The runbook documents full B0-B6 acquisition using the existing verified Zenodo downloader. The B0 pilot is not treated as a full-cohort density dataset. It explains documentary review, protocol freeze, validation, supervisor execution and ledger verification.

An admission-report CLI presents the academic gate separately from commercial-use permission. It is informational and does not alter DatasetRecord or evidence files.

## Invariants

- Academic permission does not imply commercial permission.
- CC BY source availability does not establish institutional ethics/consent, local authorization, privacy validation or suitability for every downstream task.
- Human evidence booleans remain operator attestations; the software does not authenticate external documents.
- No pixel audit or training occurs until the existing fail-closed gates pass.
- D1-D4 reader density is not BI-RADS, pixel tissue segmentation, pathology or malignancy.
- Model artifacts remain retrospective research artifacts; clinical deployment remains blocked.
- Source images, local governance files, HMAC keys, checkpoints and patient-level artifacts remain outside Git.

## Consequences

Operators receive a repeatable local setup path and a single documented execution command. Real training remains conditional on actual local source availability, independently reviewed rights and institutional evidence, accepted DatasetRecord, complete B0-B6 audit, patient-grouped split, canonical compatibility/adapter gates and a PI-approved frozen protocol. The bootstrap itself is not evidence of any of those approvals.

## Validation boundary

Unit tests cover admission-report semantics. CI must validate the exact PR head. The PowerShell bootstrap must still be exercised on the operator's Windows machine. No real-cohort training or clinical validation is claimed by this ADR.
