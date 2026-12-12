"""Lossless persistence for derived 2D pixel representations.

Arrays are stored as content-addressed NPY artifacts. The manifest contains
relative paths and non-identifying source hashes only; no DICOM paths, UIDs or
patient-level identifiers are written.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import tempfile
from typing import TYPE_CHECKING, Any, Sequence

import numpy as np

if TYPE_CHECKING:
    from oncoprecision.pipeline import StructuredImageOutput


PIXEL_ARTIFACT_SCHEMA_VERSION = "1.0"


def _array_sha256(array: np.ndarray) -> str:
    contiguous = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(contiguous.dtype.str.encode("ascii"))
    digest.update(repr(tuple(int(value) for value in contiguous.shape)).encode("ascii"))
    digest.update(contiguous.tobytes(order="C"))
    return digest.hexdigest()


def _write_npy_atomic(path: Path, array: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".pixel-artifact-",
        suffix=".npy.tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            np.save(stream, np.ascontiguousarray(array), allow_pickle=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            temporary.unlink(missing_ok=True)
        finally:
            raise


def persist_pixel_representations(
    images: Sequence[StructuredImageOutput],
    output_directory: str | Path,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Persist stored and modality-domain arrays without lossy conversion.

    Returns a content-hash to relative-path lookup for the structured research
    output and a standalone JSON-serializable artifact manifest.
    """
    output_root = Path(output_directory)
    paths_by_digest: dict[str, str] = {}
    records: list[dict[str, Any]] = []

    for image in images:
        for representation in (image.stored_pixels, image.modality_pixels):
            array = np.asarray(representation.pixels)
            if array.ndim != 2:
                raise ValueError("AIME pixel artifacts must be two-dimensional arrays.")
            if array.dtype.hasobject:
                raise ValueError("Object-dtype pixel arrays cannot be persisted.")
            if str(array.dtype) != representation.dtype:
                raise ValueError("Pixel representation dtype metadata does not match its array.")
            if tuple(int(value) for value in array.shape) != representation.shape:
                raise ValueError("Pixel representation shape metadata does not match its array.")

            digest = _array_sha256(array)
            if digest != representation.pixel_sha256:
                raise ValueError("Pixel representation SHA-256 does not match its array.")

            relative_path = f"pixel_representations/{digest}.npy"
            target = output_root / relative_path
            if digest not in paths_by_digest:
                _write_npy_atomic(target, array)
                paths_by_digest[digest] = relative_path
            elif paths_by_digest[digest] != relative_path:
                raise ValueError("Conflicting paths for one pixel content hash.")

            records.append({
                "image_internal_id": image.image_internal_id,
                "source_file_sha256": image.source_file_sha256,
                "representation_id": representation.representation_id,
                "name": representation.name,
                "input_representation_id": representation.input_representation_id,
                "transform_name": representation.transform_name,
                "algorithm_version": representation.algorithm_version,
                "parameters": representation.parameters,
                "dtype": representation.dtype,
                "shape": list(representation.shape),
                "pixel_sha256": digest,
                "artifact_relative_path": relative_path,
                "storage_format": "NumPy NPY; lossless; allow_pickle=False",
            })

    records.sort(key=lambda item: (
        item["image_internal_id"],
        item["name"],
        item["pixel_sha256"],
    ))
    manifest = {
        "schema_version": PIXEL_ARTIFACT_SCHEMA_VERSION,
        "storage_format": "NumPy NPY; lossless; allow_pickle=False",
        "image_count": len(images),
        "representation_count": len(records),
        "unique_artifact_count": len(paths_by_digest),
        "artifacts": records,
        "limitations": [
            "NPY artifacts persist the decoded/derived arrays exactly; they do not replace or modify the original DICOM source files.",
            "Content-addressed names contain pixel-array hashes only and are not anonymization evidence.",
            "Pseudonymized image identifiers remain linkable within the controlled research dataset.",
        ],
    }
    return paths_by_digest, manifest
