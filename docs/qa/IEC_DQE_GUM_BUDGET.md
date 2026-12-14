# IEC DQE GUM / JCGM 101 uncertainty budget

**Status:** research implementation, schema version 1.0  
**Scope:** one prespecified axial DQE point: exposure multiplier × direction × frequency  
**Use:** research only; not equipment acceptance, regulatory conformity or clinical interpretation.

## 1. Objective and normative basis

This layer combines the paired repeat-block Type A covariance with explicit fixed Type B probability models. It reports (a) first-order GUM propagation using the relative covariance matrix and (b) a JCGM 101 Monte Carlo propagation through the exact nonlinear DQE equation:

\[
DQE = \frac{MTF^2\,SNR_{in}^{2}\,K_{AD}}{NPS_{out}},
\qquad
g_{\log}=(2,1,1,-1).
\]

The implementation records JCGM 100:2008, JCGM 101:2008 and JCGM 100:2008/Amd.1:2026. The 2026 amendment adds a note to §4.1.4 that calls for Monte Carlo propagation under JCGM 101 or higher-order Taylor terms when model nonlinearity is significant. Monte Carlo is compared with, not silently substituted for, first-order propagation.

## 2. Type A input

The manifest takes one 4×4 relative covariance matrix in the ordered components MTF, SNR_IN_SQUARED, K_AD, NPS_OUT. It must be symmetric, finite and positive semidefinite. Record the covariance artifact reference, its SHA-256 and the independent-block count from the empirical repeat-study result.

The statistic being evaluated must be explicit:

- SINGLE_BLOCK: use the repeat-block covariance as supplied.
- MEAN_OF_INDEPENDENT_BLOCKS: divide the repeat-block covariance by the number of independent blocks, corresponding to the covariance of the mean under independent, identically distributed blocks.

The current Monte Carlo input PDF is multivariate normal with this covariance. It does not resample empirical block tails or propagate uncertainty in the estimated covariance matrix itself. A larger future extension should carry paired block-level residual vectors from the same physical blocks into the GUM budget.

## 3. Type B source records

Each Type B source requires a unique ID, category, source-document/evidence reference, standard uncertainty, probability distribution, four relative influence coefficients and degrees of freedom.

Supported zero-centred distributions are:

- NORMAL: standard deviation equals the supplied standard uncertainty.
- RECTANGULAR: support is ±√3 times the standard uncertainty.
- TRIANGULAR: symmetric triangular support is ±√6 times the standard uncertainty, with mode zero.
- U_SHAPED: arcsine PDF with support ±√2 times the standard uncertainty.

The source quantity is dimensionless. For source q_j, its first-order relative effect is represented as:

\[
\frac{\Delta X}{X}
=
(a_{MTF},a_{SNR^2},a_{KAD},a_{NPS})q_j.
\]

The standard uncertainty is the standard deviation of q_j; coefficients are dimensionless relative sensitivities. Example: a common dosimeter scale uncertainty can affect K_AD with coefficients (0,0,1,0). If one calibration source jointly affects MTF and NPS, represent it as one source record with both coefficients non-zero; this preserves the shared-source covariance. Version 1 assumes different Type B source records are mutually independent. It rejects an unmodelled cross-source correlation rather than assuming independence silently.

Supply standard uncertainty, not expanded uncertainty. When deriving it from a certificate, document the stated expanded uncertainty, coverage factor, conversion and certificate reference in evaluation_note. degrees_of_freedom: null explicitly treats the source as having infinite degrees of freedom; this must be justified by the source evaluation, not inferred by the software.

The Type A/Type B independence declaration must also be justified. If a source is not fixed across repeat blocks, it may already contribute to Type A covariance. Do not add the same physical effect again as Type B; investigate and separate the variance components before analysis.

The manifest must include a dependence-assessment evidence reference supporting both the Type A/Type B independence declaration and the inter-source Type B independence declaration. A boolean without the assessment reference is not accepted. The assessment should document which sources are common, which vary by repeat block, and how possible shared effects were handled.

## 4. First-order GUM calculation

Let C_A be the Type A relative covariance (divided by n only for a mean-of-blocks result). Each independent Type B source contributes:

\[
C_{B,j}=u(q_j)^2 a_j a_j^T,
\qquad C=C_A+\sum_j C_{B,j}.
\]

Then:

\[
u_{c,rel}^2=g_{\log}^T C g_{\log},
\qquad
u_c(DQE)=DQE\,u_{c,rel}.
\]

