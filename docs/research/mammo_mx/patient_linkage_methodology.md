# Mammo-MX B0 patient-linkage methodology

## Purpose and release boundary

This procedure evaluates whether DICOM patient identifiers provide deterministic
cross-study linkage candidates for the subject of each mammography instance. It
does not infer patient identity from image similarity, demographics, study
metadata, or arbitrary nested PatientID attributes.

The analysis is local-only. Raw Patient ID values, issuer strings, universal
entity identifiers, Study Instance UIDs, and HMAC candidate tokens are never
written to the aggregate report. HMAC key material and the source DICOM files
remain outside Git.

Patient linkage remains `UNRESOLVED_NOT_INFERRED`; patient-level splitting,
training eligibility, and clinical use remain blocked regardless of candidate
counts.

## DICOM semantics used

DICOM PS3.3 C.2.2 defines **Other Patient IDs Sequence (0010,1002)** as a
sequence of identification numbers or codes used to identify the Patient. Each
item contains a Patient ID (0010,0020), the Issuer of Patient ID Macro, and
Type of Patient ID (0010,0022). The standard says this sequence replaced the
retired Other Patient IDs (0010,1000), which did not specify an issuer for each
identifier.

The Issuer of Patient ID Macro identifies the assigning authority (system,
organization, agency, or department). Its qualifiers can specify or qualify
the issuer or scope the Patient ID. The Universal Entity ID and Universal
Entity ID Type form a pair; a Universal Entity ID without its type is treated
as malformed by this audit. Type of Patient ID is restricted to TEXT, RFID, or
BARCODE.

Assigning Facility Sequence is recorded as an observed qualifier, but it is
not included in the candidate key: DICOM describes it as the place where the
identifier was first assigned and explicitly says it is historical information,
not an inherent part of the identifier.

**Referenced Patient Sequence (0008,1120)** provides a reference to a Patient.
Its PatientID value is not assumed to identify the subject of the current
mammography instance and is therefore excluded from current-subject linkage.

Normative references (DICOM PS3.3, current edition, accessed 2026-12-16):

- Patient Identification Module, C.2.2:
  https://dicom.nema.org/MEDICAL/DICOM/current/output/chtml/part03/sect_C.2.2.html
- Patient Module and Referenced Patient Sequence, C.7.1:
  https://dicom.nema.org/MEDICAL/DICOM/current/output/chtml/part03/sect_c.7.html
- Issuer of Patient ID Macro, 10.15:
  https://dicom.nema.org/MEDICAL/DICOM/current/output/chtml/part03/sect_10.15.html
- HL7v2 Hierarchic Designator Macro and Universal Entity ID Type values, 10.14:
  https://dicom.nema.org/MEDICAL/DICOM/current/output/chtml/part03/sect_10.14.html

## Candidate key and safeguards

Version 2 evaluates the root Patient ID and direct items of Other Patient IDs
Sequence. The local HMAC candidate key includes:

- exact Patient ID value;
- exact Issuer of Patient ID value, when present;
- Type of Patient ID, when present;
- Universal Entity ID and its type, when present;
- Identifier Type Code and the coded assigning-jurisdiction / assigning-agency
  qualifiers, when present.

The candidate key uses exact values. It does not normalize issuer aliases or
merge identifiers from different authorities. This intentionally favors
avoiding false-positive links over maximizing recall. If issuer scope is absent
or malformed, the item receives a file-and-item-scoped HMAC token and cannot
match another file.

Cross-study recurrence is counted only when the same exact HMAC candidate
occurs under more than one non-empty Study Instance UID. A missing Study
Instance UID never counts as evidence of a distinct study. Referenced Patient
Sequence and other arbitrary nested PatientID values are counted as context
only and cannot generate subject-linkage candidates.

A matching candidate is **not** a confirmed patient identity. It requires
validation of assigning-authority semantics, source-system behavior, and
governance before any patient grouping. No exact match is also not proof that
two studies belong to different patients; identifiers can be absent, changed,
or issued in different domains.

## Pilot baseline before the v2 re-run

The previously published B0 derivation report recorded:

- 20 source instances and 8 Study Instance UID groups;
- 0 root PatientID values;
- 20 nested PatientID values under sequence path 0010,1002;
- direct issuer present in all 20 nested items;
- 8 distinct HMAC candidates under the original direct-issuer-plus-ID key;
- 0 candidates observed across multiple studies;
- maximum of 1 study per candidate.

That report labelled the sequence context unverified and did not report
TypeOfPatientID or IssuerOfPatientIDQualifiersSequence coverage. The v2 code
corrects the sequence semantics and expands the issuer-scope key. The v2
results must be regenerated from the local source DICOM before replacing this
baseline with a final finding.

## Decision policy

Until a source-backed v2 report and independent governance review are complete:

- `patient_linkage` remains `UNRESOLVED_NOT_INFERRED`;
- `patient_level_splits` remains `BLOCKED`;
- no patient-level pseudonym or patient grouping is generated;
- no training or clinical-use authorization is implied.

The successful visual privacy screen is a separate control and does not resolve
patient linkage or governance.
