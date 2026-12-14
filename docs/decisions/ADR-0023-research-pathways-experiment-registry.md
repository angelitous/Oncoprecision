# ADR-0023 — Evidence-linked pathways, audited sources and immutable experiments

- Status: Accepted for MVP 0.1 P0
- Date: 2026-12-12
- Scope: Research pathways, source audit, protocol freezes and experiment execution

## Context

The first P0 slice validated one governance pathway but not the remaining scientific endpoints, source audit or complete experiment/run ledger. The five domains have different measurands, reference standards and experimental units. A shared untyped “ground truth” or common metric would conflate segmentation, reader agreement, lesion localization, histopathology and physical metrology.

Source review shows asymmetric dataset evidence: Mammo-MX has a CC BY 4.0 record and reader BI-RADS/density labels, while its 2026 paper documents biopsies only for a subset of high-risk cases. VinDr-Mammo supplies radiologist localization but requires a credentialed PhysioNet DUA and lacks pathology-confirmed ground truth. CBIS-DDSM is digitized film and differs from native FFDM. A license field does not prove local institutional authorization or pixel privacy.

## Decisions

1. Keep five independent pathway/protocol records with task-specific references. Malignancy remains BLOCKED until lesion-to-specimen linkage exists.
2. Add source evidence and audit registries with canonical URLs/DOIs, version/date, review depth, rights/DUA, claim scope and limitations. Browser-reviewed seed records have null raw byte hashes.
3. Add bounded metadata retrieval only: allowlisted HTTPS, checked redirects, 2 MiB cap, metadata text types; never download PDF, DICOM, image or dataset payloads. Human curation remains mandatory.
4. Freeze protocols by creating a new immutable snapshot/receipt; never modify the DRAFT. PREREGISTERED requires an external registration reference.
5. Require manifests to bind frozen protocol, dataset/split audit, preprocessing/config, code commit/tree, environment/seeds/endpoints/reference/statistical plan.
6. Store local run events in append-only SQLite with previous-hash links. Changing the primary endpoint requires a new protocol/experiment.
7. SQLite triggers/hash chains are tamper-evident, not WORM or signed.

## Consequences

The Research OS can validate document contracts and repository traceability from source through protocol to run. It cannot authenticate institutional approvals, prove reference quality, reproduce results without data/measurements, provide trusted signatures or establish physical/clinical validity.
