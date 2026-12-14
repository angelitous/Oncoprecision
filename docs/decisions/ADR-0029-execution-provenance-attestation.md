# ADR-0029 — Ed25519 execution provenance and snapshot assurance

- **Status:** Accepted — implementation and full CI verified on PR #6 HEAD `42deb78f7d381038c47745e209009db45d85d1ce`.
- **Date:** 2026-12-13
- **Scope:** MVP-0B.3 verified experiment execution and E0.16 immutable input snapshots.

## Context

E0.16 made the runner consume a content-addressed input snapshot and bound its digest into the RUN_STARTED execution-context hash. That establishes which bytes the local workflow recorded as its inputs, but the local SQLite event chain and content-addressed files remain unsigned. A privileged local actor can replace local artifacts and recompute hashes. The registry also did not independently authenticate the executor identity that produced the output.

The next assurance increment needs a cryptographic statement that binds the executor's enrolled signing identity, the immutable snapshot, the exact run-start event, the runner configuration/version, and the result/artifact payload. It must not put private key material into any tree captured by E0.16.

## Decision

### 1. Asymmetric signing and key identity

Use Ed25519 through the maintained cryptography package. The private key is held in an external file; the public key is enrolled in an administrator-managed trust store. The key ID is the SHA-256 fingerprint of the 32-byte raw Ed25519 public key.

The trust-store record binds:
- key_id and executor_id;
- Ed25519 public key;
- TRUSTED or REVOKED status;
- not_before_utc / optional not_after_utc;
- explicit allowed_runner_ids.

Duplicate key fingerprints are rejected. Revocation changes the current trust record to REVOKED, and subsequent record-results or verify-results calls reject attestations signed with that key.

executor_id is an operator-declared identifier. It is not inferred from hostname, username or other host metadata. The signature demonstrates possession of the enrolled private key under the supplied trust anchor; it does not prove the physical machine or runtime identity.

Private keys must be outside the repository, source directory, intake directory and run root. The CLI rejects configurations that would include private key or trust-store files in any E0.16 captured tree. On POSIX, the private key must have owner-only permissions; the public trust store must not be group/world writable. An optional PEM passphrase is obtained only from a named environment variable, never from argv. No secrets enter the registry or run report.

### 2. Run-start identity binding

Extend the verified RUN_STARTED payload with:
- executor_id;
- executor_key_id;
- trust_store_sha256, the digest of the exact trust-store bytes used to authorize the signer;
- provenance_nonce, a cryptographically random 256-bit value.

All four values participate in execution_context_sha256. The existing input_snapshot_sha256 remains required for a signed execution. The exact public trust-store bytes are copied to run-root/provenance-trust-store.json and recorded as a result artifact.

### 3. Detached attestation envelope

After the runner has produced its summary and result payload, create a canonical statement containing:
- experiment/run/manifest/bundle identity;
- E0.16 snapshot digest and execution-context digest;
- the exact RUN_STARTED event hash;
- executor ID, key fingerprint, trust-store digest and per-run nonce;
- runner ID/version, host class, runtime and random seeds;
- started, finished and attested timestamps;
- canonical result-report payload digest;
- canonical output-artifact-set digest.

Sign the canonical JSON statement using Ed25519. Store the detached envelope at run-root/execution-attestation.json.

To avoid a circular dependency, the signed report-payload digest is calculated before the attestation artifact record is appended. The final result report then lists the attestation file as an artifact with its own byte digest and size. The signature therefore binds all other report fields and output artifacts, while the final report/registry binds the detached signature file itself.

### 4. Independent verification and revocation

record-results and verify-results must:
1. verify the E0.16 snapshot and all result files;
2. verify the report's attestation/trust-store artifact inventory and byte hashes;
3. recompute the canonical attestation statement digest;
4. verify that statement fields match the manifest, bundle, run-start receipt, exact start-event hash, runner and report;
5. load the trust policy captured at execution and verify the enrolled key was valid for that executor and runner at attestation time;
6. load the current trust store supplied separately by the verifier, reject a trust-store path inside the run root, and reject a missing, revoked or currently unauthorized key;
7. verify the Ed25519 signature;
8. verify the attestation/trust-store artifact receipts against the append-only SQLite event chain.

