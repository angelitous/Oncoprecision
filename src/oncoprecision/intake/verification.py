"""Independent verification of persisted dataset-intake run artifacts.

The verifier intentionally consumes only files below a run directory. It does not
re-run DICOM parsing, image processing, governance admission or scanner/QC stages.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path, PureWindowsPath
from typing import Any, Iterable, Mapping

import numpy as np

from oncoprecision.intake.artifacts import _array_sha256


RUN_INTEGRITY_SCHEMA_VERSION = "1.0"
SUPPORTED_DATASET_SCHEMA_VERSION = "1.0"
SUPPORTED_PIXEL_SCHEMA_VERSION = "1.0"
SUPPORTED_DOSSIER_SCHEMA_VERSION = "1.0"
SUPPORTED_REPORT_SCHEMA_VERSION = "1.0"
INTEGRITY_MANIFEST_NAME = "run_integrity_manifest.json"
REPORT_NAME = "intake_report.json"
_REQUIRED_JSON_ARTIFACTS = (
    "dataset_manifest.json",
    "governance_report.json",
    "dataset_validation.json",
    "pixel_representation_manifest.json",
    "scanner_registry.json",
    "study_dossiers_manifest.json",
    "research_output.json",
)
_SHA256_LENGTH = 64


class VerificationIssue(ValueError):
    """A sanitized verification issue with a stable public reason code."""

    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


def _is_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == _SHA256_LENGTH
        and all(character in "0123456789abcdef" for character in value)
    )


def _canonical_bytes(value: object) -> bytes:
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, OverflowError) as exc:
        raise VerificationIssue("ARTIFACT_INVALID") from exc


def canonical_json_sha256(value: object) -> str:
    """Return SHA-256 over the repository's canonical JSON encoding."""
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def sha256_file(path: str | Path) -> str:
    """Hash a file in bounded memory without exposing its path in errors."""
    digest = hashlib.sha256()
    try:
        with Path(path).open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise VerificationIssue("ARTIFACT_MISSING") from exc
    return digest.hexdigest()


def safe_resolve_run_artifact(run_dir: str | Path, relative_path: str) -> Path:
    """Resolve an artifact only when it is a regular in-root, non-symlink file."""
    if (
        not isinstance(relative_path, str)
        or not relative_path
        or "\x00" in relative_path
        or "\\" in relative_path
    ):
        raise VerificationIssue("RUN_ARTIFACT_PATH_INVALID")
    relative = Path(relative_path)
    windows = PureWindowsPath(relative_path)
    if (
        relative.is_absolute()
        or windows.is_absolute()
        or windows.root
        or windows.drive
        or ":" in relative_path
        or ".." in relative.parts
        or relative == Path(".")
    ):
        raise VerificationIssue("RUN_ARTIFACT_PATH_INVALID")
    try:
        root = Path(run_dir).resolve(strict=True)
        candidate = root / relative
        current = root
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise VerificationIssue("RUN_ARTIFACT_PATH_INVALID")
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except VerificationIssue:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise VerificationIssue("ARTIFACT_MISSING") from exc
    if not resolved.is_file():
        raise VerificationIssue("RUN_ARTIFACT_PATH_INVALID")
    if resolved.suffix.lower() not in {".json", ".npy"}:
        raise VerificationIssue("RUN_ARTIFACT_PATH_INVALID")
    return resolved


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise VerificationIssue("ARTIFACT_INVALID")
        result[key] = value
    return result


def _load_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=lambda _: (_ for _ in ()).throw(
                VerificationIssue("ARTIFACT_INVALID")
            ),
        )
    except VerificationIssue:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise VerificationIssue("ARTIFACT_INVALID") from exc
    if not isinstance(payload, dict):
        raise VerificationIssue("ARTIFACT_INVALID")
    return payload


def _report_base(report: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in report.items()
        if key not in {"generated_utc", "integrity_manifest_sha256", "report_sha256"}
    }


def _normalize_json_artifact(value: Any) -> Any:
    """Remove timestamp-only fields so equivalent runs have stable JSON digests."""
    if isinstance(value, dict):
        return {
            key: _normalize_json_artifact(item)
            for key, item in value.items()
            if key not in {"created_utc", "generated_utc"}
        }
    if isinstance(value, list):
        return [_normalize_json_artifact(item) for item in value]
    return value


def _dataset_manifest_hash(manifest: Mapping[str, Any]) -> str:
    payload = {
        key: value
        for key, value in manifest.items()
        if key not in {"created_utc", "manifest_sha256"}
    }
    return canonical_json_sha256(payload)


def _dossier_hash(dossier: Mapping[str, Any]) -> str:
    payload = {
        key: value
        for key, value in dossier.items()
        if key not in {"generated_utc", "dossier_sha256"}
    }
    return canonical_json_sha256(payload)


def _report_hash(report: Mapping[str, Any]) -> str:
    payload = {
        key: value
        for key, value in report.items()
        if key not in {"generated_utc", "report_sha256"}
    }
    return canonical_json_sha256(payload)


class _Collector:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []
        self.reason_codes: set[str] = set()
        self.verified_artifacts: set[str] = set()

    def pass_check(
        self,
        check_id: str,
        message: str,
        artifact_path: str | None = None,
    ) -> None:
        self.checks.append({
            "check_id": check_id,
            "status": "PASS",
            "message": message,
        })
        if artifact_path is not None:
            self.verified_artifacts.add(artifact_path)

    @property
    def verified_artifact_count(self) -> int:
        return len(self.verified_artifacts)

    def warn(self, check_id: str, reason_code: str, message: str) -> None:
        self.reason_codes.add(reason_code)
        self.checks.append({
            "check_id": check_id,
            "status": "WARNING",
            "reason_code": reason_code,
            "message": message,
        })

    def fail(self, check_id: str, reason_code: str, message: str) -> None:
        self.reason_codes.add(reason_code)
        self.checks.append({
            "check_id": check_id,
            "status": "FAIL",
            "reason_code": reason_code,
            "message": message,
        })

    @property
    def failed_check_count(self) -> int:
        return sum(item["status"] == "FAIL" for item in self.checks)

    @property
    def warning_count(self) -> int:
        return sum(item["status"] == "WARNING" for item in self.checks)


def _safe_json(run_dir: Path, relative_path: str, collector: _Collector) -> dict[str, Any] | None:
    try:
        path = safe_resolve_run_artifact(run_dir, relative_path)
        if path.suffix.lower() != ".json":
            raise VerificationIssue("RUN_ARTIFACT_PATH_INVALID")
        return _load_json(path)
    except VerificationIssue as exc:
        collector.fail(
            f"json:{relative_path}",
            exc.reason_code,
            "A required JSON artifact is missing, unsafe or invalid.",
        )
        return None


