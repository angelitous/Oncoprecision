# Source retrieval and audit policy

## Purpose

The Research OS separates source identity, reviewed content, license/DUA terms and authority to use patient data. A public URL/DOI does not prove clinical truth, license sufficiency or local permission.

## Current source audit

The machine-readable ledger docs/research/registry/source_audit_registry.json links each external source to an evidence ID. Records include canonical reference/identifier, version/date, publisher domain, review depth, retrieval state, rights status, claim scope and limitations.

Seed entries are marked BROWSER_REVIEWED_NO_RAW_HASH with null content digest because exact publisher response bytes were not fetched and preserved. This avoids inventing a byte hash. The bounded retriever can calculate an exact response hash for future metadata pages, but does not retain the page body.

## Dataset-specific interpretation

- Mammo-MX: Zenodo metadata lists CC BY 4.0 and DICOM/BI-RADS/density labels. This is not local institutional authorization or pixel-privacy clearance. The 2026 evaluation paper describes biopsy only for a subset of high-risk cases; non-biopsied lower-risk cases cannot be treated as pathology-negative.
- VinDr-Mammo: reader double-read/arbitrated boxes support localization research under its credentialed DUA. PhysioNet terms prohibit re-identification and sharing access; the paper states pathology ground truth is absent. Missing annotations are not automatically known negatives.
- CBIS-DDSM: useful only as a secondary legacy benchmark after case-level license/annotation audit; digitized film differs from native FFDM.
- Physics standards: DICOM defines image-object semantics; IAEA HHS No. 47 describes advisory conventional mammography QC methods; IEC 62220-1-2 describes a mammography detector DQE method; JCGM addresses uncertainty propagation. References do not prove physical accuracy of this software.

## Controlled metadata retrieval

    oncoprecision research retrieve-source --url https://pubmed.ncbi.nlm.nih.gov/42813998/ --output-json .oncoprecision/source-metadata.json

The command requires HTTPS and a publisher-domain allowlist, checks redirect targets, limits response to 2 MiB and accepts only HTML/JSON/XML/text metadata. It refuses PDFs, DICOM, images and bulk dataset content. It records the exact fetched response SHA-256 but does not retain the body. Retrieval is not full-text or dataset ingestion.

A human reviewer must reconcile canonical identifier, source claim/scope, version/date, rights state, review depth and limitations into the registries. Retrieval never self-certifies evidence or automatically admits data.
