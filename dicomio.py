"""Lectura DICOM fiel: representación canónica explícita, máscara de píxeles válidos, escala con
estado de validación y metadatos SIN PHI. El archivo original nunca se modifica."""
from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy.ndimage import label

from .contracts import ContractMixin
from .core import FailClosed, sha256_array, sha256_json

PHI_TAGS = ("PatientName", "PatientBirthDate", "PatientAddress", "OtherPatientIDs", "PatientTelephoneNumbers",
            "InstitutionName", "ReferringPhysicianName", "OperatorsName")


@dataclass(frozen=True)
class ImageRepresentation(ContractMixin):
    photometric: str
    bits_stored: int
    rescale_slope: float
    rescale_intercept: float
    presentation_intent: str
    inverted_to_canonical: bool
    padding_source: str            # TAG | INFERRED_CONSTANT_BORDER | NONE
    units: str = "ARBITRARY_PROCESSED_PIXEL_VALUE"


@dataclass(frozen=True)
class PixelScale:
    source: str                    # IMAGER_PIXEL_SPACING | PIXEL_SPACING | NONE
    row_mm: Optional[float]
    col_mm: Optional[float]
    magnification: Optional[float]
    geometry_validated: bool = False

    @property
    def mm_valid(self) -> bool:
        return self.geometry_validated and self.row_mm is not None and self.col_mm is not None

    def validated(self) -> "PixelScale":
        return PixelScale(self.source, self.row_mm, self.col_mm, self.magnification, True)


@dataclass(frozen=True)
class ImageMeta:
    manufacturer: str
    model: str
    view: str
    laterality: str
    rows: int
    cols: int
    photometric: str
    bits_stored: int
    presentation_intent: str
    pseudo_patient_id: str
    phi_fields_present: tuple

    @property
    def domain_key(self) -> str:
        return "|".join(s.strip().replace(" ", "_") for s in
                        (self.manufacturer, self.model, self.presentation_intent, self.photometric))


@dataclass
class LoadedImage:
    image_id: str
    pixels: np.ndarray             # float32 canónico: mayor valor = más atenuación (brillante)
    valid_mask: np.ndarray
    representation: ImageRepresentation
    representation_id: str
    meta: ImageMeta
    scale: PixelScale
    source_hash: str               # SHA-256 del arreglo almacenado original


def pseudonymize(patient_id: str, salt: str) -> str:
    return hmac.new(salt.encode(), str(patient_id).encode(), hashlib.sha256).hexdigest()[:16]


def _infer_padding(stored: np.ndarray) -> Optional[np.ndarray]:
    n = stored.size
    for c in (stored.min(), stored.max()):
        lab, k = label(stored == c)
        for i in range(1, k + 1):
            comp = lab == i
            touches = comp[0, :].any() or comp[-1, :].any() or comp[:, 0].any() or comp[:, -1].any()
            if touches and comp.sum() >= 0.005 * n:
                return comp
    return None


def load_dicom(path: str, salt: str, image_id: Optional[str] = None) -> LoadedImage:
    import pydicom
    try:
        ds = pydicom.dcmread(path)
    except Exception as exc:
        raise FailClosed(f"DICOM ilegible: {exc}") from exc
    if getattr(ds, "Modality", None) != "MG":
        raise FailClosed("Modalidad distinta de MG: fuera del alcance (FFDM 2D)")
    if int(getattr(ds, "NumberOfFrames", 1) or 1) > 1:
        raise FailClosed("Multiframe (p. ej. DBT) no soportado: FFDM 2D únicamente")
    try:
        stored = np.asarray(ds.pixel_array)
    except Exception as exc:
        raise FailClosed(f"No se pudo decodificar PixelData (transfer syntax/handler): {exc}") from exc
    if stored.ndim != 2:
        raise FailClosed("Se esperaba imagen monocroma 2D")
    photometric = str(ds.PhotometricInterpretation)
    if photometric not in ("MONOCHROME1", "MONOCHROME2"):
        raise FailClosed(f"PhotometricInterpretation no soportada: {photometric}")
    bits = int(getattr(ds, "BitsStored", 16))
    slope = float(getattr(ds, "RescaleSlope", 1.0))
    intercept = float(getattr(ds, "RescaleIntercept", 0.0))
    source_hash = sha256_array(stored)
    # píxeles válidos
    pad_src = "NONE"
    valid = np.ones(stored.shape, bool)
    if hasattr(ds, "PixelPaddingValue"):
        valid = stored != int(ds.PixelPaddingValue)
        pad_src = "TAG"
    else:
        comp = _infer_padding(stored)
        if comp is not None:
            valid, pad_src = ~comp, "INFERRED_CONSTANT_BORDER"
    v = stored.astype(np.float64) * slope + intercept
    inverted = False
    if photometric == "MONOCHROME1":
        vmax = (2 ** bits - 1) * slope + intercept
        v = vmax - v
        inverted = True
    rep = ImageRepresentation(photometric, bits, slope, intercept,
                              str(getattr(ds, "PresentationIntentType", "UNKNOWN")), inverted, pad_src)
    phi = tuple(t for t in PHI_TAGS if getattr(ds, t, None) not in (None, ""))
    meta = ImageMeta(str(getattr(ds, "Manufacturer", "UNKNOWN")), str(getattr(ds, "ManufacturerModelName", "UNKNOWN")),
                     str(getattr(ds, "ViewPosition", "UNKNOWN")), str(getattr(ds, "ImageLaterality", "UNKNOWN")),
                     int(ds.Rows), int(ds.Columns), photometric, bits, rep.presentation_intent,
                     pseudonymize(str(getattr(ds, "PatientID", "")), salt), phi)
    scale = PixelScale("NONE", None, None, None)
    if hasattr(ds, "ImagerPixelSpacing"):
        r, c = [float(x) for x in ds.ImagerPixelSpacing]
        scale = PixelScale("IMAGER_PIXEL_SPACING", r, c, float(getattr(ds, "EstimatedRadiographicMagnificationFactor", 0) or 0) or None)
    elif hasattr(ds, "PixelSpacing"):
        r, c = [float(x) for x in ds.PixelSpacing]
        scale = PixelScale("PIXEL_SPACING", r, c, None)
    rid = sha256_json([rep, meta.domain_key])[:16]
    return LoadedImage(image_id or str(getattr(ds, "SOPInstanceUID", "unknown")), v.astype(np.float32), valid, rep,
                       rid, meta, scale, source_hash)


def loaded_from_synth(img, salt="synth") -> LoadedImage:
    """Atajo de pruebas: construye LoadedImage replicando la canonicalización sin pasar por disco."""
    dom = img.domain
    v = img.stored.astype(np.float64)
    inverted = dom.photometric == "MONOCHROME1"
    if inverted:
        v = (2 ** dom.bits - 1) - v
    rep = ImageRepresentation(dom.photometric, dom.bits, 1.0, 0.0, dom.presentation_intent, inverted, "TAG")
    meta = ImageMeta(dom.manufacturer, dom.model, img.view, img.laterality, *img.stored.shape, dom.photometric,
                     dom.bits, dom.presentation_intent, pseudonymize(img.patient_id, salt), ())
    scale = PixelScale("IMAGER_PIXEL_SPACING", dom.pixel_spacing_mm, dom.pixel_spacing_mm, None)
    return LoadedImage(img.image_id, v.astype(np.float32), img.valid.copy(), rep,
                       sha256_json([rep, meta.domain_key])[:16], meta, scale, sha256_array(img.stored))