Welch–Satterthwaite effective degrees of freedom are calculated from the output variance contributions and their declared degrees of freedom. The expanded uncertainty uses a Student-t coverage factor when effective degrees of freedom are finite, and the normal quantile when they are infinite. The GUM interval is symmetric around the nominal DQE estimate.

## 5. JCGM 101 Monte Carlo calculation

Each draw combines a multivariate-normal Type A input perturbation with independently sampled Type B source variables. The source influence model applies additive relative perturbations to the four positive DQE inputs; the nonlinear DQE product/quotient is then evaluated exactly for every draw.

The method reports mean, median, Monte Carlo standard uncertainty and an equal-tail coverage interval for the declared probability. It also reports a two-half-batch numerical stability diagnostic, mean Monte Carlo standard error and the relative difference between first-order and Monte Carlo standard uncertainties.

A draw that makes any DQE input non-positive causes abstention. Invalid draws are never removed or clipped. If the first-order comparison tolerance is absent, the software leaves the comparison unassessed. The two-half diagnostic is a practical numerical check, not a formal proof of Monte Carlo convergence.

## 6. Manifest and CLI

Schema: schemas/iec-dqe-gum-budget.schema.json, version 1.

~~~powershell
oncoprecision analyze-iec-dqe-gum-budget --manifest "iec-dqe-gum-budget.json" --inventory-provenance "iec-dqe-gum-budget.json.inventory-provenance.json" --kit-dir "iec-dqe-pilot-kit" --repeat-manifest "iec-dqe-repeat-study.json" --type-a-analysis "analysis-output/iec_dqe_empirical_uncertainty.json" --design-plan "study-design.json" --output-dir "gum-output"
~~~

The command writes iec_dqe_gum_budget.json, including the SHA-256 of the exact input manifest bytes. Exit code 0 means that software estimates were emitted; exit code 2 means that an evidence or model gate caused abstention. QC remains REVIEW_REQUIRED after a successful calculation.

The Monte Carlo CLI requires the inventory-provenance sidecar and the original capture kit, repeat-study manifest, Type A result and Fisher-z design plan. Before simulation, it verifies the exact GUM manifest SHA-256, Type B inventory CSV SHA-256, Type A artifact SHA-256, design-plan SHA-256, repeat-manifest SHA-256 and pilot capture sidecar. It checks that the GUM Type B source IDs exactly match the approved IDs recorded in the inventory sidecar. The output includes the verification report and hashes. SHA-256 establishes byte integrity and linkage; it is not a digital signature, certificate authenticity validation or proof of physical independence.
 It also re-evaluates every Type B inventory row at analysis time and compares the approved source records and exclusions with the GUM manifest, so a value or PDF changed in the manifest cannot drift away from the reviewed CSV while retaining a matching sidecar. This remains a consistency check, not a signature or certificate authenticity check.

The CLI also requires the original empirical Type A result artifact. It checks the artifact's exact SHA-256 against the GUM manifest, verifies the component order and independent block count, selects exactly one curve by exposure multiplier and axis plus one bin by frequency, and imports both the relative covariance matrix and the four component means (MTF, SNR_in², K_AD, NPS_out) directly from that selected bin. The GUM manifest does not need copied covariance or nominal DQE inputs; when optional copies are supplied, they are cross-checked against the SHA-256-linked empirical bin. The manifest records the expected SHA-256 of the complete empirical result JSON.

The CLI also requires the exact prospective repeat-study design JSON. Its SHA-256, study ID, estimability and planned independent-block count are verified against the GUM manifest. The empirical Type A result must carry the same study ID. The manifest declares `analysis_stage` as `PILOT` or `CONFIRMATORY`: a pilot calculation returns `PILOT_ONLY` and cannot claim confirmatory inference; a confirmatory calculation abstains when its actual block count is below the SHA-linked plan. This keeps the five-block feasibility pilot distinct from the planned confirmatory study.

### Build the manifest from the reviewed capture inventory

After the pilot capture has passed the provenance-gated empirical analysis, use the reviewed `type_b_inventory.csv` to assemble the GUM manifest. The builder does not assign distributions or coefficients; the operator/reviewer must complete every candidate row.

