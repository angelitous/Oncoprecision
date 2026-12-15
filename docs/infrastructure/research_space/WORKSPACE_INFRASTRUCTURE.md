# OncoPrecision Research Space — Infrastructure Specification

**Status:** SPECIFIED ONLY — no facility has been surveyed, fitted out, commissioned or accepted.  
**Scope:** research computing, controlled data handling, image review and a separate pathway for phantom/equipment QA.  
**Safety boundary:** this is not an architectural, electrical, HVAC, shielding, radiation-protection or medical-device installation design.

## 1. Facility model

Treat the research space as an operational environment for retrospective research and software development. It is not a mammography clinic, PACS production site, radiology reporting room or clinical diagnostic service.

Separate five functional zones:

1. **Governance and intake:** controlled receipt of approved source manifests, dataset records, evidence references and task eligibility. Direct identifiers, crosswalk keys, DUA originals and identity-vault material remain outside the code repository and under institutional custodianship.
2. **Secure compute:** workstation(s) for DICOM parsing, CPU/GPU experimentation, model development and reproducible execution. Use named accounts, least privilege, encrypted system disks, screen lock, controlled removable media and session/audit records.
3. **Restricted data and artifact storage:** encrypted, access-controlled storage for approved source images, derived images, masks, feature arrays, model checkpoints and result artifacts. Keep data, experiment metadata and identity crosswalks in separately permissioned stores. Git contains source code and non-identifying contracts only.
4. **Review and research reporting:** workstation/display area for reviewing source/derived representations, overlays, annotations, QC, uncertainty, evaluation and provenance. Every view must retain research-only status and must not imply clinical interpretation.
5. **Physical QA / phantom work:** a separately authorized medical-physics or imaging-facility environment. Phantom exposures, dosimetry and equipment measurements must occur only at an appropriately licensed facility under qualified medical-physics and radiation-safety oversight. This is not performed in the general computing room.

## 2. Building services and room prerequisites

These are requirements to verify during a site survey, not assumed properties of any existing room:

- **Electrical:** grounded distribution, documented circuit capacity, surge protection and appropriately rated UPS for orderly workstation/storage shutdown. Dedicated circuits and load calculations must be designed by a qualified electrical professional.
- **Thermal/environmental:** HVAC capacity matched to measured heat load, vendor operating limits, dust control and monitored temperature/humidity where required by equipment warranties.
- **Network:** separate VLANs or equivalent trust zones for research workstations, storage, administration and guest access; firewall-deny-by-default; MFA for administrative access; outbound transfer allowlists; no default route from protected image storage to public file-sharing services.
- **Physical security:** controlled entry, lockable racks/cabinets, visitor log, privacy screens where needed, cable protection and secure destruction procedures for failed media.
- **Fire and emergency:** building-approved fire detection/suppression, unobstructed egress, emergency contacts and documented response procedures; do not improvise fire suppression around energized electronics.
- **Continuity:** encrypted backups, versioned recovery manifests, restore testing, UPS-supported shutdown and a written recovery objective approved by the institution. A second copy is not a backup until restoration has been tested.

## 3. Compute and storage topology

| Layer | Function | Minimum control |
|---|---|---|
| Research workstation | DICOM review, CPU/GPU development, tests | Full-disk encryption, least privilege, clean environment, reproducible dependencies |
| Local object store | Immutable DICOM/arrays/masks/checkpoints | Content-addressed keys, SHA-256 verification, bounded cache, explicit retention |
| Metadata repository | Dataset/task/experiment records | Schema versioning, audit trail, backup and restore |
| Experiment Registry | Frozen protocol, run lifecycle, provenance, results | Existing canonical registry only; append-only verification lifecycle |
| Identity vault | Approved patient linkage and HMAC/key custody | Separate institutional trust boundary; never Git or shared project folders |
| External archive connector | Future PACS/DICOMweb retrieval | Not connected until written authorization, network review and acceptance |

Current OncoPrecision storage adapters remain local-only. This specification does not authorize PostgreSQL, cloud object storage, PACS/DICOMweb, FHIR, identity-vault or remote MLflow connections.


### 3.1 Dataset-size-independent storage and capacity

OncoPrecision does not require a permanent local mirror of every source DICOM. The authorized source provider remains authoritative; the local machine keeps a governed pointer catalog and retrieves requested images into a configurable, hard-capped raw-image cache. The example worker configuration uses **2.0 GB** as an illustrative cache ceiling, not a universal capacity recommendation.

A hypothetical **50.7 GB** raw source collection compared with a **2 GB** cache represents approximately **96.1% less local raw-image storage** than keeping a complete raw mirror. This is a calculation for raw source copies only, not a measured OncoPrecision result or a claim about total application storage.