def _check_schema(
    value: Mapping[str, Any] | None,
    expected: str,
    check_id: str,
    collector: _Collector,
) -> bool:
    if value is None:
        return False
    schema = value.get("schema_version")
    if schema != expected:
        collector.fail(
            check_id,
            "UNSUPPORTED_SCHEMA",
            "An artifact uses an unsupported schema version.",
        )
        return False
    return True


def _source_content_hash(entries: Iterable[Mapping[str, Any]]) -> str:
    digest = hashlib.sha256()
    for entry in sorted(entries, key=lambda item: str(item.get("file_sha256", ""))):
        file_hash = entry.get("file_sha256")
        file_size = entry.get("file_size_bytes")
        if not _is_sha256(file_hash) or not isinstance(file_size, int) or file_size < 0:
            raise VerificationIssue("DATASET_MANIFEST_INVALID")
        digest.update(file_hash.encode("ascii"))
        digest.update(str(file_size).encode("ascii"))
    return digest.hexdigest()


def _verify_dataset_manifest(
    manifest: Mapping[str, Any],
    collector: _Collector,
) -> dict[str, Any] | None:
    if not _check_schema(manifest, SUPPORTED_DATASET_SCHEMA_VERSION, "dataset-schema", collector):
        return None
    try:
        entries = manifest["entries"]
        if not isinstance(entries, list):
            raise VerificationIssue("DATASET_MANIFEST_INVALID")
        file_count = manifest["file_count"]
        unique_count = manifest["unique_content_count"]
        if (
            not isinstance(file_count, int)
            or isinstance(file_count, bool)
            or not isinstance(unique_count, int)
            or isinstance(unique_count, bool)
            or unique_count != len(entries)
            or file_count < unique_count
        ):
            raise VerificationIssue("DATASET_MANIFEST_INVALID")
        seen: set[str] = set()
        duplicate_total = 0
        studies: dict[str, str | None] = {}
        series: dict[str, str | None] = {}
        instances: dict[str, str] = {}
        for entry in entries:
            if not isinstance(entry, dict):
                raise VerificationIssue("DATASET_MANIFEST_INVALID")
            content_hash = entry.get("file_sha256")
            size = entry.get("file_size_bytes")
            duplicate_count = entry.get("duplicate_count")
            if (
                not _is_sha256(content_hash)
                or content_hash in seen
                or not isinstance(size, int)
                or isinstance(size, bool)
                or size < 0
                or not isinstance(duplicate_count, int)
                or isinstance(duplicate_count, bool)
                or duplicate_count < 1
            ):
                raise VerificationIssue("DATASET_MANIFEST_INVALID")
            seen.add(content_hash)
            duplicate_total += duplicate_count
            patient_id = entry.get("patient_internal_id")
            study_id = entry.get("study_internal_id")
            series_id = entry.get("series_internal_id")
            instance_id = entry.get("instance_internal_id")
            if study_id:
                previous = studies.setdefault(str(study_id), patient_id)
                if previous != patient_id:
                    raise VerificationIssue("DANGLING_REFERENCE")
            if series_id:
                previous_study = series.setdefault(str(series_id), study_id)
                if previous_study != study_id:
                    raise VerificationIssue("DANGLING_REFERENCE")
            if instance_id:
                previous_hash = instances.setdefault(str(instance_id), content_hash)
                if previous_hash != content_hash:
                    raise VerificationIssue("DANGLING_REFERENCE")
        if duplicate_total != file_count:
            raise VerificationIssue("DATASET_MANIFEST_INVALID")
        source_hash = _source_content_hash(entries)
        if source_hash != manifest.get("source_content_sha256"):
            raise VerificationIssue("DATASET_MANIFEST_INVALID")
        if _dataset_manifest_hash(manifest) != manifest.get("manifest_sha256"):
            raise VerificationIssue("DATASET_MANIFEST_INVALID")
        collector.pass_check(
            "dataset-manifest",
            "Dataset manifest counts, source digest and canonical hash are consistent.",
            "dataset_manifest.json",
        )
        return {
            "dataset_id": manifest.get("dataset_id"),
            "file_count": file_count,
            "unique_content_count": unique_count,
            "duplicate_file_count": file_count - unique_count,
            "entries_by_hash": {item["file_sha256"]: item for item in entries},
            "source_content_sha256": source_hash,
            "manifest_sha256": manifest.get("manifest_sha256"),
        }
    except VerificationIssue as exc:
        collector.fail("dataset-manifest", exc.reason_code, "Dataset manifest integrity or hierarchy validation failed.")
    except (KeyError, TypeError, ValueError, OverflowError):
        collector.fail("dataset-manifest", "DATASET_MANIFEST_INVALID", "Dataset manifest integrity or hierarchy validation failed.")
    return None