~~~powershell
oncoprecision build-iec-dqe-gum-budget-from-inventory `
  --kit-dir ".\\iec-dqe-pilot-kit" `
  --repeat-manifest ".\\iec-dqe-repeat-study.json" `
  --type-a-analysis ".\\analysis-output\\iec_dqe_empirical_uncertainty.json" `
  --design-plan ".\\study-design.json" `
  --output-manifest ".\\iec-dqe-gum-budget.json" `
  --evaluation-reference "analysis://HORIZONTAL-1x-1cycle-per-mm" `
  --axis HORIZONTAL `
  --exposure-multiplier 1 `
  --frequency-cycles-per-mm 1 `
  --type-a-estimator MEAN_OF_INDEPENDENT_BLOCKS `
  --dependence-assessment-reference "assessment://IEC-DQE-PILOT-01/type-a-type-b-dependence-v1"
~~~

The Type B inventory uses these dispositions:

- `APPLICABLE` + `NO` + `APPROVED`: included as one independent Type B source only when all evidence and numeric fields are valid.
- `NOT_APPLICABLE` + `NOT_APPLICABLE` + `REVIEWED_NOT_APPLICABLE`: excluded with the reviewer’s rationale retained.
- `APPLICABLE` + `YES` + `REVIEWED_TYPE_A_ONLY`: excluded from Type B to avoid double counting; source reference, hash and overlap rationale remain required.
- `UNASSESSED`, missing reviewer/evidence, unsupported PDF, missing coefficients or unapproved rows: block manifest generation.

`standard_uncertainty` is the standard deviation of a dimensionless relative source variable (q_j). Its four coefficients map that source into relative changes in (MTF, SNR_in², K_AD, NPS_out). A shared latent source must occupy one inventory row with multiple non-zero coefficients; duplicate `dependence_group_id` values are rejected. The `dependence_assessment_reference` is a reviewer-supplied evidence reference, not proof generated by software.

When certificate expanded uncertainty (U) and coverage factor (k) are supplied, the builder checks (u=U/k). Degrees of freedom must be a positive finite value or the explicit value `INFINITE`; the software never infers them. The uncertainty units must identify a dimensionless relative source quantity. This first inventory builder does not convert absolute uncertainties in mm, keV or other physical units into relative influence coefficients; those transformations must be calculated and justified externally before entry.

The builder hashes the Type B inventory, empirical Type A result, prospective design, repeat-study manifest and pilot capture sidecar. It writes `iec-dqe-gum-budget.json.inventory-provenance.json`. It refuses to overwrite existing outputs or any source evidence. These SHA-256 values provide byte-integrity checks, not digital signatures or authentication of certificate origin.


## 8. Type B inventory to complete before the pilot

Treat this as a checklist of evidence to identify, not a preset list of values or PDFs. Typical source families to assess include dosimeter calibration/energy response/linearity/stability; kVp, HVL, spectrum and filtration; source-detector geometry and detector-plane correction; detector pixel-size/spatial calibration; STP response and calibration fit; edge/MTF estimation and edge alignment; NPS ROI selection, detrending, windowing and finite-sample estimation; detector gain/offset, flat-field and image processing; and repeatable environmental or detector-state effects. Mark each as applicable, not applicable with rationale, Type A captured in blocks, or Type B quantified from traceable evidence. Avoid double-counting a source already represented in repeat-block variability.

## 9. Current boundaries

- The implementation evaluates one frequency/direction/exposure point at a time.
- Type A input distributions are multivariate normal; empirical bootstrap tails and uncertainty in the estimated covariance are not included.
- Type B source PDFs and first-order influence coefficients must be assigned and justified by a metrologist. The software does not infer certificates, tolerances or distributions.
- Type A/Type B and Type B inter-source correlations must be resolved before calculation; they are not silently assumed.
- The complete upstream model (spectrum/SNR_in², STP, edge/MTF, dosimetry, detector-plane correction, NPS and processing) still needs physical traceability and independent verification.
- Synthetic tests verify code behavior only. No detector, phantom or physical DQE validation is claimed.

## 10. References

1. JCGM. JCGM 100:2008 — Evaluation of measurement data: Guide to the expression of uncertainty in measurement. https://doi.org/10.59161/JCGM100-2008E
2. JCGM. JCGM 100:2008/Amd.1:2026 — Amendment 1: Nonlinearity in measurement models. https://doi.org/10.59161/PPDI3267
3. JCGM. JCGM 101:2008 — Supplement 1: Propagation of distributions using a Monte Carlo method. https://doi.org/10.59161/JCGM101-2008
4. JCGM. GUMsuite:2026. https://www.bipm.org/en/committees/jc/jcgm/publications
