# ADR-0008 — IAEA response function and noise analysis

- **Status:** Accepted for the initial engineering implementation
- **Date:** 2026-12-11
- **Scope:** Phase 3 — Phantom Image Analysis Engine
- **Related:** ADR-0005, ADR-0006, ADR-0007; src/oncoprecision/phantom/response_noise.py

## Evidence

IAEA Human Health Series No. 47 (Vienna, 2023), §4.2.9, describes response function and noise evaluation for computed radiography and digital radiography systems. It specifies 45 mm PMMA, manual mode, AEC-equivalent anode/filter/kVp, a total of eight to ten exposures, approximate mAs increments by factors of 1.4–1.6 and a final range around 200–300 mAs. The same CR plate and reading mode are retained for CR. [IAEA HHS No. 47, §4.2.9.3](https://www-pub.iaea.org/MTCD/Publications/PDF/PUB2021_web.pdf).

The handbook specifies an approximately 1 cm² ROI near the image centre and 6 cm from the chest-wall edge, keeping the same ROI parameters across images. DR MPV is fitted versus incident air kerma; CR response may use a linear or logarithmic relationship documented by the manufacturer. Eq. (8) gives MPV = A + Bx and requires least-squares regression with R². Eq. (9) defines per-exposure response quantities from MPV, fitted offset and x. [IAEA HHS No. 47, §4.2.9.4(a)](https://www-pub.iaea.org/MTCD/Publications/PDF/PUB2021_web.pdf).

Noise is evaluated from ROI standard deviation; variance SD² is fitted against mAs or incident air kerma in DR and their reciprocal in CR. CR pixel values require normalization. Eq. (10) specifies SD² = a + bx. The handbook reports R² and response COV reference values in §4.2.9.5; these are not global software defaults. [IAEA HHS No. 47, §4.2.9.4(b)–§4.2.9.5](https://www-pub.iaea.org/MTCD/Publications/PDF/PUB2021_web.pdf).

## Decisions

1. Implement response and noise as a distinct multiexposure experiment, not as an extension of single-image uniformity.
2. Require eight to ten exposures. mAs must rise monotonically; step factors outside the approximate IAEA range and final mAs outside 200–300 are reported for review rather than silently altered.
3. Require manual mode, 45 mm PMMA, compression/setup review and an AEC-reference anode/filter/kVp declaration.
4. Use one ROI rectangle for all exposures, with operator review of the approximate 1 cm² size and 60 mm chest-wall distance.
5. For DR, regress MPV against incident air kerma. For CR, require manufacturer documentation for response quantity and linear/log transformation.
6. Regress ROI variance against direct mAs/kerma for DR and reciprocal mAs/kerma for CR. CR pixel normalization is a documented external input; the engine does not guess or apply it.
7. Preserve kerma type (incident air kerma vs ESAK), source (calibrated dosimeter, console feedback or traceable calculation), reference, exposure-setting reference, image artifact SHA-256 and processing-pipeline identifier.
8. Require the same DICOM SOP Class, image dimensions, dtype, photometric interpretation, pixel spacing, target/filter/kVp and processing pipeline. CR additionally requires the same plate and reading mode.
9. Keep Eq. (9) per-exposure response indices. The extra aggregate sample CV across those indices is explicitly an engineering summary, not an independently validated replacement for the handbook's COV interpretation.
10. Return continuous regression values only. No R², COV or slope threshold is applied; equipment acceptance remains in the separate Equipment QA registry.
11. Transfer fitted quantities as QAMeasurement objects, with dimensional units preserved, including reciprocal-axis slope units for CR.

## Alternatives considered

- Assume MPV is always linear with air kerma: rejected for CR; the manufacturer-specific response may be logarithmic or use mAs instead.
- Normalize CR images inside OncoPrecision without manufacturer rules: rejected because the transform is device/reader-specific and could change the measured response.
- Treat displayed kerma as dosimeter-measured kerma: rejected; the record preserves measurement source and kerma kind.
- Mix images from different processing/readout modes: rejected because response/noise trends would conflate exposure dependence with processing changes.
- Apply the handbook's R²/COV reference levels automatically: rejected; criteria must be explicitly authorized for the equipment and institution.

## Consequences and limitations

- Implemented: ROI MPV/SD/variance, DR response regression, CR manufacturer-directed linear/log response transform, DR/CR noise variance regression, per-exposure Eq. (9) values, CR exposure index preservation, series/provenance checks and Equipment QA transfer.
- Not implemented: dosimetry, CR pixel normalization, automatic ROI placement, image registration, vendor-specific transfer curves, phantom image acquisition, repeatability/reproducibility, MTF/DQE/HVL/AEC testing.
- Synthetic fixtures demonstrate implementation behaviour only. No physical phantom measurement or qualified physicist concordance has been evaluated.
- The existing strict mammography AIME reader remains separate. This module consumes arrays decoded through the relevant DR/CR acquisition path; CR support here does not imply that the current AIME 2D digital-mammography reader accepts CR SOP objects.

## Revisit triggers

Revisit after a physical 45 mm PMMA multiexposure series, a manufacturer CR normalization/response reference where applicable, dosimeter traceability documentation, a paired medical-physicist evaluation and repeatability/reproducibility analysis.