The current trust store is a separate input to the verifier and is treated as the administrator-managed trust anchor. Its file and distribution must be protected independently from the local run root and registry. Verification rejects trust-store paths inside the run root and rejects group/world-writable trust stores on POSIX.

## Alternatives considered

### Hash-only provenance

Rejected. Hashes provide integrity checks over bytes but do not authenticate who produced a statement. A privileged local actor can rewrite an unkeyed hash chain.

### HMAC stored with the run

Rejected. A symmetric key colocated with the run would allow the verifier to forge attestations. The signing key must remain external; verification needs only a public key.

### Self-signed key included in the attestation

Rejected. A key included by the same artifact cannot establish trust by itself. The public key must be enrolled independently in the administrator trust store.

### Hostname/username-derived executor identity

Rejected. These values are mutable and do not provide cryptographic identity. The executor ID is explicitly assigned and bound to a private key enrolled by an administrator.

### TPM/HSM/OS keychain/cloud KMS and remote timestamping

Deferred. These provide stronger key custody and/or time assurance but require environment-specific services, provisioning and privileges. The current increment establishes a portable Ed25519 baseline and clearly declares the remaining trust assumptions.

## Assurance boundary and residual risks

- A local wall clock is used for started_utc, finished_utc and attested_utc; these timestamps are not trusted time. No TSA/RFC 3161, monotonic hardware clock or clock attestation is provided.
- The trust store is an external trust anchor supplied by the verifier. If a privileged actor can replace that trust store as well as the registry and local run artifacts, the local system cannot establish a remote trust boundary.
- No HSM, TPM, secure enclave, OS keychain, cloud KMS, remote signing service, transparency log, external witness, WORM object store or multi-party approval is integrated.
- An executor with access to the private key can sign false statements. Ed25519 does not attest a physical machine, secure boot, clean interpreter or unmodified runtime.
- The signature authenticates the signed statement under the supplied trust anchor. It does not prove data rights, de-identification, labels, pathology linkage, model correctness, scientific validity, diagnostic performance or physical calibration.
- E0.16's per-file capture remains a time-interval capture, not an atomic filesystem-wide snapshot. Local run artifacts are not WORM.
- The direct-library E0.16 snapshot API remains available for compatibility tests. The integrated experiment run-pathway CLI requires E0.17 signing.

## Consequences

- Signed run records can be independently checked using a separately provisioned public trust store, without exposing the private signing key.
- The exact execution-time trust policy and current revocation state are both considered during result registration and later verification.
- E0.16 snapshot identity, event-chain identity and detached signature are tied together with explicit hashes rather than inferred from path or hostname.
- Production CLI users must create and enroll a key before run-pathway. The trust store must be backed up and protected as a trust anchor.
- The current synthetic adapter is the only enabled runner. No scientific or clinical pathway becomes validated by this ADR.

## Verification plan

- Ed25519 key generation, no-overwrite semantics, trust enrollment, executor/runner allowlist, validity, permissions and revocation tests.
- End-to-end signed run-pathway test binding the E0.16 snapshot and exact run-start event to the detached attestation.
- Adversarial verification tests for signature tampering, altered report/artifact bytes, wrong trust anchor, runner mismatch, private-key placement inside captured trees and post-run key revocation.
- Full suite, Ruff, Mypy, Bandit, compileall, package build/install/CLI smoke, pip-audit and PR traceability contract.

## Verification evidence

- GitHub Actions PR run [49201076167](https://github.com/angelitous/Oncoprecision/actions/runs/49201076167) — SUCCESS.
- GitHub Actions push run [49201071738](https://github.com/angelitous/Oncoprecision/actions/runs/49201071738) — SUCCESS.
- Full suite: 559 passed in 27.64 s; global branch-enabled coverage report 79%; provenance.py 71%; pathway_runner.py 82%; execution.py 77%; registry.py 76%.
- Ruff, incremental Mypy, Bandit, compileall, MVP-0A matrix validation, source/wheel build, clean wheel install and CLI smoke test, pip-audit and PR traceability/protected-artifact contract all passed.
- CI resolved cryptography 51.0.1.

The pull request remains Draft and no merge or deployment was performed.
