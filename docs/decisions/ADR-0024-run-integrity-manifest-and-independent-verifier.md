# ADR-0024 — Run-integrity sidecar and independent verifier

- **Status:** Accepted for MVP-0A.1 implementation
- **Date:** 2026-12-13
- **Context:** The existing intake pipeline already persists a dataset manifest, governance/validation reports, a pixel-representation manifest, scanner registry, study dossiers, research output and a final intake report. It has producer-side hashes, but no independent process reopening the persisted bundle. Secondary JSON/NPY artifacts are not all anchored by one run inventory.
- **Decision:** Preserve the existing intake/pipeline as the only processing route and add a post-run `intake verify-run` command that reads persisted files only. A new `run_integrity_manifest.json` records canonical JSON digests and exact NPY file-byte digests. Dataset, dossier and report hashes are recomputed using their existing producer conventions. Pixel arrays are reopened with `allow_pickle=False` and checked by dtype, shape and the existing array digest algorithm.
- **Hash graph:** The sidecar stores a canonical digest of the report's base payload, not its final self-hash. The final `intake_report.json` references the sidecar digest and then computes its own report hash. This avoids circular dependencies. The sidecar does not hash itself; the report inventory lists it. The final report remains written last.
- **Timestamp policy:** JSON sidecar digests remove nested `created_utc` and `generated_utc` fields before canonical hashing. This avoids run-to-run hash drift from creation timestamps while keeping substantive JSON structure covered. NPY artifacts retain exact file-byte hashing.
- **Alternatives rejected:**
  1. Hash every JSON file byte-for-byte: rejected because timestamps in existing persisted dossiers and reports would make equivalent runs produce different sidecar/report hashes.
  2. Exclude the final report completely from the sidecar: rejected because the report's core payload would lack an independent anchor.
  3. Introduce a second processing or persistence subsystem: rejected because it duplicates existing pipeline responsibilities and increases divergence risk.
  4. Add signed receipts or WORM storage now: deferred because key custody, trusted timestamping and an external trust boundary require separate governance and deployment decisions.
- **Consequences:** Existing `intake` flags and processing stages remain intact. Newly generated runs gain a sidecar and independent verifier. Legacy runs without a sidecar are inspectable with a warning. Optional `--source-dir` adds a content-inventory comparison without reprocessing DICOM.
- **Security limitation:** SHA-256 hashes are unkeyed and the run directory is mutable. An actor able to rewrite every artifact can recompute all internal hashes. The result is integrity consistency evidence, not authenticity, chain-of-custody attestation, anonymization evidence or a WORM guarantee.
- **Validation boundary:** Only synthetic software tests are included. No real patient data, dataset download, PACS/DICOMweb integration, model training, equipment acceptance or clinical claim is part of this decision.
