from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
import hashlib
import re

import numpy as np

SourceKind = Literal["dicom", "synthetic", "derived"]
EvidenceClass = Literal["REAL_IMAGE_UNVERIFIED_PHYSICS", "SYNTHETIC", "DERIVED"]


@dataclass(frozen=True)
class ImageProvenance:
    source_kind: SourceKind
    source_label: str
    source_sha256: str | None = None

    def __post_init__(self) -> None:
        if not self.source_label.strip():
            raise ValueError("source_label must not be empty")
        if self.source_sha256 is not None and not re.fullmatch(
            r"[0-9a-fA-F]{64}", self.source_sha256
        ):
            raise ValueError("source_sha256 must be a 64-character hexadecimal digest")
        if self.source_kind == "dicom" and self.source_sha256 is None:
            raise ValueError("DICOM provenance requires a source SHA-256")

    @property
    def evidence_class(self) -> EvidenceClass:
        if self.source_kind == "synthetic":
            return "SYNTHETIC"
        if self.source_kind == "derived":
            return "DERIVED"
        return "REAL_IMAGE_UNVERIFIED_PHYSICS"


@dataclass(frozen=True)
class ImageMetadata:
    modality: str
    rows: int
    columns: int
    photometric_interpretation: str
    bits_stored: int
    pixel_spacing_mm: tuple[float, float] | None = None
    laterality: str | None = None
    view_position: str | None = None
    manufacturer: str | None = None
    rescale_slope: float = 1.0
    rescale_intercept: float = 0.0
    exposure_mas: float | None = None
    exposure_time_ms: float | None = None
    kvp: float | None = None
    transfer_syntax_uid: str | None = None
    number_of_frames: int = 1

    def __post_init__(self) -> None:
        if self.rows <= 0 or self.columns <= 0:
            raise ValueError("Image dimensions must be positive")
        if self.number_of_frames != 1:
            raise ValueError("ImageFrame represents exactly one 2D frame")
        if self.pixel_spacing_mm is not None:
            if len(self.pixel_spacing_mm) != 2 or any(
                not np.isfinite(value) or value <= 0 for value in self.pixel_spacing_mm
            ):
                raise ValueError("Pixel spacing must contain two positive finite values")


@dataclass(frozen=True)
class ImageFrame:
    pixels: np.ndarray
    metadata: ImageMetadata
    provenance: ImageProvenance
    source_warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        pixels = np.asarray(self.pixels)
        if pixels.ndim != 2:
            raise ValueError("Only single-frame 2D images are supported")
        if pixels.shape != (self.metadata.rows, self.metadata.columns):
            raise ValueError("Pixel matrix shape does not match DICOM metadata")
        if not np.issubdtype(pixels.dtype, np.number):
            raise ValueError("Pixels must have a numeric dtype")
        immutable = np.array(pixels, copy=True)
        immutable.setflags(write=False)
        object.__setattr__(self, "pixels", immutable)

    @property
    def evidence_class(self) -> EvidenceClass:
        return self.provenance.evidence_class

    @property
    def fingerprint_sha256(self) -> str:
        digest = hashlib.sha256()
        digest.update(self.pixels.tobytes(order="C"))
        digest.update(str(self.pixels.shape).encode("ascii"))
        digest.update(str(self.pixels.dtype).encode("ascii"))
        return digest.hexdigest()

    def public_metadata(self) -> dict[str, object]:
        """Return technical metadata only; patient and study identifiers are never retained."""
        return {
            "modality": self.metadata.modality,
            "rows": self.metadata.rows,
            "columns": self.metadata.columns,
            "photometric_interpretation": self.metadata.photometric_interpretation,
            "bits_stored": self.metadata.bits_stored,
            "pixel_spacing_mm": self.metadata.pixel_spacing_mm,
            "laterality": self.metadata.laterality,
            "view_position": self.metadata.view_position,
            "manufacturer": self.metadata.manufacturer,
            "rescale_slope": self.metadata.rescale_slope,
            "rescale_intercept": self.metadata.rescale_intercept,
            "exposure_mas": self.metadata.exposure_mas,
            "exposure_time_ms": self.metadata.exposure_time_ms,
            "kvp": self.metadata.kvp,
            "transfer_syntax_uid": self.metadata.transfer_syntax_uid,
            "number_of_frames": self.metadata.number_of_frames,
        }
