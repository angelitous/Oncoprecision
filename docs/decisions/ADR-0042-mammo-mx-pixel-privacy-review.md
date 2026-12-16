# ADR-0042 — Mammo-MX B0 local pixel privacy review

**Status:** Proposed implementation on `audit/aime-b0-evidence-20261215-160647`
**Date:** 2026-12-15
**Scope:** Local-only human visual privacy screening for the 20-instance Mammo-MX B0 pilot.

## Context

The v1/v2 B0 header audits found non-empty identity-bearing attributes, nested PatientID/IssuerOfPatientID fields, private attributes, and two invalid optional InstanceCreatorUID values. A metadata-only transform cannot determine whether text or other identifying content is burned into compressed mammography PixelData. The B0 source uses JPEG Lossless SV1 Transfer Syntax (`1.2.840.10008.1.2.4.70`).

## Decision

Add `scripts/create_mammo_mx_pixel_privacy_review.py` to create an offline HTML gallery from the locally derived B0 DICOM copies. The gallery creates two grayscale display mappings per image (percentile auto contrast and stored code-value range) and a local checklist for burned-in text, direct identifiers, other identifying information, and the possibility that a proposed redaction could impair breast tissue or clinical content.

Add the `pixel-review` optional dependency group with `python-gdcm>=3.2.6,<3.3`. GDCM is used only as an optional pydicom decoder plugin for JPEG Lossless SV1. It is not part of the base installation or inference runtime. The Windows secure-derivation runner installs this extra only when the decoder is not available.

The review HTML and PNG previews, reviewer identity, authorization reference, per-image decisions and notes remain local under LocalAppData. The browser page has no remote dependencies or network calls. Its exported review JSON is validated against the local derived-image manifest. A separate aggregate-only summary may be published to GitHub; no PNG, DICOM, reviewer identity, free-text note, raw identifier, or per-image decision is uploaded.

## Safety constraints

- This gallery is a privacy screen, not a diagnostic viewer and not an automated de-identification tool.
- The gallery decodes PixelData only from derived copies. The derivation itself preserves the raw compressed PixelData payload bytes and verifies their hashes against the source.
- No automatic masking or inpainting is performed. A proposed redaction requires an independently reviewed ROI and proof that breast tissue and clinically relevant content are not obscured.
- A human checklist completion is not, by itself, DICOM PS3.15 conformance, a legal/ethics determination, patient linkage, research-use authorization, training approval, or clinical authorization.
- `PatientIdentityRemoved=NO` remains unchanged until a separately validated confidentiality profile and all required pixel/metadata review steps are completed. The current workflow does not claim the Clean Pixel Data Option or complete de-identification.

## Consequences

The 20 B0 derived images can be inspected offline without moving image data into GitHub. The initial automated run ends with `PENDING_HUMAN_REVIEW`; it does not make the cohort training-eligible. A human reviewer must inspect every image at full resolution and provide a reviewer/authorization attestation. Any positive or uncertain finding requires a separately reviewed remediation path.

## References

- pydicom 3.0.2 pixel decoder table: https://pydicom.github.io/pydicom/stable/guides/plugin_table.html
- Python-GDCM 3.2.6 package metadata and Apache-2.0 license: https://pypi.org/project/python-gdcm/3.2.6/
- DICOM PS3.15 Clean Pixel Data Option (human intervention/approval may be required): https://dicom.nema.org/Medical/dicom/current/output/html/part15.html#sect_E.3.1

## Validation

Unit tests cover grayscale conversion, MONOCHROME1 inversion, PNG generation, offline gallery HTML, pseudonymous image IDs, and aggregate-only review validation. Local execution against the JPEG Lossless SV1 B0 derivative and human inspection remain pending.