Keep separate logical storage domains for the raw-image cache; reference/catalog/governance metadata; reusable features/annotations; durable run artifacts and metrics; and selected checkpoints/model weights. The cache has a hard limit and LRU eviction with active leases. The worker defaults to `RETAIN_UNTIL_PRESSURE` so recent source images can be reused across passes when they fit; `EVICT_AFTER_USE` remains available for explicit low-retention workloads. Disk-pressure cleanup may evict only unleased raw-cache copies.

The local artifact archive stores selected checkpoints and reusable features as immutable SHA-256 objects with experiment/run binding. This archive is separate from the raw cache and must not be deleted by cache cleanup. The `storage-report` CLI measures configured paths separately, including optional local source originals, feature cache, software/logs and backup roots; it does not estimate unconfigured volumes or the whole machine. For Mammo-MX, the current cohort runner reads from a governed local data_root, and its cache is an additional working copy rather than a replacement for the originals.

The trade-off is explicit: smaller local raw-image storage may increase network traffic, re-fetches and training wall time when the active working set exceeds the cache. Record cache hits/misses, provider bytes downloaded, evictions and epoch time before scaling. No physical storage capacity, procurement, backup target or facility readiness is inferred before an actual site survey and workload measurement.

## 4. Safety and governance gates

- No patient dataset is copied to the space until rights, institutional authorization, task eligibility, privacy/de-identification evidence and local access scope are documented.
- No patient identifiers, original DICOM UIDs, identity crosswalks, secrets, private keys, DUA files or model weights are committed to Git.
- No dataset or image is treated as a reference standard merely because it is present in storage.
- No phantom acquisition or ionizing-radiation source is operated without relevant facility authorization, approved protocol, equipment acceptance, dosimetry and responsible qualified personnel.
- No equipment disposition, IEC conformity or scanner acceptance is inferred from synthetic software tests or patient-image QC.
- No clinical use, diagnosis, triage or patient-care connection is permitted by this specification.

## 5. Roles and separation of duties

| Role | Responsibility |
|---|---|
| Principal investigator / study owner | Protocol, intended use, approvals and scope |
| Data steward / institutional custodian | Source rights, access, retention, secure transfer and identity-vault boundary |
| Imaging physicist | Phantom protocol, calibration evidence, measurement model and physical QA review |
| Radiation-safety responsible person | Facility authorization and radiation-protection controls |
| Platform administrator | Accounts, endpoint hardening, network segmentation, backups and audit |
| Research operator | Controlled intake, experiment execution and preservation of run evidence |

A person may hold multiple roles only where institutional policy permits; privacy review, approval of data use and physical QA sign-off must remain attributable to the actual authority.

## 6. Commissioning checklist

Do not mark the space operational until the responsible owner has evidence for:

- Site survey, room-use approval and measured dimensions/load.
- Electrical and HVAC design review against actual equipment nameplates.
- Network segmentation, MFA, endpoint encryption and access testing.
- Data-retention schedule, encryption-key custody, backup and successful restore test.
- Physical access, visitor log, incident handling and media-destruction process.
- Institutional authorization for each dataset and documented permitted use.
- Separate licensed-facility arrangements for phantom acquisition, calibration and radiation protection.
- Acceptance records signed by responsible institutional personnel.

## 7. Rollout sequence

**S0 — Existing-room inventory:** document available room, electrical circuits, network, workstation, storage, environmental limits and authorized uses. No procurement assumptions.

**S1 — Secure research workstation:** harden the existing computer, create isolated Python environments, encrypted local storage, access controls and reproducible test execution.

**S2 — Data and artifact controls:** implement local content-addressed storage, retention and restore tests; keep identity/key custody separate.

**S3 — Review and reporting:** validate image display, overlay provenance, path-free dossiers and audit records using synthetic fixtures first.

**S4 — Physical QA partnership:** use an authorized imaging/physics facility for phantom acquisition, calibration and independent measurement review. Do not install or operate an X-ray source in an ordinary office.

**S5 — Institutional integration:** any PACS/DICOMweb, identity-vault or external storage connection requires a separate threat model, written authorization, data-flow review and acceptance test.

## 8. Open site-specific inputs

The following remain deliberately unset until an actual site survey and inventory are supplied: room dimensions, occupancy, electrical capacity, HVAC capacity, network topology, equipment list, GPU/CPU power draw, storage capacity, backup RPO/RTO, retention duration, local regulations, licensed-facility partner and responsible signatories.

**Acceptance statement:** this document defines the required infrastructure boundary and commissioning sequence. It does not assert that a physical space exists or is ready.


### 3.2 Cohort-loader reuse boundary

The Mammo-MX patient-balanced cohort loader now supports retaining verified image copies through the bounded cache so subsequent feature/reporting passes can reuse them. This is an I/O optimization for the existing local Mammo-MX source volume; it does not turn that local-source pathway into remote cohort streaming. The VinDr selective provider retrieves requested DICOMs individually, but VinDr cohort training remains blocked until the required longitudinal patient identity/grouping evidence is verified.