def _verify_pixel_artifacts(
    run_dir: Path,
    pixel_manifest: Mapping[str, Any],
    images: list[Any],
    dataset_index: Mapping[str, Any] | None,
    collector: _Collector,
) -> dict[str, dict[str, Any]]:
    if not _check_schema(pixel_manifest, SUPPORTED_PIXEL_SCHEMA_VERSION, "pixel-schema", collector):
        return {}
    records = pixel_manifest.get("artifacts")
    if not isinstance(records, list):
        collector.fail("pixel-manifest", "ARTIFACT_INVALID", "Pixel representation manifest is invalid.")
        return {}
    image_index = {
        item.get("image_internal_id"): item
        for item in images if isinstance(item, dict) and item.get("image_internal_id")
    }
    verified: dict[str, dict[str, Any]] = {}
    paths_by_digest: dict[str, str] = {}
    seen_pairs: set[tuple[str, str]] = set()
    for record in records:
        if not isinstance(record, dict):
            collector.fail("pixel-record", "ARTIFACT_INVALID", "A pixel representation entry is invalid.")
            continue
        digest = record.get("pixel_sha256")
        relative_path = record.get("artifact_relative_path")
        image_id = record.get("image_internal_id")
        representation_id = record.get("representation_id")
        source_hash = record.get("source_file_sha256")
        pair = (str(image_id), str(representation_id))
        if (
            not _is_sha256(digest)
            or not isinstance(relative_path, str)
            or relative_path != f"pixel_representations/{digest}.npy"
            or not isinstance(image_id, str)
            or not isinstance(representation_id, str)
            or pair in seen_pairs
            or not _is_sha256(source_hash)
            or (dataset_index is not None and source_hash not in dataset_index["entries_by_hash"])
        ):
            collector.fail("pixel-reference", "DANGLING_REFERENCE", "A pixel representation has an invalid source or identity reference.")
            continue
        seen_pairs.add(pair)
        paths_by_digest[digest] = relative_path
        image = image_index.get(image_id)
        if image is None:
            collector.fail("pixel-image-reference", "DANGLING_REFERENCE", "A pixel representation references an unknown image.")
            continue
        if image.get("source_file_sha256") != source_hash:
            collector.fail("pixel-source-reference", "DANGLING_REFERENCE", "Pixel and image source-file references differ.")
            continue
        if dataset_index is not None:
            source_entry = dataset_index["entries_by_hash"].get(source_hash)
            if source_entry is None or any(
                image.get(field) != source_entry.get(field)
                for field in ("patient_internal_id", "study_internal_id", "series_internal_id")
            ):
                collector.fail("pixel-identity-reference", "DANGLING_REFERENCE", "Image pseudonyms differ from the source manifest entry.")
                continue
        image_reps = image.get("representations", [])
        if not isinstance(image_reps, list):
            collector.fail("pixel-representation-reference", "ARTIFACT_INVALID", "Image representation metadata is invalid.")
            continue
        reference = next(
            (item for item in image_reps if isinstance(item, dict) and item.get("representation_id") == representation_id),
            None,
        )
        if reference is None:
            collector.fail("pixel-representation-reference", "DANGLING_REFERENCE", "A pixel representation is absent from its image dossier.")
            continue
        fields = (
            "pixel_sha256", "dtype", "shape", "input_representation_id",
            "transform_name", "algorithm_version", "parameters",
            "artifact_relative_path",
        )
        if any(record.get(key) != reference.get(key) for key in fields):
            collector.fail("pixel-representation-metadata", "DANGLING_REFERENCE", "Pixel metadata differs from its serialized image representation.")
            continue
        try:
            artifact = safe_resolve_run_artifact(run_dir, relative_path)
            if artifact.suffix.lower() != ".npy":
                raise VerificationIssue("RUN_ARTIFACT_PATH_INVALID")
            with artifact.open("rb") as stream:
                array = np.load(stream, allow_pickle=False)
            if not isinstance(array, np.ndarray) or array.dtype.hasobject or array.ndim != 2:
                raise VerificationIssue("PIXEL_ARTIFACT_INVALID")
            declared_shape = record.get("shape")
            declared_dtype = record.get("dtype")
            if (
                not isinstance(declared_shape, list)
                or list(array.shape) != declared_shape
                or str(array.dtype) != declared_dtype
            ):
                raise VerificationIssue("PIXEL_ARTIFACT_INVALID")
            if _array_sha256(array) != digest:
                raise VerificationIssue("PIXEL_HASH_MISMATCH")
            verified[relative_path] = record
            collector.pass_check(
                "pixel-array",
                "A persisted NPY array matches its declared dtype, shape and pixel digest.",
                relative_path,
            )
        except VerificationIssue as exc:
            collector.fail("pixel-array", exc.reason_code, "A pixel artifact is missing, unsafe, incompatible or has a digest mismatch.")
        except (OSError, ValueError, TypeError, EOFError, MemoryError):
            collector.fail("pixel-array", "PIXEL_ARTIFACT_INVALID", "A pixel artifact is missing, unsafe, incompatible or has a digest mismatch.")
    expected_pairs = {
        (image_id, representation.get("representation_id"))
        for image_id, image in image_index.items()
        for representation in image.get("representations", [])
        if isinstance(representation, dict)
        and isinstance(representation.get("representation_id"), str)
    }
    if seen_pairs != expected_pairs:
        collector.fail("pixel-representation-coverage", "DANGLING_REFERENCE", "Not every declared image representation has exactly one persisted pixel artifact.")
    expected_representation_count = pixel_manifest.get("representation_count")
    expected_image_count = pixel_manifest.get("image_count")
    expected_unique_count = pixel_manifest.get("unique_artifact_count")
    if (
        expected_representation_count != len(records)
        or expected_image_count != len(image_index)
        or expected_unique_count != len(set(paths_by_digest.values()))
    ):
        collector.fail("pixel-manifest-counts", "ARTIFACT_INVALID", "Pixel representation manifest counts are inconsistent.")
    else:
        collector.pass_check("pixel-manifest-counts", "Pixel representation and unique artifact counts are consistent.")
    return verified


