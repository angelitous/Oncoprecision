# Lightning AI: first no-cash GPU run for ARTOS

**Status:** implementation prepared; not yet authenticated or executed against a user-owned Lightning account.

## Why Lightning is the first option

Lightning AI provides managed batch Jobs that run from a snapshot of an existing Studio, select a machine type, and exit when the command completes. Jobs can be submitted through the Python SDK, inspected, stopped, and their logs/artifacts retrieved. Studio-job outputs are persisted in the Teamspace Drive under /teamspace/jobs/<job-name>.

The Free plan includes one CPU Studio. Eligible accounts may also receive promotional compute credits usable for GPU Jobs. The credit award is variable and subject to Lightning's current eligibility rules; **the balance displayed in the account is the only value the operator should use**. The public T4 list price is currently USD $0.55/GPU-hour before any interruptible discount. ARTOS estimates at that full list price and adds a 50% safety factor; it does not assume an interruptible discount.

This is a finite, one-job bridge. It is not a promise of unlimited free GPU.

References:
- https://lightning.ai/pricing
- https://lightning.ai/docs/sdk/stable/examples/jobs
- https://lightning.ai/docs/platform/inference/batch-jobs
- https://lightning.ai/docs/platform/inference/batch-jobs/job-outputs
- https://lightning.ai/docs/platform/overview/faq/billing

## No-cash operating rules

1. Do not add a payment card or enable a pay-as-you-go billing path. The submitter requires an explicit --confirm-no-payment-method attestation and a current dashboard-reported credit balance.
2. If the account shows zero promotional credits, do not submit a GPU Job. Use the free CPU Studio for code, data-contract and test work.
3. One T4 Job at a time; interruptible=True; max_run_attempts=1; no platform retry loop; no unattended recurrence. The first job is capped at 30 minutes by default and the cost estimator uses the full $0.55/hour T4 price plus a 50% safety factor.
4. The estimate is not a provider-side hard billing limit. The no-payment-method requirement is the no-cash guard. If a payment method is already attached, **do not launch** this Free-plan path. The launcher cannot inspect or remove account billing instruments.
5. Only synthetic data is allowed in the first Job. The script refuses to fall back silently to CPU, records the actual GPU model, and marks its output SYNTHETIC_SOFTWARE_VALIDATION_ONLY.
6. Do not upload PHI, identifiable mammograms, restricted datasets, AIME identity keys, or remote BCQE source-audit material. This starter runner is not the institutional clinical-data backend.
7. The Job's artifacts are stored in the Teamspace Drive and downloaded locally under artifacts/lightning/. Do not copy private credentials into the repo or Job environment.

## One-time Studio preparation

1. Create a free Lightning account and one CPU Studio. Do not add a card. Check the account's current promotional credit balance in the Billing/Usage UI.
2. Connect the Studio to this repository and check out branch feat/autonomous-training-runtime-20270101. The repo directory should be available inside the Studio.
3. In the Studio terminal:

~~~bash
python -m pip install --upgrade pip
python -m pip install -e ".[training,lightning-runtime]"
lightning login
~~~

4. Verify the environment before requesting GPU:

~~~bash
python - <<'PY'
import torch
print("PyTorch:", torch.__version__)
print("CUDA visible in Studio:", torch.cuda.is_available())
PY
~~~

The Studio itself can remain CPU-only. The T4 is attached to the finite Job, not to a permanently running Studio.

## Submit the first bounded T4 smoke

Run this from the Studio terminal, from the repository root. Replace the three Lightning identifiers with the values shown in the account. The dollar balance must be the current unspent promotional credit shown in the UI, not the original award.

~~~bash
python scripts/lightning/submit_synthetic_job.py \
  --org YOUR_LIGHTNING_ORG \
  --teamspace YOUR_TEAMSPACE \
  --studio YOUR_STUDIO \
  --verified-free-credits-usd 5.00 \
  --max-job-seconds 1800 \
  --max-cost-per-job-usd 0.50 \
  --confirm-no-payment-method
~~~

The example 5.00 is an illustration only. Replace it with the current available balance, or do not run. If the account's balance is smaller, lower --max-job-seconds and --max-cost-per-job-usd so the projected reserve remains below the balance. Do not add a payment card to obtain more credits.

The submitter will:
- hash the source tree and the synthetic run specification;
- reject PHI or non-synthetic data;
- check the verified free-credit balance against the projected job reserve;
- submit exactly one interruptible T4 Job with one provider attempt;
- wait for the finite job, stop it at its wait deadline, and download its artifacts;
- verify the synthetic report and output hashes;
- persist the event/job state locally so an unchanged completed event becomes a no-op.

The expected result is a report with the actual GPU model, synthetic density-training/calibration summary, model hash and run-manifest hash. This proves that the ARTOS training path can execute in a managed T4 Job. It is **not** clinical validation, external model validation, or evidence of model performance on Mammo-MX.

## Where outputs appear

- Lightning UI: open the Job link printed by the submitter.
- Teamspace Drive: /teamspace/jobs/<job-name>.
- Local download: artifacts/lightning/<job-name>/.
- Local scheduler state: ~/.oncoprecision/lightning-synthetic-state.json.

If the Job is interrupted or fails, inspect its logs and artifacts. The first synthetic smoke is intentionally not retried automatically because free credits are finite.

## What this does not enable

This starter backend does not run:
- auto_audit_mammo_mx;
- remote BCQE streaming through AIME;
- clinical images, PHI or patient-level source data;
- automatic recurring GPU submissions;
- model promotion or clinical deployment.

For an authorized public/de-identified cohort, a separate supervised-job adapter can use the existing Experiment Registry and checkpoint contracts after the exact dataset license, institutional authorization, privacy review and split manifest have been staged into the Teamspace Drive. Never use the starter GPU bridge as a way to bypass those controls.

## Longer autonomous runway

For recurring event-driven GPU work, request Modal for Builders credits: https://modal.com/builders. Modal's program accepts individual AI projects, commonly considers $1,000–$5,000 credit requests, and reviews applications individually. ARTOS already has an optional Modal adapter, but its execution flag defaults off and must remain off until credits, account spending controls and a no-overage arrangement are explicitly confirmed.

Modal Starter and Lightning Free both contain variable/pay-as-you-go elements. Do not treat either as unlimited zero-cost compute. No scheduled cloud worker should be enabled until a verified credit balance and an enforceable zero-out-of-pocket condition exist.
