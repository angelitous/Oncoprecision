"""Safe operator entry point for remote Mammo-MX audit.

Default mode is a non-destructive preflight: fetch only the pinned small Metadata.csv
and issue one-byte HTTP 206 probes against the thirteen ZIP endpoints. It does not
index ZIP members or fetch DICOM bytes.

Image processing requires the explicit --execute-audit flag, an ACCEPTED DatasetRecord,
a local protected identity key, external catalog/cache/journal/output locations, and
a bounded max-images-per-invocation. Repeated invocations resume from the external
append-only journal.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
from typing import Any, Sequence

from oncoprecision.datasets.mammo_mx import (
    COHORT_ARCHIVES,
    DATASET_ID,
    EXPECTED_VERSION,
    RECORD_ID,
)
from oncoprecision.datasets.mammo_mx_remote import (
    MammoMXRemoteError,
    MammoMXRemoteZipProvider,
    download_mammo_mx_metadata_csv,
    load_mammo_mx_archive_specs,
    load_mammo_mx_metadata_spec,
)
from oncoprecision.datasets.mammo_mx_remote_audit import (
    MammoMXRemoteAuditError,
    audit_mammo_mx_remote,
)
from oncoprecision.datasets.mammo_mx_remote_catalog import (
    MammoMXRemoteCatalog,
    MammoMXRemoteCatalogError,
)
from oncoprecision.datasets.streaming_assets import (
    BoundedAssetCache,
    StreamingAssetError,
)
from oncoprecision.governance.contracts import DatasetRecord


def _discover_project_root() -> Path | None:
    """Find the checkout root for editable installs and console-script invocations."""
    module_path = Path(__file__).resolve()
    working_directory = Path.cwd().resolve()
    candidates = (*module_path.parents, working_directory, *working_directory.parents)
    seen: set[Path] = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        if (
            (candidate / "pyproject.toml").is_file()
            and (candidate / "src" / "oncoprecision").is_dir()
        ):
            return candidate
    return None


_PROJECT_ROOT = _discover_project_root()


class RemoteAuditCommandError(ValueError):
    """Safe, reason-coded command failure; never includes secrets or raw identifiers."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _external_path(value: str | Path, code: str, *, directory: bool = False) -> Path:
    if _PROJECT_ROOT is None:
        raise RemoteAuditCommandError("PROJECT_CHECKOUT_ROOT_NOT_DISCOVERED")
    candidate = Path(value).expanduser().absolute()
    if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
        raise RemoteAuditCommandError(f"{code}_SYMLINK_REJECTED")
    try:
        candidate.relative_to(_PROJECT_ROOT)
    except ValueError:
        pass
    else:
        raise RemoteAuditCommandError(f"{code}_MUST_BE_OUTSIDE_REPOSITORY")
    if directory:
        candidate.mkdir(parents=True, exist_ok=True)
        resolved = candidate.resolve(strict=True)
    else:
        candidate.parent.mkdir(parents=True, exist_ok=True)
        resolved = candidate.parent.resolve(strict=True) / candidate.name
    try:
        resolved.relative_to(_PROJECT_ROOT)
    except ValueError:
        pass
    else:
        raise RemoteAuditCommandError(f"{code}_MUST_BE_OUTSIDE_REPOSITORY")
    if resolved.is_symlink():
        raise RemoteAuditCommandError(f"{code}_SYMLINK_REJECTED")
    if resolved.exists() and (resolved.is_dir() if not directory else not resolved.is_dir()):
        raise RemoteAuditCommandError(f"{code}_PATH_TYPE_INVALID")
    return resolved


def _load_dataset_record(path: str | Path) -> DatasetRecord:
    source = _external_path(path, "DATASET_RECORD")
    if not source.is_file():
        raise RemoteAuditCommandError("DATASET_RECORD_NOT_FOUND")
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
        record = DatasetRecord.from_dict(payload)
        record.validate()
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise RemoteAuditCommandError("DATASET_RECORD_INVALID") from exc
    if (
        record.dataset_id != DATASET_ID
        or record.version != EXPECTED_VERSION
        or record.admission_status.value != "ACCEPTED"
        or record.academic_research_use_gate != "PASS"
    ):
        raise RemoteAuditCommandError("DATASET_GOVERNANCE_ADMISSION_NOT_ACCEPTED")
    return record


def _load_identity_key(path: str | Path) -> bytes:
    source = _external_path(path, "IDENTITY_KEY")
    if not source.is_file():
        raise RemoteAuditCommandError("IDENTITY_KEY_FILE_NOT_FOUND")
    try:
        if os.name != "nt":
            mode = stat.S_IMODE(source.stat().st_mode)
            if mode & 0o077:
                raise RemoteAuditCommandError("IDENTITY_KEY_FILE_PERMISSIONS_TOO_BROAD")
        key = source.read_bytes()
    except RemoteAuditCommandError:
        raise
    except OSError as exc:
        raise RemoteAuditCommandError("IDENTITY_KEY_FILE_UNREADABLE") from exc
    if len(key) < 32:
        raise RemoteAuditCommandError("IDENTITY_KEY_TOO_SHORT")
    return key