def _verify_dossiers(
    run_dir: Path,
    dossier_manifest: Mapping[str, Any],
    dataset_index: Mapping[str, Any] | None,
    scanner_registry: Mapping[str, Any] | None,
    collector: _Collector,
) -> tuple[list[dict[str, Any]], set[str]]:
    if not _check_schema(dossier_manifest, SUPPORTED_DOSSIER_SCHEMA_VERSION, "dossier-manifest-schema", collector):
        return [], set()
    records = dossier_manifest.get("dossiers")
    if not isinstance(records, list):
        collector.fail("dossier-manifest", "ARTIFACT_INVALID", "Study dossier manifest is invalid.")
        return [], set()
    scanner_profiles: dict[str, dict[str, Any]] = {}
    if isinstance(scanner_registry, dict) and isinstance(scanner_registry.get("profiles"), list):
        scanner_profiles = {
            item.get("scanner_profile_id"): item
            for item in scanner_registry["profiles"]
            if isinstance(item, dict) and item.get("scanner_profile_id")
        }
    dossiers: list[dict[str, Any]] = []
    referenced_source_hashes: set[str] = set()
    dossier_ids: set[str] = set()
    artifact_paths: set[str] = set()
    for record in records:
        if not isinstance(record, dict):
            collector.fail("dossier-record", "ARTIFACT_INVALID", "A study dossier index entry is invalid.")
            continue
        dossier_id = record.get("dossier_id")
        relative_path = record.get("artifact")
        if (
            not isinstance(dossier_id, str)
            or dossier_id in dossier_ids
            or not isinstance(relative_path, str)
            or not relative_path.startswith("study_dossiers/")
            or not relative_path.endswith(".json")
            or relative_path in artifact_paths
        ):
            collector.fail("dossier-reference", "DANGLING_REFERENCE", "Study dossier identity or artifact reference is invalid.")
            continue
        dossier_ids.add(dossier_id)
        artifact_paths.add(relative_path)
        try:
            path = safe_resolve_run_artifact(run_dir, relative_path)
            dossier = _load_json(path)
        except VerificationIssue as exc:
            collector.fail("dossier-artifact", exc.reason_code, "A study dossier artifact is missing, unsafe or invalid.")
            continue
        if dossier.get("schema_version") != SUPPORTED_DOSSIER_SCHEMA_VERSION:
            collector.fail("dossier-schema", "UNSUPPORTED_SCHEMA", "A study dossier uses an unsupported schema.")
            continue
        if dossier.get("dossier_id") != dossier_id or _dossier_hash(dossier) != dossier.get("dossier_sha256"):
            collector.fail("dossier-hash", "DOSSIER_HASH_MISMATCH", "A study dossier identity or canonical digest is inconsistent.")
            continue
        if dossier.get("dossier_sha256") != record.get("dossier_sha256"):
            collector.fail("dossier-index-hash", "DOSSIER_HASH_MISMATCH", "Study dossier hash differs from its dossier manifest.")
            continue
        source_files = dossier.get("source_files")
        images = dossier.get("images")
        if not isinstance(source_files, list) or not isinstance(images, list):
            collector.fail("dossier-payload", "ARTIFACT_INVALID", "Study dossier structure is invalid.")
            continue
        local_hashes: list[str] = []
        local_processing_statuses: Counter[str] = Counter()
        image_ids_by_source = {
            image["source_file_sha256"]: image["image_internal_id"]
            for image in images
            if isinstance(image, dict)
            and isinstance(image.get("source_file_sha256"), str)
            and isinstance(image.get("image_internal_id"), str)
        }
        for source in source_files:
            if not isinstance(source, dict):
                collector.fail("dossier-source", "ARTIFACT_INVALID", "A dossier source record is invalid.")
                continue
            file_hash = source.get("file_sha256")
            if (
                not _is_sha256(file_hash)
                or (dataset_index is not None and file_hash not in dataset_index["entries_by_hash"])
                or file_hash in referenced_source_hashes
            ):
                collector.fail("dossier-source-reference", "DANGLING_REFERENCE", "A dossier source reference is missing or duplicated.")
                continue
            referenced_source_hashes.add(file_hash)
            local_hashes.append(file_hash)
            processing = source.get("processing")
            if not isinstance(processing, dict):
                collector.fail("dossier-processing", "ARTIFACT_INVALID", "A source file is missing its processing disposition.")
            else:
                processing_status = processing.get("processing_status")
                if (
                    processing.get("file_sha256") != file_hash
                    or not isinstance(processing_status, str)
                    or not processing_status
                    or any(
                        processing.get(field) != source.get(field)
                        for field in (
                            "intake_status", "patient_internal_id", "study_internal_id",
                            "series_internal_id", "instance_internal_id",
                        )
                    )
                    or processing.get("image_internal_id") != image_ids_by_source.get(file_hash)
                ):
                    collector.fail("dossier-processing", "DANGLING_REFERENCE", "A source file processing record differs from its dossier source record.")
                else:
                    local_processing_statuses[processing_status] += 1
            if dataset_index is not None:
                entry = dataset_index["entries_by_hash"][file_hash]
                if any(
                    source.get(field) != entry.get(field)
                    for field in ("patient_internal_id", "study_internal_id", "series_internal_id", "instance_internal_id")
                ) or any(
                    dossier.get(field) != entry.get(field)
                    for field in ("patient_internal_id", "study_internal_id")
                ):
                    collector.fail("dossier-identity", "DANGLING_REFERENCE", "Dossier identity linkage differs from the dataset manifest.")
        lineage = dossier.get("lineage", {})
        if not isinstance(lineage, dict) or sorted(local_hashes) != lineage.get("source_file_sha256s"):
            collector.fail("dossier-lineage", "DANGLING_REFERENCE", "Dossier source lineage is inconsistent.")
        if dossier.get("processing_summary") != dict(local_processing_statuses):
            collector.fail("dossier-processing-summary", "DANGLING_REFERENCE", "Dossier processing summary differs from its per-file dispositions.")
        if dataset_index is not None and any(
            dossier.get(field) != expected
            for field, expected in (
                ("dataset_id", dataset_index["dataset_id"]),
                ("source_manifest_sha256", dataset_index["manifest_sha256"]),
                ("source_content_sha256", dataset_index["source_content_sha256"]),
            )
        ):
            collector.fail("dossier-dataset-reference", "DANGLING_REFERENCE", "Dossier dataset or source-manifest references are inconsistent.")
        derived_hashes: set[str] = set()
        for image in images:
            if not isinstance(image, dict):
                collector.fail("dossier-image", "ARTIFACT_INVALID", "A dossier image record is invalid.")
                continue
            source_hash = image.get("source_file_sha256")
            if source_hash not in local_hashes:
                collector.fail("dossier-image-source", "DANGLING_REFERENCE", "A dossier image references a source outside its dossier.")
            scanner_id = image.get("scanner_profile_id")
            if scanner_id is not None and scanner_id not in scanner_profiles:
                collector.fail("dossier-scanner-reference", "DANGLING_REFERENCE", "A dossier references an unknown scanner profile.")
            if scanner_id is not None and scanner_id not in dossier.get("scanner_profile_refs", []):
                collector.fail("dossier-scanner-index", "DANGLING_REFERENCE", "Dossier scanner references do not include an image's scanner profile.")
            representations = image.get("representations", [])
            for representation in representations if isinstance(representations, list) else []:
                if isinstance(representation, dict) and _is_sha256(representation.get("pixel_sha256")):
                    derived_hashes.add(representation["pixel_sha256"])
        if sorted(derived_hashes) != lineage.get("derived_pixel_sha256s"):
            collector.fail("dossier-pixel-lineage", "DANGLING_REFERENCE", "Dossier derived-pixel lineage is inconsistent.")
        if (
            record.get("source_file_count") != len(source_files)
            or record.get("image_count") != len(images)
            or record.get("qc_status") != (dossier.get("qc") or {}).get("status")
        ):
            collector.fail("dossier-index-counts", "ARTIFACT_INVALID", "Study dossier summary differs from its manifest.")
        else:
            dossiers.append(dossier)
            collector.pass_check(
                "study-dossier",
                "A study dossier, its source links and canonical hash are consistent.",
                relative_path,
            )
    if dossier_manifest.get("dossier_count") != len(records):
        collector.fail("dossier-count", "ARTIFACT_INVALID", "Study dossier manifest count is inconsistent.")
    return dossiers, referenced_source_hashes


