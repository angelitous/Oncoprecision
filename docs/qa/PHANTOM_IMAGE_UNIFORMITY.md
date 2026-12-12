# Phantom image analysis — IAEA mammography uniformity

## Selected protocol

This first extractor implements continuous measurements for IAEA Human Health Series No. 47, §4.2.10, Image receptor uniformity.

The documented test uses a homogeneous 45 mm PMMA slab covering the whole image receptor, an AEC mode most frequently used clinically, and image analysis over adjacent ROIs. The slab should be uniform and free from deep scratches/inhomogeneities. When inherent inhomogeneities or edges are present, they must be excluded from the analysis region.

## ROI geometry

ROIs are square in the detector plane. The configured minimum ROI area is 10 mm² or greater; the default configuration uses 100 mm² (10 mm × 10 mm). ROI pixel dimensions are calculated from DICOM ImagerPixelSpacing (0018,1164), in row/column order.

ImagerPixelSpacing is preferred because DICOM defines it at the detector receptor plane. PixelSpacing can represent values corrected for geometric magnification or calibrated at a known object plane; it is only used when an explicit fallback option is enabled, and the result is marked WARNING.

A reviewed boolean analysis mask is used to omit edges and known inherent phantom inhomogeneities. No automatic segmentation of the PMMA slab is claimed. A mask must match the image matrix and complete ROI coverage is required by default.

## Metrics

- Whole-image mean pixel value (MPV) and sample standard deviation over the selected analysis region.
- ROI MPV, within-ROI sample standard deviation and an IID approximation of mean standard error (descriptive only; not metrological uncertainty).
- Local uniformity (LU): maximum relative difference between an ROI and its eight neighbouring ROIs, using the IAEA equation, without applying an acceptance tolerance.
- Global uniformity (GU): maximum relative difference between each ROI and the whole-image MPV. It is only calculated when flat-field correction is explicitly declared as applied; otherwise it is absent/withheld and the reason is reported.

The result is a set of continuous numerical measurements. It never emits an equipment PASS/FAIL or imports the IAEA recommended tolerances as platform defaults. A locally authorized medical-physicist criterion can be recorded separately in the Equipment QA registry.

## Input and abstention rules

Required:
- A conventional single-frame DICOM Digital Mammography X-Ray Image, modality MG, MONOCHROME1 or MONOCHROME2.
- Decoded 2D source pixels with dimensions matching DICOM Rows/Columns.
- ImagerPixelSpacing, or an explicit approval to use PixelSpacing as a fallback.
- Operator attestations for 45 mm PMMA, full image-receptor coverage, slab homogeneity inspection and the most frequently used AEC mode.
- A valid analysis region. Without a reviewed mask, measurements may be calculated over the full image but remain REVIEW_REQUIRED.

The engine abstains when the procedure context, image class, spacing, mask or signal is insufficient. No image inversion, rescale, VOI, normalization or flat-field transform is applied to source pixel values.

## Deliberate exclusions

- ACR Digital Mammography Phantom fibres, speck groups, masses and clinically significant artifact scoring; these are a separate visual scoring task.
- Noise response curve from IAEA §4.2.9; it requires eight to ten exposures at increasing mAs/incident air kerma and a separate regression analysis.
- MTF/DQE, HVL, dose, AEC performance and detector calibration.
- Pass/fail limits, baseline comparison, test periodicity and automated clinical recommendations.

## References

- IAEA Human Health Series No. 47, §4.2.10 and Fig. 41 (2021): [Handbook of Basic Quality Control Tests for Diagnostic Radiology](https://www-pub.iaea.org/MTCD/Publications/PDF/PUB2021_web.pdf).
- DICOM PS3.3, §10.7.1: [Pixel Spacing calibration macro](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_10.7.html).
- DICOM DX Detector Module: [Imager Pixel Spacing is measured at the detector receptor plane](https://dicom.nema.org/MEDICAL/Dicom/2024a/output/chtml/part03/sect_C.8.19.6.4.html).
