# Dataset Contract — OncoPrecision

**ID:** ONCOPRECISION-DATASET · **Version:** 1.0 · **Owner:** Block 01  
**Schema:** `schemas/contracts/v1/dataset.schema.json` · **Status:** reference specification

## Purpose

Describe one versioned source collection assessed or admitted for a defined research scope. The record carries source identity, access/rights, governance, privacy and patient-linkage policy, inventory, annotation sets and task-specific eligibility. It is not merely a download manifest and does not prove files exist locally.

## Identity and versioning

Required identity: stable `dataset_id`, exact `dataset_version`, publisher/title/release, citation or controlled access reference, content-manifest SHA-256, counts and timestamps. A new upstream release, local cohort snapshot, annotation version or rights scope creates a new version/superseding record. Never overwrite an admitted snapshot.

## Access, rights and governance

Rights status is `UNKNOWN`, `REQUIRES_REVIEW`, `AUTHORIZED`, `RESTRICTED` or `PROHIBITED`. Capture access model, license ID/version/reference, permitted uses, restrictions, redistribution terms, DUA/credential requirement and immutable evidence references.

Governance separately records local authorization, ethics approval/waiver, consent/waiver, privacy/de-identification review, permitted environments/users/purposes and evidence references. `AUTHORIZED` covers only the documented scope. A license URL or public download alone does not prove permission for a particular experiment. Missing, expired, contradictory or unknown evidence blocks execution.

Never commit DUA/consent documents, PHI, secrets, HMAC keys, salts or re-identification maps. Keep sensitive evidence in controlled storage; portable records retain approved references and hashes only.

## Patient identity and grouping

Declare grouping unit, pseudonymization scheme, key version, linkage status and uniqueness scope. Use the approved identity service (e.g. keyed HMAC) for stable pseudonymous patient keys. Never serialize raw identifiers or the key material.

For patient-image research, `PATIENT` is the default split unit. If the source only supplies study/exam IDs and longitudinal patient identity cannot be verified, do not silently use study ID as patient ID. Block patient-independent evaluation or narrow the claim under an approved frozen protocol.

## Inventory and annotation sets

Inventory binds an immutable source manifest by hash and records expected/observed counts, modality and representation scope. Item references are opaque IDs/hashes, not local filenames or absolute paths.

Each annotation set is versioned independently and declares task scope, annotation type, reference-standard ID, source/reader provenance, adjudication state, coordinate semantics, negative/unknown semantics, manifest hash and evidence.

For a spatial class, each image is `POSITIVE`, `KNOWN_NEGATIVE` or `UNKNOWN`. Missing rows/boxes are `UNKNOWN` unless the source protocol proves the case was reviewed as a negative. Categories, boxes, contours, pixel masks and pathology links are distinct evidence objects even when they reference the same image.

## Task-specific eligibility

Each eligibility decision binds exact dataset ID/version to task ID/version and the compatibility-registry version. Allowed decisions: `ELIGIBLE`, `POTENTIAL_AFTER_AUDIT`, `BLOCKED`, `NOT_ASSESSED`. Include evidence, reference-standard identity and blockers.

The authoritative matrix is `docs/research/registry/task_dataset_compatibility.json`; this contract does not duplicate it. Examples:
- Mammo-MX D1–D4 may support reader-density agreement after admission; not tissue masks, spatial localization or pathology.
- VinDr-Mammo reader spatial annotations may support localization under credentialed access/DUA and patient-linkage gates; not histopathology.
- CBIS-DDSM and INbreast remain candidates until source, rights, annotation, linkage and coordinate audits pass.
- Whole-breast/pectoral and supervised tissue segmentation require appropriate expert-adjudicated masks.
- Phantom/repeat-block data support physical QA, not patient classifier training.

A dataset eligible for one task is not automatically eligible for another.

## Admission lifecycle

Record status: `DRAFT`, `UNDER_REVIEW`, `ACCEPTED`, `BLOCKED` or `SUPERSEDED`. `ACCEPTED` requires verified source manifest, scope-specific rights/governance, privacy review, identity/grouping decision, annotation inventory and compatibility assessment for intended tasks. Source acceptance does not mean every task is eligible, data are downloaded or science validated.

## Example

~~~json
{
  "schema_version": "1.0",
  "contract_type": "DATASET",
  "dataset_id": "example-mammo-cohort",
  "dataset_version": "1.0.0",
  "source": {"publisher": "Source owner", "title": "2D mammography cohort", "release": "1.0", "citation": "controlled source reference"},
  "access": {"access_model": "INSTITUTIONAL", "rights_status": "REQUIRES_REVIEW", "license_id": "UNKNOWN", "permitted_use_scope": ["RETROSPECTIVE_RESEARCH"], "redistribution": "NOT_PERMITTED_UNLESS_AUTHORIZED", "dua_required": true, "evidence_refs": []},
  "governance": {"local_authorization_status": "REQUIRES_REVIEW", "ethics_status": "REQUIRES_REVIEW", "consent_status": "REQUIRES_REVIEW", "privacy_review_status": "REQUIRES_REVIEW", "deidentification_status": "NOT_ASSESSED", "permitted_environments": ["CONTROLLED_LOCAL"], "evidence_refs": []},
  "identity": {"grouping_unit": "PATIENT", "pseudonymization_scheme": "HMAC_SHA256", "key_version": "managed-outside-repository", "linkage_status": "UNVERIFIED", "uniqueness_scope": "SOURCE_DATASET_VERSION"},
  "inventory": {"manifest_ref": "opaque-inventory-ref", "manifest_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "expected_asset_count": 0, "observed_asset_count": 0, "modality_scope": ["MG"], "representation_scope": ["2D_FFDM"]},
  "annotation_sets": [], "task_eligibility": [], "record_status": "UNDER_REVIEW",
  "created_at": "2026-12-14T00:00:00Z", "updated_at": "2026-12-14T00:00:00Z"
}
~~~

The example is deliberately not admitted: rights, governance and linkage remain unresolved.

## Acceptance tests

Reject unverified rights/DUA, raw identifiers/secrets, study-as-patient substitution without proof, missing annotation coerced to negative, eligibility reused across task/data versions, changed source bytes under a registered hash and local paths used as portable IDs. Preserve blocked records and sanitized reason codes.