def _verify_source_directory(
    source_dir: str | Path,
    dataset_index: Mapping[str, Any],
    collector: _Collector,
) -> str:
    try:
        root = Path(source_dir).resolve(strict=True)
        if not root.is_dir():
            raise OSError
        observed: dict[tuple[str, int], int] = {}
        for path in root.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            file_hash = sha256_file(path)
            size = path.stat().st_size
            observed[(file_hash, size)] = observed.get((file_hash, size), 0) + 1
    except (OSError, RuntimeError, VerificationIssue):
        collector.warn("source-directory", "SOURCE_DIR_NOT_VERIFIABLE", "The supplied source directory could not be inspected.")
        return "NOT_VERIFIABLE"
    expected: dict[tuple[str, int], int] = {}
    for content_hash, entry in dataset_index["entries_by_hash"].items():
        key = (content_hash, int(entry["file_size_bytes"]))
        expected[key] = int(entry["duplicate_count"])
    if observed != expected:
        collector.fail("source-directory", "SOURCE_SET_MISMATCH", "The current source content inventory differs from the intake manifest.")
        return "MISMATCH"
    collector.pass_check("source-directory", "The source folder content inventory and duplicate multiplicities match the intake manifest.")
    return "MATCH"


def _verify_integrity_manifest(
    run_dir: Path,
    integrity_manifest: Mapping[str, Any],
    report: Mapping[str, Any],
    collector: _Collector,
) -> None:
    if integrity_manifest.get("schema_version") != RUN_INTEGRITY_SCHEMA_VERSION:
        collector.fail("run-integrity-schema", "UNSUPPORTED_SCHEMA", "Run integrity manifest schema is not supported.")
        return
    failures_before = collector.failed_check_count
    if (
        canonical_json_sha256({
            key: value for key, value in integrity_manifest.items() if key != "manifest_sha256"
        }) != integrity_manifest.get("manifest_sha256")
    ):
        collector.fail("run-integrity-hash", "ARTIFACT_HASH_MISMATCH", "Run integrity manifest self-digest is inconsistent.")
    if report.get("integrity_manifest_sha256") != integrity_manifest.get("manifest_sha256"):
        collector.fail("run-integrity-reference", "ARTIFACT_HASH_MISMATCH", "The intake report does not reference the stored integrity manifest.")
    artifacts = integrity_manifest.get("artifacts")
    report_artifacts = report.get("artifacts")
    if not isinstance(artifacts, list) or not isinstance(report_artifacts, list):
        collector.fail("run-integrity-artifacts", "ARTIFACT_INVALID", "Run artifact inventories are invalid.")
        return
    paths: set[str] = set()
    for item in artifacts:
        if not isinstance(item, dict):
            collector.fail("run-integrity-entry", "ARTIFACT_INVALID", "A run integrity entry is invalid.")
            continue
        relative_path = item.get("path")
        hash_mode = item.get("hash_mode")
        digest = item.get("sha256")
        artifact_type = item.get("artifact_type")
        expected_type = "NPY" if hash_mode == "FILE_BYTES" else "JSON"
        if (
            not isinstance(relative_path, str)
            or relative_path in paths
            or not _is_sha256(digest)
            or hash_mode not in {
                "FILE_BYTES",
                "CANONICAL_JSON",
                "CANONICAL_REPORT_BASE",
                "CANONICAL_RESEARCH_OUTPUT",
            }
            or artifact_type != expected_type
        ):
            collector.fail("run-integrity-entry", "ARTIFACT_INVALID", "A run integrity entry is invalid.")
            continue
        paths.add(relative_path)
        try:
            if hash_mode == "CANONICAL_REPORT_BASE":
                if relative_path != REPORT_NAME:
                    raise VerificationIssue("RUN_ARTIFACT_PATH_INVALID")
                actual_digest = canonical_json_sha256(_report_base(report))
            elif hash_mode == "CANONICAL_RESEARCH_OUTPUT":
                if relative_path != "research_output.json":
                    raise VerificationIssue("RUN_ARTIFACT_PATH_INVALID")
                artifact = safe_resolve_run_artifact(run_dir, relative_path)
                research_output = _load_json(artifact)
                research_output.pop("intake_report", None)
                actual_digest = canonical_json_sha256(
                    _normalize_json_artifact(research_output)
                )
            elif hash_mode == "CANONICAL_JSON":
                artifact = safe_resolve_run_artifact(run_dir, relative_path)
                if artifact.suffix.lower() != ".json":
                    raise VerificationIssue("RUN_ARTIFACT_PATH_INVALID")
                actual_digest = canonical_json_sha256(
                    _normalize_json_artifact(_load_json(artifact))
                )
            else:
                artifact = safe_resolve_run_artifact(run_dir, relative_path)
                if artifact.suffix.lower() != ".npy":
                    raise VerificationIssue("RUN_ARTIFACT_PATH_INVALID")
                actual_digest = sha256_file(artifact)
                if item.get("byte_size") != artifact.stat().st_size:
                    collector.fail("run-artifact-size", "ARTIFACT_HASH_MISMATCH", "A persisted artifact size differs from its integrity record.")
                    continue
            if actual_digest != digest:
                collector.fail("run-artifact-hash", "ARTIFACT_HASH_MISMATCH", "A persisted artifact differs from its integrity record.")
            else:
                collector.pass_check(
                    "run-artifact-hash",
                    "A persisted artifact matches its run integrity record.",
                    relative_path,
                )
        except VerificationIssue as exc:
            collector.fail("run-artifact-reference", exc.reason_code, "A persisted artifact is missing or has an unsafe path.")
        except (OSError, TypeError, ValueError):
            collector.fail("run-artifact-hash", "ARTIFACT_HASH_MISMATCH", "A persisted artifact differs from its integrity record.")
    if integrity_manifest.get("artifact_count") != len(artifacts):
        collector.fail("run-integrity-count", "ARTIFACT_INVALID", "Run integrity manifest artifact count is inconsistent.")
    expected_paths = {item for item in report_artifacts if item != INTEGRITY_MANIFEST_NAME}
    if paths != expected_paths:
        collector.fail("run-artifact-inventory", "DANGLING_REFERENCE", "The intake report and run integrity artifact inventories differ.")
    if collector.failed_check_count == failures_before:
        collector.pass_check(
            "run-integrity-manifest",
            "Run integrity manifest self-hash, report reference and artifact inventory are consistent.",
            INTEGRITY_MANIFEST_NAME,
        )


