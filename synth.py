"""Datos SINTÉTICOS para verificación técnica de software (nunca evidencia clínica).

Simulan: forma de mama, músculo pectoral (MLO), tejido adiposo/fibroglandular por densidad,
lesiones (masas y cúmulos de calcificaciones) con caja y contorno conocidos, ruido, PSF,
dominios de adquisición (MONOCHROME1/2, bits, ganancia, gamma), padding y phantoms de repetición.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy.ndimage import binary_erosion, gaussian_filter

from .contracts import AnnotationCoverageRecord, AnnotationStatus, BoxAnnotation, CoverageKind

H0, W0 = 192, 160
FG_AMP = 0.28   # contraste del tejido fibroglandular (parámetro de dificultad del simulador)


@dataclass(frozen=True)
class DomainConfig:
    name: str
    manufacturer: str
    model: str
    photometric: str
    bits: int
    gain: float
    noise_scale: float
    gamma: float
    blur: float
    pixel_spacing_mm: float
    presentation_intent: str


DOMAINS = {
    "A": DomainConfig("A", "SynthCo", "FFDM-1", "MONOCHROME2", 12, 1.00, 0.015, 1.00, 0.8, 0.10, "FOR PROCESSING"),
    "B": DomainConfig("B", "OtherVendor", "FFDM-2", "MONOCHROME1", 14, 1.25, 0.030, 0.80, 1.1, 0.07, "FOR PRESENTATION"),
}


def _smooth_noise(rng, shape, sigma):
    n = gaussian_filter(rng.standard_normal(shape), sigma)
    return (n - n.mean()) / (n.std() + 1e-9)


@dataclass
class SynthImage:
    image_id: str
    patient_id: str
    view: str
    laterality: str
    domain: DomainConfig
    density: int
    stored: np.ndarray            # uint16 en dominio almacenado (con inversión si MONOCHROME1)
    pad_value: int
    valid: np.ndarray
    breast: np.ndarray
    pectoral: np.ndarray
    tissue: np.ndarray            # 0 fondo, 1 adiposo, 2 fibroglandular
    lesion_masks: list = field(default_factory=list)
    lesion_boxes: list = field(default_factory=list)   # (x0,y0,x1,y1) ajustadas
    lesion_types: list = field(default_factory=list)

    @property
    def shape(self):
        return self.stored.shape

    def annotate(self, policy: str, rng: np.random.Generator, source_id: str = "synthetic", miss_prob: float = 0.15):
        """Emula referencias con cobertura distinta. Devuelve (boxes, coverage_record)."""
        H, W = self.shape
        boxes = []
        covered = ()
        if policy == "partial":
            covered = ((0, 0, W // 2, H),) if self.laterality == "R" else ((W // 2, 0, W, H),)
        for tb, typ in zip(self.lesion_boxes, self.lesion_types):
            if policy == "positives_only" and rng.random() < miss_prob:
                continue  # lesión real sin anotar (el peligro que INV-03 previene)
            if policy == "partial":
                cx, cy = (tb[0] + tb[2]) / 2, (tb[1] + tb[3]) / 2
                if not any(r[0] <= cx < r[2] for r in covered):
                    continue
            pad = rng.uniform(1.0, 3.0)
            j = rng.uniform(-1.5, 1.5, size=4)
            b = BoxAnnotation(self.image_id, max(0.0, tb[0] - pad + j[0]), max(0.0, tb[1] - pad + j[1]),
                              min(float(W), tb[2] + pad + j[2]), min(float(H), tb[3] + pad + j[3]),
                              typ, "R1", source_id).validate()
            boxes.append(b)
        if policy == "full_field":
            rec = AnnotationCoverageRecord(self.image_id, source_id,
                                           AnnotationStatus.ANNOTATED if boxes else AnnotationStatus.KNOWN_NEGATIVE,
                                           CoverageKind.FULL_FIELD_ADJUDICATED, (H, W), (), None, ("R1", "R2"), True,
                                           "SYNTH-PROTOCOL-1")
        elif policy == "positives_only":
            rec = AnnotationCoverageRecord(self.image_id, source_id,
                                           AnnotationStatus.ANNOTATED if boxes else AnnotationStatus.UNKNOWN,
                                           CoverageKind.POSITIVE_FINDINGS_ONLY, (H, W), (), None, ("R1",), False, None)
        elif policy == "partial":
            rec = AnnotationCoverageRecord(self.image_id, source_id, AnnotationStatus.ANNOTATED,
                                           CoverageKind.PARTIAL_FIELD, (H, W), covered, None, ("R1",), False, None)
        elif policy == "unknown":
            rec = AnnotationCoverageRecord(self.image_id, source_id, AnnotationStatus.UNKNOWN,
                                           CoverageKind.UNKNOWN_COVERAGE, (H, W), (), None, (), False, None)
            boxes = []
        else:
            raise ValueError(policy)
        return boxes, rec.validate()


def synth_image(rng, image_id="img", patient_id="p0", view="CC", lat="R", density=2, domain="A",
                n_lesions: Optional[int] = None, H=H0, W=W0, lesion_gain: float = 1.0) -> SynthImage:
    dom = DOMAINS[domain]
    yy, xx = np.mgrid[0:H, 0:W].astype(float)
    pw = int(rng.integers(6, 11))
    a = rng.uniform(0.72, 0.86) * (W - pw)
    b = rng.uniform(0.36, 0.45) * H
    cy = H * (0.5 if view == "CC" else rng.uniform(0.50, 0.57))
    r2 = (xx / a) ** 2 + ((yy - cy) / b) ** 2
    breast = r2 <= 1.0
    thick = gaussian_filter(np.sqrt(np.clip(1 - r2, 0, None)), 1.5)
    pect = np.zeros((H, W), bool)
    if view == "MLO":
        px, py = rng.uniform(0.30, 0.38) * W, rng.uniform(0.38, 0.50) * H
        pect = (xx / px + yy / py) <= 1.0
        breast = breast & ~pect
    f = _smooth_noise(rng, (H, W), rng.uniform(5, 9)) + 0.35 * _smooth_noise(rng, (H, W), 1.5)
    frac = {1: 0.08, 2: 0.25, 3: 0.50, 4: 0.75}[density]
    thr = np.quantile(f[breast], 1 - frac)
    fg = breast & (f > thr)
    fg_soft = 1 / (1 + np.exp(-(f - thr) / 0.15))
    S = 0.30 * thick + FG_AMP * thick * fg_soft * rng.uniform(0.9, 1.1)
    S[~(breast | pect)] = 0.0
    pect_sig = 0.80 * gaussian_filter(pect.astype(float), 1.2) * (0.92 + 0.08 * _smooth_noise(rng, (H, W), 6))
    S = np.where(pect, pect_sig, S)
    # lesiones
    if n_lesions is None:
        n_lesions = int(min(3, rng.poisson(1.0)))
    masks, boxes, types = [], [], []
    interior = binary_erosion(breast, iterations=10) & (thick > 0.35)
    pts = np.argwhere(interior)
    sig = np.zeros((H, W))
    for _ in range(n_lesions if len(pts) else 0):
        cy_l, cx_l = pts[rng.integers(len(pts))]
        if rng.random() < 0.7:  # masa
            r = rng.uniform(5, 11)
            sx, sy, th = r * rng.uniform(0.7, 1.3), r * rng.uniform(0.7, 1.3), rng.uniform(0, np.pi)
            u = (xx - cx_l) * np.cos(th) + (yy - cy_l) * np.sin(th)
            v = -(xx - cx_l) * np.sin(th) + (yy - cy_l) * np.cos(th)
            prof = np.exp(-0.5 * ((u / sx) ** 2 + (v / sy) ** 2))
            amp = rng.uniform(0.18, 0.34) * lesion_gain
            sig += amp * prof
            m = prof > 0.30
            typ = "mass"
        else:  # cúmulo de calcificaciones
            m = np.zeros((H, W), bool)
            prof = np.zeros((H, W))
            for _d in range(int(rng.integers(5, 9))):
                dx, dy = rng.uniform(-6, 6, 2)
                d = np.exp(-0.5 * (((xx - cx_l - dx) ** 2 + (yy - cy_l - dy) ** 2) / 1.0))
                prof = np.maximum(prof, d)
            sig += 0.38 * lesion_gain * prof
            m = prof > 0.30
            typ = "calcification_cluster"
        ys, xs = np.nonzero(m)
        masks.append(m)
        boxes.append((float(xs.min()) - 1, float(ys.min()) - 1, float(xs.max()) + 2, float(ys.max()) + 2))
        types.append(typ)
    S = S + sig * np.sqrt(np.clip(thick, 0, 1))
    # cadena de imagen
    I = np.clip(S * dom.gain * 0.6, 0, 1) ** dom.gamma
    I = gaussian_filter(I, dom.blur)
    I = I + rng.standard_normal((H, W)) * dom.noise_scale * np.sqrt(I + 0.05) + 0.03
    I = np.clip(I, 0, 1)
    maxv = 2 ** dom.bits - 1
    stored = np.round(I * maxv)
    valid = np.ones((H, W), bool)
    valid[:, W - pw:] = False
    stored[~valid] = 0
    tissue = np.zeros((H, W), np.uint8)
    tissue[breast] = 1
    tissue[fg] = 2
    arrs = [stored, valid, breast, pect, tissue] + masks
    if lat == "L":
        arrs = [np.ascontiguousarray(x[:, ::-1]) for x in arrs]
        boxes = [(W - b[2], b[1], W - b[0], b[3]) for b in boxes]
    stored, valid, breast, pect, tissue, *masks = arrs
    pad_value = 0
    if dom.photometric == "MONOCHROME1":
        stored = np.where(valid, maxv - stored, maxv)
        pad_value = maxv
    return SynthImage(image_id, patient_id, view, lat, dom, density, stored.astype(np.uint16), pad_value,
                      valid, breast, pect, tissue, masks, boxes, types)


@dataclass
class Cohort:
    images: list
    patient_density: dict

    def by_id(self) -> dict:
        return {im.image_id: im for im in self.images}

    def patients(self) -> list:
        return sorted({im.patient_id for im in self.images})


def make_cohort(n_patients=30, seed=0, domains=("A",), lesion_prob=0.85, lesion_gain=1.5, views=(("R", "CC"), ("R", "MLO"), ("L", "CC"), ("L", "MLO"))):
    rng = np.random.default_rng(seed)
    images, dens = [], {}
    for i in range(n_patients):
        pid = f"P{i:03d}"
        d = int(rng.integers(1, 5))
        dens[pid] = d
        dom = domains[i % len(domains)]
        for lat, view in views:
            n = None if rng.random() < lesion_prob else 0
            images.append(synth_image(rng, f"{pid}_{lat}{view}", pid, view, lat, d, dom, n_lesions=n, lesion_gain=lesion_gain))
    return Cohort(images, dens)


# ----------------------------------------------------------------------------- phantoms
def phantom_base(n=128):
    yy, xx = np.mgrid[0:n, 0:n].astype(float)
    base = np.full((n, n), 0.25)
    for k in range(5):  # cuña escalonada
        base[8:40, 8 + k * 12:20 + k * 12] = 0.20 + 0.12 * k
    base[60:100, 10:50] = 0.55     # región uniforme
    for (cx, cy, r, c) in ((80, 80, 6, 0.75), (100, 70, 4, 0.8), (95, 105, 8, 0.65)):  # discos de contraste
        base[((xx - cx) ** 2 + (yy - cy) ** 2) <= r ** 2] = c
    return base


def phantom_blocks(n_blocks=12, repeats=5, seed=0, noise=0.02):
    """Bloques repetidos: variación entre bloques (exposición) + ruido independiente por repetición."""
    rng = np.random.default_rng(seed)
    base = phantom_base()
    out = []
    for b in range(n_blocks):
        g = rng.normal(1.0, 0.10)
        reps = []
        for _r in range(repeats):
            drift = 1.0 + rng.normal(0, 0.002)
            img = np.clip(base * g * drift + rng.standard_normal(base.shape) * noise * np.sqrt(base * g + 0.05), 0, 1)
            reps.append(img)
        out.append(reps)
    return out


def known_noise_image(sigma: float, n=128, seed=0, level=0.5):
    rng = np.random.default_rng(seed)
    return level + rng.standard_normal((n, n)) * sigma


def sinusoid_image(freq_cycles_per_px: float, n=128, amp=0.1, seed=0):
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:n, 0:n].astype(float)
    return 0.5 + amp * np.sin(2 * np.pi * freq_cycles_per_px * xx) + rng.standard_normal((n, n)) * 0.002


def disk_mask(n, cx, cy, r):
    yy, xx = np.mgrid[0:n, 0:n]
    return ((xx - cx) ** 2 + (yy - cy) ** 2) <= r ** 2


# ----------------------------------------------------------------------------- DICOM sintético
def write_dicom(path: str, img: SynthImage, patient_name="SYNTH^PATIENT", salt_patient_id: Optional[str] = None,
                with_padding_tag=True, number_of_frames: Optional[int] = None):
    import pydicom
    from pydicom.dataset import FileDataset, FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, generate_uid
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = pydicom.uid.UID("1.2.840.10008.5.1.4.1.1.1.2")  # Digital Mammography X-Ray Image - For Presentation
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset(path, {}, file_meta=meta, preamble=b"\0" * 128)
    ds.SOPClassUID = meta.MediaStorageSOPClassUID
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.Modality = "MG"
    ds.PatientName = patient_name
    ds.PatientID = salt_patient_id or img.patient_id
    ds.Manufacturer, ds.ManufacturerModelName = img.domain.manufacturer, img.domain.model
    ds.ViewPosition, ds.ImageLaterality = img.view, img.laterality
    ds.PresentationIntentType = "FOR PRESENTATION" if "PRESENTATION" in img.domain.presentation_intent else "FOR PROCESSING"
    ds.Rows, ds.Columns = img.stored.shape
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = img.domain.photometric
    ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, img.domain.bits, img.domain.bits - 1, 0
    ds.ImagerPixelSpacing = [img.domain.pixel_spacing_mm, img.domain.pixel_spacing_mm]
    if with_padding_tag:
        ds.PixelPaddingValue = int(img.pad_value)
    if number_of_frames:
        ds.NumberOfFrames = str(number_of_frames)
    ds.PixelData = img.stored.tobytes()
    ds["PixelData"].VR = "OW"
    ds.save_as(path)
    return path
