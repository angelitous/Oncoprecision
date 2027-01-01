# Modal operator runbook — grant-gated recurring ARTOS workers

**Current status:** backend implemented, execution disabled by default. Do not deploy it while the project has no awarded credits or a verified no-overage arrangement.

## Why Modal is the longer-term route

Modal for Builders reviews applications from individual AI builders and commonly awards a compute grant in the USD $1,000–$5,000 range. Awards are not guaranteed. The OncoPrecision application draft requests an initial USD $1,000 and commits to a synthetic-only first milestone.

Apply: https://modal.com/builders  
Draft: \`docs/research/MODAL_FOR_BUILDERS_GRANT_DRAFT.md\`

Modal's Starter plan advertises monthly compute credits, but usage beyond those credits is billable. It is not a hard no-spend cap. The Modal adapter must remain disabled until a written grant, account limits and an enforceable no-overage condition exist. A local JSON cost policy is an application guard, not a provider-side billing limit.

## Security boundary

- The starter Modal adapter accepts only \`SYNTHETIC_ONLY\` and \`PUBLIC_DEIDENTIFIED\` input classifications with no PHI.
- It rejects \`auto_audit_mammo_mx\` and the AIME/remote-BCQE execution path. Do not route identity keys, audit receipts or clinical DICOM through this adapter.
- The adapter serializes one T4 worker, disables provider retries, commits checkpoints to a Modal Volume and verifies the event fingerprint again on the worker.
- The default policy at \`examples/modal-execution-policy.disabled.example.json\` has \`execution_enabled: false\`. Do not set it true until credits and a no-overage arrangement have been verified.
- Modal documents HIPAA/BAA support only for its Enterprise plan. This starter adapter is not a HIPAA/BAA environment and is not approved for PHI or identifiable patient images.

## Provisioning after a grant is awarded

Only after the grant and billing controls are visible in the account:

1. Install the optional runtime locally:

~~~bash
python -m pip install -e ".[training,modal-runtime]"
modal setup
~~~

2. Create the named persistent volume:

~~~bash
modal volume create oncoprecision-artos-state
~~~

3. Stage the following files and directories in that volume. The exact paths are constants in \`scripts/modal/artos.py\`:

- \`/mnt/oncoprecision/governance/modal-execution-policy.json\`
- \`/mnt/oncoprecision/governance/modal-input-manifest.json\`
- \`/mnt/oncoprecision/config/modal-supervisor.json\`
- dataset files, approved DatasetRecord, evidence, frozen patient split and protocol under \`/mnt/oncoprecision\`.

The supervisor config must point every data, manifest, split, protocol, DatasetRecord and evidence path to the volume. It must not use paths inside the repository. The first deployed smoke must use only synthetic data. The adapter currently rejects AIME audit and remote BCQE configuration; no clinical source data is supported by this starter.

4. Populate the policy using the exact awarded credits and written spend limit. Set \`execution_enabled: true\` only after confirming that the projected maximum job reserve is covered by the credits and that provider billing cannot exceed the grant. The field \`spend_controls_verified\` is an operator attestation; it does not create a Modal-side cost cap.

5. Validate the application import and policy offline before deploying. Do not enable the 30-minute scheduled function until the one-shot worker has passed a synthetic-only smoke and volume recovery test.

Deployment entry point:

~~~bash
modal deploy scripts/modal/artos.py
~~~

One-shot scheduler check:

~~~bash
modal run scripts/modal/artos.py
~~~

The scheduled coordinator is event-driven: unchanged completed dataset/code events become no-ops; recoverable jobs are capped; governance and compatibility blocks are not retried. The worker commits the volume after a checkpoint and after the run. Modal Volume semantics are last-writer-wins, so the adapter allows only one worker; do not mount this volume for concurrent mutation.

## Shutdown

If execution must stop, disable the scheduled Modal function in the account and set the committed policy's \`execution_enabled\` to false. Confirm that no running T4 worker remains. Do not rely on changing a local config to stop a remote Job already submitted.

## Current implementation limits

- This adapter is a first grant-gated worker path, not a validated cloud runtime.
- The supervisor's actual data/governance paths must be prepared in the persistent Volume and validated by preflight.
- No current user Modal account is connected, no grant is awarded and no Modal job has been run.
- Do not use this adapter for AIME/remote BCQE, PHI, identifiable mammography, pathology or clinical inference.
