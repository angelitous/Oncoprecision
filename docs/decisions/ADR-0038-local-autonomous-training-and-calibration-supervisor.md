# ADR-0038 — Local autonomous research-training supervisor and validation calibration

- **Status:** Accepted for research-platform implementation; real-cohort execution remains gated by site governance and dataset admission.
- **Date:** 2026-12-22
- **Decision owners:** OncoPrecision architecture
- **Scope:** Local retrospective mammography research only.

## Context

The repository already contains distinct canonical components for dataset governance, AIME/DICOM admission, patient-grouped partitions, density CNN training, unsupervised FCM, detection, U-Net mask training, bounded storage and the Experiment Registry. Their individual commands do not yet provide one recoverable local process that checks admission, schedules work, calibrates a supervised classifier, records retries and resumes safely.

The earlier local-run command automates intake and independent verification. It is not a general model-training supervisor.

## Decision

Implement one local supervisor above the existing task-specific trainers and registries. Do not create parallel DICOM readers, dataset catalogs, caches, model trainers or Experiment Registries.

The supervisor shall:

1. Read a strict configuration that contains explicit local source, governance, state and output paths.
2. Require an ACCEPTED DatasetRecord and externally reviewed rights/license, local-authorization, privacy/de-identification and task-label-semantics evidence before Mammo-MX pixel audit.
3. Run the canonical full-source audit and fail closed for partial archive coverage, metadata/DICOM mismatch, invalid patient linkage or non-training-eligible source status.
4. Create or validate patient-grouped partitions before model dispatch. The partition algorithm, seed and source-manifest hash are recorded.
5. Dispatch only a task ID in the allowlisted compatibility and training-adapter registries.
6. Use the existing D1-D4 CNN for reader-density agreement; the density labels are not converted to pixel tissue masks or pathology labels.
7. Select checkpoints on one patient-disjoint validation subset and fit scalar temperature scaling on a separate patient-disjoint validation calibration holdout. The sealed test remains unread until both checkpoint and calibrator are frozen; it is evaluated once.
8. Persist checkpoints, calibration, metrics and run manifests outside Git and outside the original source tree.
9. Record local campaigns in SQLite with a content fingerprint, bounded retries, expiring ownership leases, lease renewal and a hash-chained event history.
10. Report a calibrated density artifact only as a research candidate pending canonical Experiment Registry verification and independent scientific review.
11. Keep clinical deployment and model promotion blocked. Malignancy/pathology remains blocked by its task/dataset compatibility and reference-linkage policy.

The supervisor is a control plane for the existing pathway engines. It is not a replacement for the append-only Experiment Registry, immutable experiment bundle, signed execution attestation or result verification. The local campaign ledger tracks scheduling and recovery only.

## Calibration rationale

A calibration sample reused for checkpoint selection can give optimistic calibration estimates. The frozen validation patients are therefore divided deterministically into two patient-disjoint subsets:

- validation model-selection subset: checkpoint/early-stopping/learning-rate selection;
- validation calibration holdout: temperature fitting only.

If the calibration holdout fails minimum patient/image support, class coverage or provenance checks, the identity transform is retained and the result is not promotable. The sealed test is never used to fit a temperature, select a checkpoint or tune a threshold.

## Synthetic verification

CI generates deterministic synthetic mammography-shaped Part 10 DICOM files and exercises the canonical reader, patient-grouped split, density model, calibration holdout, sealed-test receipt, artifact hashes and run manifest on CPU. The synthetic run is marked SYNTHETIC_SOFTWARE_VALIDATION_ONLY and clinical_validation=false.

Synthetic data proves software control-flow and integration only. It cannot establish DICOM vendor interoperability, de-identification, source-label validity, scanner performance, clinical accuracy, calibration transfer or external generalization.

## Local deployment

The supervisor has a Windows Task Scheduler installer and a Linux systemd service template. It uses a protected local environment variable for the identity key; the key is not an argument or tracked configuration value. Input DICOM, local state, model artifacts and logs stay on institution-controlled storage. No remote dataset retrieval or cloud training is used by this supervisor.

## Consequences and open gaps

- Real Mammo-MX training remains blocked until the complete source archive, accepted DatasetRecord, external governance evidence and a frozen protocol exist locally.
- The supervisor's local SQLite event chain is hash-linked but is not WORM storage or a remote transparency log.
- Identity-key custody is environment-variable based; a dedicated OS/hardware-backed secret-manager adapter remains future work.
- The density pathway is the first calibrated supervised adapter. Calibration for detection and segmentation is not claimed by this ADR.
- Automated candidate promotion into clinical service is deliberately out of scope.
