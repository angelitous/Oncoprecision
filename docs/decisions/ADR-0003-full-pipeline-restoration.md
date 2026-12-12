# ADR-0003 — Restore the full phased pipeline as canonical architecture

- **Status:** Accepted.
- **Date:** 2026-12-11.
- **Decision owner:** Founder.

## Context
The clean reconstruction established reusable primitives but did not implement the full multi-phase pipeline developed conceptually earlier. The founder clarified that the intent is to integrate and rebuild the whole pipeline, not replace it with a narrower DICOM/ROI demo.

## Decisions
1. The canonical complete pipeline is docs/architecture/MASTER_PIPELINE_AND_PHASES.md.
2. Preserve prior module identities and responsibilities: AIME, ROI, BCQE, NVCE, MLLE and QC. Do not invent acronym expansions where only the functional scope is retained.
3. Integrate mammography-specific Physics-Aware Intelligence: Physical Knowledge, Scanner Characterization, Quantitative Self-Testing, Adaptive Image Characterization and validated physics-informed constraints/augmentation.
4. Keep anatomy/composition (ROI → BCQE → NVCE → MLLE) parallel to full-field lesion detection. ROI is not a hard gate that can discard lesion candidates.
5. Keep malignancy classification separate from radiological detection/localization and block it until valid lesion-linked histopathology is available.
6. QC Orchestrator is cross-cutting and supervises every stage through contracts/events/versioned rules; no unbounded retry loops.
7. Maintain honest implementation status: a documented module or primitive is not a complete engine.
8. Each module implementation updates source, tests, master map and docs/STATE.md in the same pull request.

## Consequences
The clean foundation is retained, not discarded. The target is broader than the initial research demo and will be delivered phase by phase. The active branch does not yet contain complete AIME, BCQE, NVCE, MLLE, Physics-Aware QA, ROI, Detection or Malignancy models. Research and clinical claims remain gated by reference quality, independent validation and applicable regulation.