def build_run_integrity_manifest(
    run_dir: str | Path,
    artifact_paths: Iterable[str],
    report_base: Mapping[str, Any],
) -> dict[str, Any]:
    """Create a sidecar that binds persisted files and the final report's core payload."""
    root = Path(run_dir).resolve(strict=True)
    records: list[dict[str, Any]] = []
    unique_paths = sorted(set(artifact_paths))
    for relative_path in unique_paths:
        if relative_path == INTEGRITY_MANIFEST_NAME:
            continue
        if relative_path == REPORT_NAME:
            records.append({
                "path": REPORT_NAME,
                "artifact_type": "JSON",
                "hash_mode": "CANONICAL_REPORT_BASE",
                "sha256": canonical_json_sha256(_report_base(report_base)),
                "byte_size": None,
            })
            continue
        artifact = safe_resolve_run_artifact(root, relative_path)
        if relative_path == "research_output.json":
            research_output = _load_json(artifact)
            research_output.pop("intake_report", None)
            records.append({
                "path": relative_path,
                "artifact_type": "JSON",
                "hash_mode": "CANONICAL_RESEARCH_OUTPUT",
                "sha256": canonical_json_sha256(
                    _normalize_json_artifact(research_output)
                ),
                "byte_size": None,
            })
        elif artifact.suffix.lower() == ".json":
            records.append({
                "path": relative_path,
                "artifact_type": "JSON",
                "hash_mode": "CANONICAL_JSON",
                "sha256": canonical_json_sha256(
                    _normalize_json_artifact(_load_json(artifact))
                ),
                "byte_size": None,
            })
        else:
            records.append({
                "path": relative_path,
                "artifact_type": "NPY",
                "hash_mode": "FILE_BYTES",
                "sha256": sha256_file(artifact),
                "byte_size": artifact.stat().st_size,
            })
    payload: dict[str, Any] = {
        "schema_version": RUN_INTEGRITY_SCHEMA_VERSION,
        "artifact_count": len(records),
        "artifacts": records,
    }
    payload["manifest_sha256"] = canonical_json_sha256(payload)
    return payload


