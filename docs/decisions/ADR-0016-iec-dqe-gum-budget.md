# ADR-0016 — IEC DQE Type B and GUM/JCGM 101 budget

- Status: accepted for the research implementation slice
- Date: 2026-12-12
- Scope: one prespecified IEC DQE axial frequency point

## Context

The repeat-block engine estimates Type A covariance from complete independent acquisition sessions. Fixed common calibration and certificate effects are not identified by repeat-block variation. The DQE measurement model is nonlinear, so first-order covariance propagation alone is not sufficient evidence when the linearization is inaccurate.

The BIPM catalogue includes JCGM 100:2008/Amd.1:2026, which explicitly points to JCGM 101:2008 or higher-order Taylor terms when nonlinearity is significant. GUMsuite:2026 lists JCGM 100, 101, 102, GUM-1, GUM-5 and the 2026 amendment as the current suite.

## Decision

1. Add a separate strict version-1 GUM budget manifest and CLI; do not alter the repeat-block manifest contract.
2. Accept the Type A relative covariance, its artifact reference/hash and independent-block count from the empirical estimator.
2a. Import the Type A covariance and four nominal component means from the same SHA-256-linked exposure/axis/frequency bin; manual transcription of those values is not required.
3. Require the user to state whether the target is one block or the mean of independent blocks. Divide covariance by n only for the latter.
4. Require an explicit complete Type B inventory. Each independent source includes a justified PDF, standard uncertainty, four relative influence coefficients, source reference and degrees of freedom.
5. Represent a common source that affects several DQE inputs as one source vector. Reject unmodelled correlations between distinct Type B sources and between Type A and Type B.
6. Calculate first-order GUM covariance, Welch–Satterthwaite degrees of freedom and expanded uncertainty.
7. Run Monte Carlo with the exact nonlinear DQE equation and explicit Type A/Type B input PDFs. Never clip or discard non-positive input draws.
8. Evaluate one prespecified frequency, axis and exposure point per manifest. Cross-frequency/exposure covariance and a full uncertainty surface remain out of scope.
9. SHA-256-bind the empirical Type A result and Fisher-z design plan to the GUM manifest; require the same study ID and verify the selected exposure/axis/frequency covariance bin.
10. Distinguish PILOT from CONFIRMATORY execution. Pilot estimates are marked PILOT_ONLY; confirmatory processing abstains below the predeclared planned block count. Meeting that count does not by itself establish GUM coverage validity or physical conformity.

## Consequences

The platform can now produce a transparent, traceable software budget from supplied Type A and Type B evidence. It cannot prove that the selected Type B PDFs, source independence, sensitivity coefficients or upstream measurements are physically correct. Successful computations remain REVIEW_REQUIRED; independent metrology/medical-physics review and physical reference validation are separate gates.

The initial Type A Monte Carlo model is multivariate normal and does not propagate covariance-estimation uncertainty or empirical tail shape. A later version should accept complete paired block-level input vectors and use an explicitly validated empirical/distributional model.

The Fisher-z sample-size plan is a precision design for the declared Pearson-correlation family. It is not a direct power calculation or proof that the final DQE uncertainty estimate has a target coverage precision; QC and independent metrology review remain mandatory.
