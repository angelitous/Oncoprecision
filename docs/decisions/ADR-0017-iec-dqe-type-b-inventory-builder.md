# ADR-0017 — Build the GUM budget from the reviewed Type B capture inventory

- Status: accepted for the research implementation slice
- Date: 2026-12-12
- Scope: pilot-stage GUM manifest assembly from schema-aligned capture evidence

## Context

The repeat-study capture kit includes a Type B source-family inventory, but those candidate rows must not become numerical uncertainty contributions merely because the source family exists. PDFs, standard uncertainties, sensitivity coefficients, degrees of freedom and dependence structure require explicit evidence and review. The Type A repeat-block result and its covariance/nominal component means must remain linked to the same study, axis, exposure and frequency point.

## Decision

1. Add a dedicated builder and CLI `build-iec-dqe-gum-budget-from-inventory`; do not change the GUM schema or the repeat-study manifest contract.
2. Include only `APPLICABLE` + `already_captured_in_type_a=NO` + `review_status=APPROVED` inventory rows.
3. Preserve `NOT_APPLICABLE` rows with a reviewer rationale and `APPLICABLE` + `already_captured_in_type_a=YES` rows as reviewed Type-A-only exclusions.
4. Block `UNASSESSED` rows, unknown dispositions, missing reviewers/evidence, invalid SHA-256 values, unknown PDFs, missing or zero sensitivity vectors, missing degrees of freedom, and duplicate dependence groups.
5. Require the Type B source standard uncertainty to represent a dimensionless relative source variable. Do not infer conversions from physical units; those transformations require an independently justified model before entry.
6. When certificate expanded uncertainty and coverage factor are entered, verify `u=U/k` within the declared numeric tolerance.
7. Bind the inventory, repeat-study manifest, capture sidecar, empirical Type A artifact and Fisher-z design plan with SHA-256. Load the Type A covariance and nominal means directly from the selected bin.
8. Never overwrite input evidence or existing GUM output/provenance artifacts.
9. Before JCGM 101 simulation, verify the GUM inventory-provenance sidecar against the exact GUM manifest, Type B CSV, empirical Type A output, Fisher-z plan, repeat-study manifest and pilot capture sidecar. Confirm Type B source IDs match exactly.
10. Re-interpret the reviewed Type B CSV during GUM analysis and compare the complete approved Type B records and exclusions against the GUM manifest, not only the source ID list.

## Consequences

The builder provides a controlled conversion from a reviewed inventory into strict GUM Type B source records and emits an inventory provenance sidecar. It does not verify certificate authenticity, prove source independence, validate the assigned PDFs or calculate sensitivity coefficients. The dependence assessment remains a reviewer-supplied evidence reference. The GUM analysis remains `PILOT_ONLY` with `REVIEW_REQUIRED` QC and is not physical validation, equipment acceptance, IEC conformity or clinical evidence.

The Monte Carlo CLI refuses to analyze a builder-generated budget without that sidecar and the original source files. A valid sidecar proves that the current files match the hashes recorded at assembly time, not who approved them or whether the source assumptions are physically true.