def verify_run(
    run_dir: str | Path,
    source_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Verify an already persisted run without processing any source DICOM."""
    collector = _Collector()
    limitations = [
        "SHA-256 consistency detects accidental corruption and partial tampering; an unsigned local manifest is not proof of authenticity against an actor able to rewrite every run artifact.",
        "Pixel-array hashes do not establish de-identification or privacy of image pixels.",
        "Verification does not assess research validity, physical equipment QA, diagnostic quality or clinical performance.",
    ]
    source_verification = "NOT_REQUESTED"
    try:
        root = Path(run_dir).resolve(strict=True)
        if not root.is_dir():
            raise OSError
    except (OSError, RuntimeError):
        collector.fail("run-directory", "RUN_DIR_NOT_VERIFIABLE", "The run directory is not accessible.")
        return _verification_report(collector, None, source_verification, limitations, "INCOMPLETE")

    report_path = root / REPORT_NAME
    if report_path.is_symlink() or not report_path.is_file():
        collector.fail("completion-marker", "RUN_REPORT_MISSING", "The final intake report is missing; the run is incomplete.")
        return _verification_report(collector, None, source_verification, limitations, "INCOMPLETE")
    try:
        report = _load_json(safe_resolve_run_artifact(root, REPORT_NAME))
    except VerificationIssue:
        collector.fail("completion-marker", "RUN_REPORT_INVALID", "The final intake report is invalid or unsafe.")
        return _verification_report(collector, None, source_verification, limitations, "FAILED")

    if report.get("schema_version") != SUPPORTED_REPORT_SCHEMA_VERSION:
        collector.fail("report-schema", "UNSUPPORTED_SCHEMA", "The intake report schema is not supported.")
        return _verification_report(collector, report, source_verification, limitations, "NOT_VERIFIABLE")
    if not _is_sha256(report.get("report_sha256")) or _report_hash(report) != report.get("report_sha256"):
        collector.fail("report-hash", "REPORT_HASH_MISMATCH", "The intake report canonical digest is inconsistent.")
    else:
        collector.pass_check(
            "report-hash",
            "The final intake report matches its canonical producer hash.",
            REPORT_NAME,
        )
    if report.get("run_status") not in {"COMPLETED", "COMPLETED_WITH_REVIEW", "COMPLETED_WITH_ABSTENTIONS"}:
        collector.fail("run-completion-state", "RUN_REPORT_INVALID", "The intake report does not declare a supported completion state.")

    loaded: dict[str, dict[str, Any] | None] = {}
    for relative_path in _REQUIRED_JSON_ARTIFACTS:
        loaded[relative_path] = _safe_json(root, relative_path, collector)
    dataset_manifest = loaded["dataset_manifest.json"]
    pixel_manifest = loaded["pixel_representation_manifest.json"]
    dossier_manifest = loaded["study_dossiers_manifest.json"]
    scanner_registry = loaded["scanner_registry.json"]
    governance_report = loaded["governance_report.json"]
    validation_report = loaded["dataset_validation.json"]
    research_output = loaded["research_output.json"]

    dataset_index = (
        _verify_dataset_manifest(dataset_manifest, collector)
        if dataset_manifest is not None else None
    )
    if dataset_index is not None:
        if report.get("source_manifest_sha256") != dataset_index["manifest_sha256"]:
            collector.fail("report-dataset-reference", "DANGLING_REFERENCE", "The intake report references a different dataset manifest.")
        if report.get("source_content_sha256") != dataset_index["source_content_sha256"]:
            collector.fail("report-source-reference", "DANGLING_REFERENCE", "The intake report references a different source content digest.")
        if report.get("dataset_id") != dataset_index["dataset_id"]:
            collector.fail("report-dataset-id", "DANGLING_REFERENCE", "Dataset identity differs between the intake report and manifest.")
    if validation_report is not None and dataset_index is not None:
        if (
            validation_report.get("manifest_sha256") != dataset_index["manifest_sha256"]
            or validation_report.get("file_count") != dataset_index["file_count"]
            or validation_report.get("unique_content_count") != dataset_index["unique_content_count"]
            or validation_report.get("duplicate_file_count") != dataset_index["duplicate_file_count"]
        ):
            collector.fail("dataset-validation-reference", "DANGLING_REFERENCE", "Dataset validation summary differs from the dataset manifest.")
        else:
            collector.pass_check("dataset-validation-reference", "Dataset validation references the persisted dataset manifest.")
    if governance_report is not None and validation_report is not None:
        admission = validation_report.get("admission_status")
        if admission not in {"ACCEPTED", "REJECTED", "REQUIRES_REVIEW"}:
            collector.fail("governance-state", "ARTIFACT_INVALID", "Dataset admission state is invalid.")
        else:
            collector.pass_check("governance-state", "Fail-closed governance state is explicitly recorded.")

    image_records: list[Any] = []
    if research_output is not None:
        images_value = research_output.get("images")
        image_records = images_value if isinstance(images_value, list) else []
        if not isinstance(images_value, list):
            collector.fail("research-images", "ARTIFACT_INVALID", "Research output image index is invalid.")
        if dataset_manifest is not None and research_output.get("manifest") != dataset_manifest:
            collector.fail("research-dataset-manifest", "DANGLING_REFERENCE", "Research output embeds a different dataset manifest.")
        if validation_report is not None and research_output.get("dataset_validation") != validation_report:
            collector.fail("research-validation", "DANGLING_REFERENCE", "Research output embeds a different dataset validation report.")
        nested_report = research_output.get("intake_report")
        if not isinstance(nested_report, dict) or nested_report != report:
            collector.fail("research-report", "DANGLING_REFERENCE", "Embedded intake report differs from the final persisted report.")
        if report.get("study_dossier_count") != len(research_output.get("study_dossiers", [])):
            collector.fail("report-dossier-count", "DANGLING_REFERENCE", "The intake report dossier count differs from research output.")

    if pixel_manifest is not None:
        _verify_pixel_artifacts(
            root, pixel_manifest, image_records, dataset_index, collector
        )

    dossiers: list[dict[str, Any]] = []
    dossier_source_hashes: set[str] = set()
    if dossier_manifest is not None:
        dossiers, dossier_source_hashes = _verify_dossiers(
            root, dossier_manifest, dataset_index, scanner_registry, collector
        )
    dossier_schema_unknown = any(
        item["status"] == "FAIL"
        and item.get("reason_code") == "UNSUPPORTED_SCHEMA"
        and item.get("check_id") in {"dossier-manifest-schema", "dossier-schema"}
        for item in collector.checks
    )
    if dataset_index is not None and dossier_manifest is not None and not dossier_schema_unknown:
        if dossier_source_hashes != set(dataset_index["entries_by_hash"]):
            collector.fail("dossier-source-coverage", "DANGLING_REFERENCE", "Study dossiers do not cover every unique source content hash exactly once.")
        else:
            collector.pass_check("dossier-source-coverage", "Every unique source content hash belongs to exactly one study dossier.")
    if report.get("study_dossier_count") != (dossier_manifest or {}).get("dossier_count"):
        collector.fail("report-dossier-count", "DANGLING_REFERENCE", "The intake report dossier count differs from the dossier manifest.")
    if dataset_index is not None and report.get("file_count") != dataset_index["file_count"]:
        collector.fail("report-file-count", "DANGLING_REFERENCE", "The intake report file count differs from the dataset manifest.")
    if dataset_index is not None and report.get("unique_content_count") != dataset_index["unique_content_count"]:
        collector.fail("report-unique-count", "DANGLING_REFERENCE", "The intake report unique-content count differs from the dataset manifest.")

    if dataset_index is not None and report.get("duplicate_file_count") != dataset_index["duplicate_file_count"]:
        collector.fail("report-duplicate-count", "DANGLING_REFERENCE", "The intake report duplicate count differs from the dataset manifest.")

    if research_output is not None:
        processing_results = research_output.get("file_processing_results")
        if not isinstance(processing_results, list):
            collector.fail("file-processing-index", "ARTIFACT_INVALID", "Research output file-processing results are invalid.")
        elif dataset_index is not None:
            processing_by_hash: dict[str, dict[str, Any]] = {}
            status_counts: Counter[str] = Counter()
            reason_counts: Counter[str] = Counter()
            for item in processing_results:
                if not isinstance(item, dict):
                    collector.fail("file-processing-record", "ARTIFACT_INVALID", "A file-processing record is invalid.")
                    continue
                file_hash = item.get("file_sha256")
                status = item.get("processing_status")
                reasons = item.get("reason_codes")
                if (
                    not _is_sha256(file_hash)
                    or file_hash not in dataset_index["entries_by_hash"]
                    or file_hash in processing_by_hash
                    or not isinstance(status, str)
                    or not status
                    or not isinstance(reasons, list)
                    or any(not isinstance(reason, str) for reason in reasons)
                ):
                    collector.fail("file-processing-reference", "DANGLING_REFERENCE", "A file-processing result has an invalid source or disposition.")
                    continue
                entry = dataset_index["entries_by_hash"][file_hash]
                if any(
                    item.get(field) != entry.get(field)
                    for field in (
                        "patient_internal_id", "study_internal_id",
                        "series_internal_id", "instance_internal_id",
                    )
                ):
                    collector.fail("file-processing-identity", "DANGLING_REFERENCE", "File-processing pseudonyms differ from the source manifest.")
                processing_by_hash[file_hash] = item
                status_counts[status] += 1
                reason_counts.update(reasons)
            if set(processing_by_hash) != set(dataset_index["entries_by_hash"]):
                collector.fail("file-processing-coverage", "DANGLING_REFERENCE", "Every unique source hash must have exactly one processing result.")
            if report.get("file_processing_status_counts") != dict(status_counts):
                collector.fail("report-processing-counts", "DANGLING_REFERENCE", "Report processing-disposition counts differ from persisted file results.")
            if report.get("reason_code_counts") != dict(sorted(reason_counts.items())):
                collector.fail("report-reason-counts", "DANGLING_REFERENCE", "Report reason-code counts differ from persisted file results.")
            dossier_processing: dict[str, dict[str, Any]] = {}
            for dossier in dossiers:
                for source_record in dossier.get("source_files", []):
                    if not isinstance(source_record, dict):
                        continue
                    file_hash = source_record.get("file_sha256")
                    processing = source_record.get("processing")
                    if isinstance(file_hash, str) and isinstance(processing, dict):
                        if file_hash in dossier_processing:
                            collector.fail("dossier-processing-coverage", "DANGLING_REFERENCE", "A source processing result appears in more than one dossier.")
                        dossier_processing[file_hash] = processing
            if not dossier_schema_unknown and dossier_processing != processing_by_hash:
                collector.fail("dossier-processing-reference", "DANGLING_REFERENCE", "Dossier per-file dispositions differ from the pipeline's file-processing index.")
        if report.get("aime_decoded_image_count") != len(image_records):
            collector.fail("report-image-count", "DANGLING_REFERENCE", "Report AIME image count differs from persisted image records.")
        if report.get("qc") != research_output.get("qc"):
            collector.fail("report-qc-reference", "DANGLING_REFERENCE", "Report QC result differs from the persisted aggregate QC report.")

    if isinstance(scanner_registry, dict):
        _check_schema(scanner_registry, "1.0", "scanner-registry-schema", collector)
    if isinstance(scanner_registry, dict) and isinstance(scanner_registry.get("profiles"), list):
        profile_records = scanner_registry["profiles"]
        if scanner_registry.get("scanner_profile_count") != sum(
            1 for item in profile_records if isinstance(item, dict) and item.get("scanner_profile_id") is not None
        ):
            collector.fail("scanner-registry-count", "ARTIFACT_INVALID", "Scanner registry profile count is inconsistent.")
        else:
            collector.pass_check("scanner-registry-count", "Scanner profile registry count is consistent.")

    if isinstance(scanner_registry, dict):
        profile_records = scanner_registry.get("profiles")
        if not isinstance(profile_records, list) or any(not isinstance(item, dict) for item in profile_records):
            collector.fail("scanner-registry-profiles", "ARTIFACT_INVALID", "Scanner profile registry structure is invalid.")
        else:
            profile_ids = [
                item["scanner_profile_id"] for item in profile_records
                if isinstance(item.get("scanner_profile_id"), str)
            ]
            unresolved_count = sum(1 for item in profile_records if item.get("scanner_profile_id") is None)
            if (
                scanner_registry.get("scanner_profile_count") != len(profile_ids)
                or len(profile_ids) != len(set(profile_ids))
                or scanner_registry.get("unresolved_image_count") != unresolved_count
            ):
                collector.fail("scanner-registry-counts", "ARTIFACT_INVALID", "Scanner profile and unresolved-image counts are inconsistent.")
            if report.get("scanner_class_count") != scanner_registry.get("scanner_profile_count"):
                collector.fail("report-scanner-count", "DANGLING_REFERENCE", "Report scanner-class count differs from the scanner registry.")
            if report.get("scanner_unresolved_image_count") != scanner_registry.get("unresolved_image_count"):
                collector.fail("report-scanner-unresolved-count", "DANGLING_REFERENCE", "Report unresolved-scanner count differs from the scanner registry.")

    integrity_reference = report.get("integrity_manifest_sha256")
    integrity_path = root / INTEGRITY_MANIFEST_NAME
    if integrity_path.is_symlink():
        collector.fail("run-integrity-path", "RUN_ARTIFACT_PATH_INVALID", "Run integrity manifest path is unsafe.")
    elif integrity_path.is_file():
        try:
            integrity_manifest = _load_json(safe_resolve_run_artifact(root, INTEGRITY_MANIFEST_NAME))
            _verify_integrity_manifest(root, integrity_manifest, report, collector)
            if integrity_reference is None:
                collector.fail("run-integrity-reference", "ARTIFACT_HASH_MISMATCH", "The intake report omits its integrity manifest reference.")
        except VerificationIssue as exc:
            collector.fail("run-integrity-manifest", exc.reason_code, "Run integrity manifest is missing, unsafe or invalid.")
    elif integrity_reference is not None:
        collector.fail("run-integrity-missing", "ARTIFACT_MISSING", "The referenced run integrity manifest is missing.")
    else:
        collector.warn(
            "run-integrity-legacy",
            "RUN_INTEGRITY_MANIFEST_MISSING",
            "This legacy run has no sidecar covering secondary persisted artifacts.",
        )
        limitations.append("Legacy run: secondary persisted artifacts are not covered by a run-integrity sidecar.")

    artifacts = report.get("artifacts")
    if not isinstance(artifacts, list) or any(not isinstance(item, str) for item in artifacts):
        collector.fail("report-artifacts", "ARTIFACT_INVALID", "The final intake report artifact list is invalid.")
    else:
        for relative_path in artifacts:
            try:
                safe_resolve_run_artifact(root, relative_path)
            except VerificationIssue as exc:
                if relative_path == INTEGRITY_MANIFEST_NAME and not integrity_path.exists() and integrity_reference is None:
                    continue
                collector.fail("report-artifact-path", exc.reason_code, "The final report references a missing or unsafe artifact.")
        if REPORT_NAME not in artifacts:
            collector.fail("report-self-reference", "DANGLING_REFERENCE", "The final intake report does not include itself in its artifact inventory.")

    if source_dir is not None and dataset_index is not None:
        source_verification = _verify_source_directory(source_dir, dataset_index, collector)
    elif source_dir is None:
        source_verification = "NOT_REQUESTED"
        collector.warn(
            "source-verification",
            "SOURCE_VERIFICATION_NOT_REQUESTED",
            "Internal run integrity was checked, but the current source folder was not compared.",
        )
        limitations.append("Original-source correspondence was not checked because --source-dir was not supplied.")

    failed_reason_codes = {
        item["reason_code"]
        for item in collector.checks
        if item["status"] == "FAIL" and item.get("reason_code")
    }
    has_unsupported_schema = "UNSUPPORTED_SCHEMA" in failed_reason_codes
    has_other_failure = bool(failed_reason_codes - {"UNSUPPORTED_SCHEMA"})
    if collector.failed_check_count and has_other_failure:
        status = "FAILED"
    elif collector.failed_check_count and has_unsupported_schema:
        status = "NOT_VERIFIABLE"
    elif collector.failed_check_count:
        status = "FAILED"
    elif source_verification == "NOT_VERIFIABLE":
        status = "NOT_VERIFIABLE"
    elif collector.warning_count:
        status = "VERIFIED_WITH_WARNINGS"
    else:
        status = "VERIFIED"
    return _verification_report(
        collector,
        report,
        source_verification,
        limitations,
        status,
    )


def _verification_report(
    collector: _Collector,
    intake_report: Mapping[str, Any] | None,
    source_verification: str,
    limitations: list[str],
    status_override: str | None = None,
) -> dict[str, Any]:
    if status_override is None:
        status = (
            "FAILED" if collector.failed_check_count else
            "VERIFIED_WITH_WARNINGS" if collector.warning_count else
            "VERIFIED"
        )
    else:
        status = status_override
    source_hash = None if intake_report is None else intake_report.get("source_manifest_sha256")
    run_id = f"run-{source_hash[:16]}" if _is_sha256(source_hash) else "run-unresolved"
    return {
        "schema_version": "1.0",
        "verification_status": status,
        "run_id": run_id,
        "source_verification": source_verification,
        "checks": collector.checks,
        "verified_artifact_count": collector.verified_artifact_count,
        "failed_check_count": collector.failed_check_count,
        "warning_count": collector.warning_count,
        "reason_codes": sorted(collector.reason_codes),
        "limitations": list(dict.fromkeys(limitations)),
    }
