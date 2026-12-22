# ADR-0007 — IAEA mammography phantom uniformity metric extractor

- **Status:** Accepted for the initial engineering implementation
- **Date:** 2026-12-11
- **Scope:** Phase 3 — Phantom Image Analysis Engine
- **Related:** ADR-0005, ADR-0006; src/oncoprecision/phantom/uniformity.py

## Evidence and selected test

IAEA Human Health Series No. 47, §4.2.10 defines an annual image-receptor uniformity test for computed and digital radiography, noting its importance for digital mammography. It specifies a homogeneous 45 mm PMMA slab covering the entire image receptor, the most frequently used AEC mode, and adjacent ROIs of at least 10 mm². Local uniformity compares a region to its eight neighbouring ROIs; global uniformity compares the region to whole-image MPV and applies only to digital systems with flat-field correction. It advises excluding inherent non-uniformities and edges. Its reported reference tolerances are LU ≤5% and GU ≤10%, with local/global definitions in Eqs. (11) and (12). [IAEA HHS No. 47, §4.2.10](https://www-pub.iaea.org/MTCD/Publications/PDF/PUB2021_web.pdf).

DICOM defines Imager Pixel Spacing (0018,1164) as the distance between pixel centres at the detector receptor plane. Pixel Spacing (0028,0030) may differ if geometric magnification correction or calibration has been applied. The extractor therefore prefers ImagerPixelSpacing and only uses PixelSpacing when explicitly enabled. [DICOM PS3.3 §10.7](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_10.7.html); [DICOM DX Detector Module](https://dicom.nema.org/MEDICAL/Dicom/2024a/output/chtml/part03/sect_C.8.19.6.4.html).

## Decisions

1. Implement IAEA §4.2.10 first rather than a generic phantom detector or ACR visual object scorer.
2. Keep ACR fibres/specks/masses/artifact scoring separate; ACR accreditation review includes human review and phantom-specific visibility criteria.
3. Require operator attestations for phantom identity, nominal thickness, full-receptor coverage, PMMA homogeneity inspection and the most frequently used AEC mode. The software cannot verify physical setup from the image.
4. Use detector-plane ImagerPixelSpacing for square ROI geometry. PixelSpacing fallback is opt-in and produces a warning.
5. Allow an explicit boolean analysis mask to omit edges and inherent PMMA nonuniformities. No generic automatic mask is claimed.
6. Calculate whole-image MPV/SD, per-ROI MPV/SD, local uniformity and conditional global uniformity. Local uniformity requires a full 3×3 neighbourhood; insufficient data leads to an explicit warning/abstention.
7. The default ROI is 10 mm × 10 mm (100 mm²), satisfying the documented minimum ROI area of 10 mm² or larger. The requested and effective physical area are both recorded.
8. Report continuous measurements only. IAEA reference tolerances LU ≤5% and GU ≤10% are documented as source context but are not encoded as platform defaults. Authorized local acceptance criteria remain in the Equipment QA registry.
9. No source pixels are inverted, windowed, rescaled, normalized or flat-field corrected. Noise response analysis in IAEA §4.2.9 remains a separate multi-exposure test (8–10 images with incremental mAs/kerma).
10. ROI standard error is a descriptive IID pixel approximation and is not presented as metrological uncertainty.

## Limitations

- The implementation calculates metrics on supplied stored pixel values; vendor post-processing and pixel intensity relationships can affect interpretation.
- The analysis mask and physical procedure are operator/reviewer inputs, not automatically verified.
- The software does not score ACR test objects, detect clinically significant artifacts, measure MTF/DQE/HVL/dose/AEC, validate detector calibration, or certify clinical quality.
- Synthetic tests establish code behavior only, not agreement with a qualified phantom measurement, EFOMP COQ Mammo/ImageJ or local physicist reference analysis.

## Revisit triggers

Revisit after a phantom reference acquisition and paired analysis from a qualified physicist/validated software, multi-vendor dataset testing, measured repeatability/reproducibility and a documented institutional acceptance protocol.