def _write_report(path: str | Path | None, report: dict[str, Any]) -> None:
    if path is None:
        return
    target = _external_path(path, "REMOTE_AUDIT_REPORT")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(
                report,
                stream,
                sort_keys=True,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Mammo-MX remote Range audit. Default is Metadata.csv + one-byte "
            "Range preflight only; image processing requires --execute-audit."
        )
    )
    parser.add_argument("--timeout-seconds", type=float, default=45.0)
    parser.add_argument("--report-json", type=Path)
    parser.add_argument(
        "--execute-audit",
        action="store_true",
        help="Explicitly index ZIP central directories and process a bounded number of DICOM members.",
    )
    parser.add_argument("--dataset-record", type=Path)
    parser.add_argument("--identity-key-file", type=Path)
    parser.add_argument("--identity-key-version")
    parser.add_argument("--catalog-db", type=Path)
    parser.add_argument("--cache-root", type=Path)
    parser.add_argument("--cache-max-bytes", type=int, default=2 * 1024 * 1024 * 1024)
    parser.add_argument("--journal-db", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument(
        "--max-images-per-invocation",
        type=int,
        default=100,
        help="Hard upper bound for newly audited DICOMs in this invocation; rerun to resume.",
    )
    return parser


def run_preflight(
    *,
    timeout_seconds: float,
    provider: MammoMXRemoteZipProvider | None = None,
) -> tuple[dict[str, Any], tuple[Any, ...], bytes, str]:
    """Preflight the pinned Metadata.csv and all archive endpoints; never index or retrieve members."""
    if timeout_seconds <= 0:
        raise RemoteAuditCommandError("HTTP_TIMEOUT_INVALID")
    remote_provider = provider or MammoMXRemoteZipProvider(timeout_seconds=timeout_seconds)
    report: dict[str, Any] = {
        "schema_version": "1.0",
        "dataset_id": DATASET_ID,
        "record_id": RECORD_ID,
        "source_version": EXPECTED_VERSION,
        "operation": "METADATA_CSV_PLUS_ONE_BYTE_HTTP_RANGE_PREFLIGHT",
        "status": "BLOCKED",
        "archive_count_expected": len(COHORT_ARCHIVES),
        "archives_probed": 0,
        "metadata_csv_sha256": None,
        "metadata_csv_bytes_downloaded": 0,
        "full_archive_downloaded": False,
        "member_index_built": False,
        "dicom_members_retrieved": 0,
        "archive_results": [],
    }
    try:
        archive_specs = load_mammo_mx_archive_specs(timeout_seconds=timeout_seconds)
        metadata_spec = load_mammo_mx_metadata_spec(timeout_seconds=timeout_seconds)
        metadata_bytes, metadata_sha256 = download_mammo_mx_metadata_csv(
            metadata_spec,
            timeout_seconds=timeout_seconds,
        )
    except MammoMXRemoteError as exc:
        report["reason_code"] = exc.code
        return report, (), b"", ""

    if (
        len(archive_specs) != len(COHORT_ARCHIVES)
        or {item.name for item in archive_specs} != set(COHORT_ARCHIVES)
        or hashlib.sha256(metadata_bytes).hexdigest() != metadata_sha256
    ):
        report["reason_code"] = "REMOTE_RELEASE_METADATA_OR_ARCHIVE_INVENTORY_INVALID"
        return report, (), b"", ""

    report["metadata_csv_sha256"] = metadata_sha256
    report["metadata_csv_bytes_downloaded"] = len(metadata_bytes)
    report["archive_results"] = []
    all_passed = True
    for archive in archive_specs:
        try:
            identity = remote_provider.probe_archive(archive)
            if identity.size_bytes != archive.size_bytes:
                raise MammoMXRemoteError("RANGE_PROBE_ARCHIVE_SIZE_MISMATCH")
            report["archive_results"].append(
                {
                    "archive": archive.name,
                    "status": "RANGE_206_VERIFIED",
                    "archive_size_bytes": identity.size_bytes,
                    "final_host": identity.host,
                    "range_validator_mode": identity.validator_mode,
                    "strong_etag_sha256": (
                        hashlib.sha256(identity.etag.encode("utf-8")).hexdigest()
                        if identity.etag is not None
                        else None
                    ),
                    "published_md5_sha256": hashlib.sha256(
                        archive.published_md5.encode("ascii")
                    ).hexdigest(),
                    "range_bytes_requested": 1,
                    "full_archive_downloaded": False,
                }
            )
        except MammoMXRemoteError as exc:
            all_passed = False
            report["archive_results"].append(
                {
                    "archive": archive.name,
                    "status": "BLOCKED",
                    "reason_code": exc.code,
                    "full_archive_downloaded": False,
                }
            )

    report["archives_probed"] = len(report["archive_results"])
    report["status"] = (
        "PASS"
        if all_passed and len(report["archive_results"]) == len(COHORT_ARCHIVES)
        else "BLOCKED"
    )
    if report["status"] == "PASS":
        report["limitations"] = [
            "This preflight verifies only the small record/Metadata.csv and one-byte 206 capability for each ZIP endpoint.",
            "It does not read ZIP central directories, download DICOM members, create a catalog, or execute AIME.",
            "Each later request validates HTTP 206, exact Content-Range, pinned total size and actual body length. A strong ETag is enforced with If-Range when supplied; when absent or weak, the fixed-version Zenodo record's pinned published MD5 and size anchor the source identity. The full archive MD5 is not recomputed because the archive is not downloaded in full.",
        ]
    return report, tuple(archive_specs), metadata_bytes, metadata_sha256


def execute_bounded_audit(
    *,
    args: argparse.Namespace,
    archive_specs: Sequence[Any],
    metadata_bytes: bytes,
    metadata_sha256: str,
    provider: MammoMXRemoteZipProvider,
) -> dict[str, Any]:
    """Build the protected release index and process at most the requested new members."""
    required = {
        "dataset_record": args.dataset_record,
        "identity_key_file": args.identity_key_file,
        "identity_key_version": args.identity_key_version,
        "catalog_db": args.catalog_db,
        "cache_root": args.cache_root,
        "journal_db": args.journal_db,
        "output_dir": args.output_dir,
    }
    missing = [name for name, value in required.items() if value is None]
    if missing:
        raise RemoteAuditCommandError("EXECUTE_AUDIT_REQUIRED_ARGUMENT_MISSING")
    if (
        not isinstance(args.max_images_per_invocation, int)
        or isinstance(args.max_images_per_invocation, bool)
        or args.max_images_per_invocation < 1
        or not isinstance(args.cache_max_bytes, int)
        or isinstance(args.cache_max_bytes, bool)
        or args.cache_max_bytes < 1
    ):
        raise RemoteAuditCommandError("REMOTE_AUDIT_EXECUTION_LIMIT_INVALID")
    if (
        not isinstance(args.identity_key_version, str)
        or not args.identity_key_version.strip()
    ):
        raise RemoteAuditCommandError("IDENTITY_KEY_VERSION_INVALID")

    dataset_record = _load_dataset_record(args.dataset_record)
    identity_key = _load_identity_key(args.identity_key_file)
    catalog_path = _external_path(args.catalog_db, "REMOTE_CATALOG")
    journal_path = _external_path(args.journal_db, "REMOTE_AUDIT_JOURNAL")
    cache_root = _external_path(args.cache_root, "REMOTE_CACHE_ROOT", directory=True)
    output_root = _external_path(args.output_dir, "REMOTE_AUDIT_OUTPUT", directory=True)

    try:
        members_by_image_id = provider.build_release_index(archive_specs)
        catalog = MammoMXRemoteCatalog(catalog_path)
        catalog_summary = catalog.build_release(
            metadata_csv_bytes=metadata_bytes,
            members_by_image_id=members_by_image_id,
            dataset_record=dataset_record,
            identity_key=identity_key,
            identity_key_version=args.identity_key_version,
            expected_metadata_sha256=metadata_sha256,
        )
        cache = BoundedAssetCache(
            cache_root,
            max_bytes=args.cache_max_bytes,
        )
        result = audit_mammo_mx_remote(
            metadata_csv_bytes=metadata_bytes,
            archives=archive_specs,
            dataset_record=dataset_record,
            identity_key=identity_key,
            identity_key_version=args.identity_key_version,
            catalog=catalog,
            provider=provider,
            cache=cache,
            journal_path=journal_path,
            output_directory=output_root,
            members_by_image_id=members_by_image_id,
            max_images_per_invocation=args.max_images_per_invocation,
        )
    except (MammoMXRemoteError, MammoMXRemoteAuditError, MammoMXRemoteCatalogError, StreamingAssetError) as exc:
        code = getattr(exc, "code", None)
        raise RemoteAuditCommandError(
            code if isinstance(code, str) else "REMOTE_AUDIT_EXECUTION_FAILED"
        ) from exc
    return {
        "schema_version": "1.0",
        "operation": "BOUNDED_REMOTE_MEMBER_AUDIT",
        "status": result.get("status", "BLOCKED"),
        "dataset_id": DATASET_ID,
        "source_version": EXPECTED_VERSION,
        "catalog_sha256": catalog_summary.get("catalog_sha256"),
        "metadata_csv_sha256": metadata_sha256,
        "completed_image_count": result.get(
            "completed_image_count",
            result.get("acquired_image_count", 0),
        ),
        "expected_image_count": result.get(
            "expected_image_count",
            result.get("acquired_image_count", 0),
        ),
        "remaining_image_count": result.get("remaining_image_count", 0),
        "newly_completed_image_count": result.get("newly_completed_image_count", 0),
        "full_archive_downloaded": False,
        "whole_archive_md5_verified": False,
        "training_eligible": result.get("training_eligible", False),
        "density_classifier_eligible": result.get(
            "density_classifier_eligible",
            result.get("training_eligible", False),
        ),
        "remote_fcm_eligible": result.get("remote_fcm_eligible", False),
        "remote_fcm_eligibility_reason_codes": result.get(
            "remote_fcm_eligibility_reason_codes",
            [],
        ),
        "run_id": result.get("run_id"),
        "manifest_sha256": result.get("manifest_sha256"),
        "limitations": [
            "The invocation is bounded; rerun with the same paths, catalog and identity-key version to resume.",
            "The source BI-RADS/density assertions remain unresolved as ground truth and are not pathology references.",
            "No training, TEST access, clinical use or malignancy inference is performed by this audit command.",
        ],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.timeout_seconds <= 0:
        parser.error("--timeout-seconds must be greater than zero.")
    if args.execute_audit:
        required = (
            ("--dataset-record", args.dataset_record),
            ("--identity-key-file", args.identity_key_file),
            ("--identity-key-version", args.identity_key_version),
            ("--catalog-db", args.catalog_db),
            ("--cache-root", args.cache_root),
            ("--journal-db", args.journal_db),
            ("--output-dir", args.output_dir),
        )
        missing = [flag for flag, value in required if value is None]
        if missing:
            parser.error(
                "--execute-audit requires " + ", ".join(missing)
                + "; no network request was made."
            )
        if not str(args.identity_key_version).strip():
            parser.error("--identity-key-version must not be blank.")
        if args.max_images_per_invocation < 1:
            parser.error("--max-images-per-invocation must be positive.")
        if args.cache_max_bytes < 1:
            parser.error("--cache-max-bytes must be positive.")
    if not args.execute_audit:
        if any(
            value is not None
            for value in (
                args.dataset_record,
                args.identity_key_file,
                args.identity_key_version,
                args.catalog_db,
                args.cache_root,
                args.journal_db,
                args.output_dir,
            )
        ):
            parser.error("Execution paths are accepted only together with --execute-audit.")
    try:
        provider = MammoMXRemoteZipProvider(timeout_seconds=args.timeout_seconds)
        report, archives, metadata_bytes, metadata_sha256 = run_preflight(
            timeout_seconds=args.timeout_seconds,
            provider=provider,
        )
        if report["status"] != "PASS":
            _write_report(args.report_json, report)
            print(json.dumps(report, indent=2, sort_keys=True))
            return 2
        if args.execute_audit:
            report = execute_bounded_audit(
                args=args,
                archive_specs=archives,
                metadata_bytes=metadata_bytes,
                metadata_sha256=metadata_sha256,
                provider=provider,
            )
        _write_report(args.report_json, report)
    except RemoteAuditCommandError as exc:
        report = {
            "schema_version": "1.0",
            "status": "BLOCKED",
            "reason_code": exc.code,
            "full_archive_downloaded": False,
            "image_processing_may_have_started": bool(args.execute_audit),
            "durable_progress_may_exist": bool(args.execute_audit),
            "resume_with_same_journal_and_catalog": bool(args.execute_audit),
        }
        try:
            _write_report(args.report_json, report)
        except (OSError, ValueError, RemoteAuditCommandError):
            pass
        print(json.dumps(report, indent=2, sort_keys=True))
        return 2
    except (MammoMXRemoteError, OSError, ValueError, TypeError) as exc:
        code = getattr(exc, "code", None)
        report = {
            "schema_version": "1.0",
            "status": "BLOCKED",
            "reason_code": code if isinstance(code, str) else "REMOTE_AUDIT_PREFLIGHT_FAILED",
            "full_archive_downloaded": False,
            "image_processing_may_have_started": bool(args.execute_audit),
            "durable_progress_may_exist": bool(args.execute_audit),
            "resume_with_same_journal_and_catalog": bool(args.execute_audit),
        }
        try:
            _write_report(args.report_json, report)
        except (OSError, ValueError, RemoteAuditCommandError):
            pass
        print(json.dumps(report, indent=2, sort_keys=True))
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    if report.get("status") == "PARTIAL":
        return 2
    return 0 if report.get("status") in {"PASS", "AUDITED", "CLASS_COVERAGE_INCOMPLETE"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
