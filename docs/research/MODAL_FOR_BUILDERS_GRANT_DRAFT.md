# Modal for Builders: application draft for OncoPrecision ARTOS

**Program:** Modal for Builders  
**Suggested request:** USD $1,000 in compute credits for a first gated phase  
**Status:** draft only; not submitted  
**Official application:** https://modal.com/builders

## Project title

OncoPrecision ARTOS — Reproducible, interruption-resilient medical-imaging research infrastructure

## Short description

OncoPrecision is building a research platform for medical-imaging AI with explicit dataset governance, patient-level split controls, reproducible experiment records, identity-bound training checkpoints, and evidence-preserving model evaluation. ARTOS (Autonomous Research & Training Operating System) is its compute layer: a finite, event-driven training supervisor that can run bounded GPU jobs, persist full-state checkpoints, recover from preemption, verify artifact provenance, and stop automatically when no approved data/code event exists.

The first Modal workload is deliberately limited to synthetic and approved public/de-identified mammography research data. It does not process PHI, does not perform clinical deployment, and does not claim clinical validity.

## What will run on Modal

- A single T4 worker at a time, with bounded per-job runtime and event-based admission.
- Synthetic density-model training and validation to verify the runtime and artifact pipeline.
- Full-state checkpoints and durable volume commits between epochs.
- A CPU coordinator that submits a GPU worker only for a new approved dataset/config/code fingerprint.
- SHA-256 verification of reports and model artifacts before importing results into the canonical local Experiment Registry.
- Explicit no-op on unchanged completed events; no endless epochs and no open-ended retry loop.

## Why credits are needed

There is no operating budget before commercialization. Compute credits are required to validate the complete preemptible-GPU path without creating cash outflow. A modest first grant lets the project measure actual T4 runtime, checkpoint overhead, artifact persistence and reproducibility before requesting any larger allocation.

The initial request is intentionally small. The platform is configured for one concurrent worker, bounded T4 time, explicit per-job credit reserve and no automatic provider retries. We will not deploy a GPU worker unless the awarded balance, spend controls and no-overage arrangement are confirmed.

## First milestone

1. Deploy the disabled-by-default worker and run a synthetic-only T4 smoke.
2. Record real elapsed time and compute usage for the synthetic density/calibration pipeline.
3. Interrupt one synthetic job and verify checkpoint recovery in a second finite job.
4. Verify that unchanged source/data fingerprints cause a no-op.
5. Publish a technical summary describing the runtime, reproducibility and measured compute usage.

The result is engineering evidence only, not clinical or external model validation.

## Data and privacy boundary

No PHI, identifiable patient images, AIME identity keys, restricted source data or clinical records will be uploaded as part of this first grant phase. The first milestone uses synthetic mammography data. Any later public/de-identified cohort will be admitted only after its exact license, authorization, privacy review, dataset manifest and patient-level split are verified. No patient data will be placed on a non-BAA Modal plan.

## IP and dissemination

OncoPrecision's proprietary product architecture, private research workflows, customer-facing software, private datasets and future commercial model weights remain separate intellectual property. We can share a synthetic-only reproducibility demo, engineering measurements and a technical write-up about checkpointing and event-driven compute. Any release of source code, weights or research data would be reviewed separately for ownership, licenses, privacy and institutional obligations.

## Credit sizing and controls

- Request: USD $1,000 initial compute grant.
- Worker concurrency: 1.
- Initial accelerator: T4.
- Provider retry count: 0; ARTOS controls any reviewed recovery.
- Per-job duration: limited by the committed policy; initial smoke under 30 minutes.
- Data: synthetic only for the initial milestone.
- Execution default: disabled until grant award and enforceable spend controls are verified.
- Account: no deployment or billing activation until the grant is visible and out-of-pocket exposure is explicitly controlled.

## Suggested demo

A short screen recording showing:
1. The synthetic-only input manifest and fixed event fingerprint.
2. A T4 worker starting from a finite job.
3. A checkpoint commit and job artifact manifest.
4. A simulated interruption and recovery.
5. The second scheduler pass returning NOOP after the same event is complete.

This demo can be produced without disclosing private patient data or proprietary model weights.

