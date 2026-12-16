"""Loopback-only API over the canonical OncoPrecision intake and dossier pipeline."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import html
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any
from uuid import uuid4

import numpy as np
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field
from PIL import Image

from oncoprecision import __version__
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.intake.verification import (
    VerificationIssue,
    safe_resolve_run_artifact,
    verify_run,
)

_API = "/api/v1"
_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_RUN_ID = re.compile(r"^[0-9a-f]{32}$")


@dataclass(frozen=True, slots=True)
class ResearchSettings:
    root: Path
    identity_key_env: str = "ONCOPRECISION_IDENTITY_KEY"
    timeout_seconds: int = 12 * 60 * 60
    maximum_files_per_case: int = 50_000

    @classmethod
    def from_environment(cls) -> "ResearchSettings":
        configured = os.environ.get("ONCOPRECISION_RESEARCH_ROOT")
        if configured:
            root = Path(configured).expanduser()
        elif os.environ.get("LOCALAPPDATA"):
            root = Path(os.environ["LOCALAPPDATA"]) / "OncoPrecision" / "research-prototype"
        else:
            root = Path.home() / ".local" / "share" / "oncoprecision" / "research-prototype"
        return cls(root=root)

    @property
    def inbox(self) -> Path:
        return self.root / "inbox"

    @property
    def records(self) -> Path:
        return self.root / "records"

    @property
    def runs(self) -> Path:
        return self.root / "runs"

    @property
    def state(self) -> Path:
        return self.root / "state"

    @property
    def registry(self) -> Path:
        return self.root / "registry" / "datasets.json"

    def initialize(self) -> None:
        root = self.root.expanduser().absolute()
        if root.is_symlink():
            raise ValueError("RESEARCH_ROOT_MUST_NOT_BE_SYMLINK")
        root.mkdir(parents=True, exist_ok=True)
        for directory in (self.inbox, self.records, self.runs, self.state, self.registry.parent):
            if directory.is_symlink():
                raise ValueError("RESEARCH_WORKSPACE_DIRECTORY_MUST_NOT_BE_SYMLINK")
            directory.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(root, 0o700)
        except OSError:
            pass


class RunRequest(BaseModel):
    case_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
    dataset_record_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json_atomic(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("JSON_OBJECT_REQUIRED")
    return value


def _state_path(settings: ResearchSettings, run_id: str) -> Path:
    if not _RUN_ID.fullmatch(run_id):
        raise HTTPException(status_code=404, detail="RUN_NOT_FOUND")
    return settings.state / f"{run_id}.json"


def _read_state(settings: ResearchSettings, run_id: str) -> dict[str, Any]:
    path = _state_path(settings, run_id)
    if path.is_symlink() or not path.is_file():
        raise HTTPException(status_code=404, detail="RUN_NOT_FOUND")
    try:
        return _read_json(path)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(status_code=500, detail="RUN_STATE_INVALID") from exc


def _write_state(settings: ResearchSettings, state: dict[str, Any]) -> None:
    _write_json_atomic(_state_path(settings, state["run_id"]), state)


def _assert_no_symlink_path(path: Path, stop: Path) -> None:
    current = path
    stop_absolute = stop.absolute()
    while True:
        if current.is_symlink():
            raise HTTPException(status_code=400, detail="SYMLINK_PATH_NOT_ALLOWED")
        if current.absolute() == stop_absolute:
            break
        if current.parent == current:
            raise HTTPException(status_code=400, detail="PATH_OUTSIDE_WORKSPACE")
        current = current.parent


def _resolve_case(settings: ResearchSettings, case_id: str) -> Path:
    if not _SLUG.fullmatch(case_id):
        raise HTTPException(status_code=422, detail="CASE_ID_INVALID")
    candidate = settings.inbox / case_id
    _assert_no_symlink_path(candidate, settings.inbox)
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(settings.inbox.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="CASE_NOT_FOUND") from exc
    if not resolved.is_dir():
        raise HTTPException(status_code=400, detail="CASE_MUST_BE_DIRECTORY")
    return resolved


def _resolve_record(settings: ResearchSettings, record_id: str) -> tuple[Path, DatasetRecord]:
    if not _SLUG.fullmatch(record_id):
        raise HTTPException(status_code=422, detail="DATASET_RECORD_ID_INVALID")
    candidate = settings.records / f"{record_id}.json"
    _assert_no_symlink_path(candidate, settings.records)
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(settings.records.resolve(strict=True))
        payload = _read_json(resolved)
        record = DatasetRecord.from_dict(payload)
        record.validate()
    except HTTPException:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(status_code=422, detail="DATASET_RECORD_INVALID") from exc
    return resolved, record


def _case_file_count(case_root: Path, maximum: int) -> int:
    count = 0
    for current, directories, files in os.walk(case_root, followlinks=False):
        current_path = Path(current)
        for name in list(directories):
            if (current_path / name).is_symlink():
                raise HTTPException(status_code=400, detail="CASE_CONTAINS_SYMLINK")
        for name in files:
            child = current_path / name
            if child.is_symlink():
                raise HTTPException(status_code=400, detail="CASE_CONTAINS_SYMLINK")
            if not child.is_file():
                raise HTTPException(status_code=400, detail="CASE_CONTAINS_NONREGULAR_FILE")
            count += 1
            if count > maximum:
                raise HTTPException(status_code=413, detail="CASE_FILE_LIMIT_EXCEEDED")
    if count == 0:
        raise HTTPException(status_code=422, detail="CASE_EMPTY")
    return count


def _run_directory(settings: ResearchSettings, run_id: str) -> Path:
    _state_path(settings, run_id)
    candidate = settings.runs / run_id
    _assert_no_symlink_path(candidate, settings.runs)
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(settings.runs.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="RUN_OUTPUT_NOT_FOUND") from exc
    if not resolved.is_dir():
        raise HTTPException(status_code=404, detail="RUN_OUTPUT_NOT_FOUND")
    return resolved


def _summary_from_output(output_dir: Path) -> dict[str, Any]:
    report = _read_json(output_dir / "intake_report.json")
    dataset_manifest = _read_json(output_dir / "dataset_manifest.json")
    validation = _read_json(output_dir / "dataset_validation.json")
    governance = _read_json(output_dir / "governance_report.json")
    pixel_manifest = _read_json(output_dir / "pixel_representation_manifest.json")
    dossier_manifest = _read_json(output_dir / "study_dossiers_manifest.json")
    scanner = _read_json(output_dir / "scanner_registry.json")
    qc_counts: dict[str, int] = {}
    for dossier in dossier_manifest.get("dossiers", []):
        status = str(dossier.get("qc_status", "NOT_REPORTED"))
        qc_counts[status] = qc_counts.get(status, 0) + 1
    qc_status = next(iter(qc_counts)) if len(qc_counts) == 1 else qc_counts or "NOT_REPORTED"
    return {
        "run_status": report.get("run_status", "UNKNOWN"),
        "admission_status": report.get("admission_status", validation.get("status", "UNKNOWN")),
        "qc_status": qc_status,
        "file_count": dataset_manifest.get("file_count", 0),
        "unique_content_count": dataset_manifest.get("unique_content_count", 0),
        "processed_images": pixel_manifest.get("image_count", 0),
        "pixel_representation_count": pixel_manifest.get("representation_count", 0),
        "study_dossier_count": dossier_manifest.get("dossier_count", 0),
        "scanner_profile_count": scanner.get("scanner_profile_count", 0),
        "governance_status": governance.get("status", governance.get("admission_status", "NOT_REPORTED")),
        "validation_status": validation.get("status", "NOT_REPORTED"),
        "report_sha256": report.get("report_sha256"),
        "integrity_manifest_sha256": report.get("integrity_manifest_sha256"),
    }


def _execute_run(
    settings: ResearchSettings,
    run_id: str,
    case_id: str,
    record_id: str,
) -> None:
    state = _read_state(settings, run_id)
    state.update(status="RUNNING", started_at=_utc_now(), updated_at=_utc_now())
    _write_state(settings, state)

    case_root = settings.inbox / case_id
    record_path = settings.records / f"{record_id}.json"
    output_dir = settings.runs / run_id
    settings.registry.parent.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable, "-m", "oncoprecision", "intake",
        "--input-dir", str(case_root),
        "--dataset-record", str(record_path),
        "--registry", str(settings.registry),
        "--output-dir", str(output_dir),
        "--identity-key-env", settings.identity_key_env,
    ]
    try:
        process = subprocess.run(
            command,
            cwd=Path(__file__).resolve().parents[2],
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            timeout=settings.timeout_seconds,
            check=False,
        )
        report_path = output_dir / "intake_report.json"
        if not report_path.is_file():
            state.update(
                status="FAILED",
                error_code="INTAKE_COMMAND_FAILED",
                exit_code=process.returncode,
                completed_at=_utc_now(),
                updated_at=_utc_now(),
            )
            _write_state(settings, state)
            return

        summary = _summary_from_output(output_dir)
        try:
            verification = verify_run(output_dir)
            verification_status = verification.get("verification_status", "UNKNOWN")
            verified_artifact_count = verification.get("verified_artifact_count", 0)
        except (OSError, ValueError, TypeError, KeyError, VerificationIssue):
            verification_status = "FAILED"
            verified_artifact_count = 0

        if process.returncode not in (0, 2) or verification_status == "FAILED":
            status = "FAILED"
            error_code = (
                "RUN_INTEGRITY_VERIFICATION_FAILED"
                if verification_status == "FAILED"
                else "INTAKE_COMMAND_FAILED"
            )
        elif process.returncode == 2 or verification_status == "VERIFIED_WITH_WARNINGS":
            status = "COMPLETED_WITH_REVIEW"
            error_code = None
        else:
            status = "COMPLETED"
            error_code = None

        state.update(
            status=status,
            error_code=error_code,
            exit_code=process.returncode,
            summary=summary,
            verification={
                "status": verification_status,
                "verified_artifact_count": verified_artifact_count,
            },
            completed_at=_utc_now(),
            updated_at=_utc_now(),
        )
        _write_state(settings, state)
    except subprocess.TimeoutExpired:
        state.update(
            status="FAILED",
            error_code="INTAKE_TIMEOUT",
            completed_at=_utc_now(),
            updated_at=_utc_now(),
        )
        _write_state(settings, state)
    except Exception:
        state.update(
            status="FAILED",
            error_code="UNEXPECTED_RUNTIME_ERROR",
            completed_at=_utc_now(),
            updated_at=_utc_now(),
        )
        _write_state(settings, state)


def _load_run_json(output_dir: Path, relative_path: str) -> dict[str, Any]:
    try:
        artifact = safe_resolve_run_artifact(output_dir, relative_path)
        return _read_json(artifact)
    except (OSError, ValueError, TypeError, KeyError, VerificationIssue) as exc:
        raise HTTPException(status_code=409, detail="RUN_ARTIFACT_UNAVAILABLE") from exc


def _render_preview(
    array: np.ndarray,
    lower_percentile: float,
    upper_percentile: float,
) -> bytes:
    if array.ndim != 2 or array.dtype.hasobject or array.size > 100_000_000:
        raise HTTPException(status_code=422, detail="PIXEL_ARRAY_UNSUPPORTED")
    if not np.issubdtype(array.dtype, np.number):
        raise HTTPException(status_code=422, detail="PIXEL_ARRAY_UNSUPPORTED")
    values = np.asarray(array, dtype=np.float64)
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        raise HTTPException(status_code=422, detail="PIXEL_ARRAY_EMPTY")
    low, high = np.percentile(finite, [lower_percentile, upper_percentile])
    if not np.isfinite(low) or not np.isfinite(high):
        raise HTTPException(status_code=422, detail="PIXEL_WINDOW_INVALID")
    if high <= low:
        low, high = float(finite.min()), float(finite.max())
    if high <= low:
        scaled = np.zeros(values.shape, dtype=np.uint8)
    else:
        scaled = (np.clip(values, low, high) - low) * (255.0 / (high - low))
        scaled = np.nan_to_num(scaled, nan=0.0, posinf=255.0, neginf=0.0)
        scaled = np.asarray(scaled, dtype=np.uint8)
    from io import BytesIO

    stream = BytesIO()
    Image.fromarray(scaled, mode="L").save(stream, format="PNG", optimize=True)
    return stream.getvalue()


def create_app(settings: ResearchSettings | None = None) -> FastAPI:
    config = settings or ResearchSettings.from_environment()
    config.initialize()
    app = FastAPI(
        title="OncoPrecision Local Research API",
        version=__version__,
        description=(
            "Loopback-only, research-only access to the canonical intake pipeline "
            "and verified case artifacts."
        ),
    )
    app.state.settings = config

    @app.get(f"{_API}/health")
    def health() -> dict[str, Any]:
        key = os.environ.get(config.identity_key_env, "")
        return {
            "status": "READY",
            "version": __version__,
            "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
            "workspace_initialized": True,
            "identity_key_configured": len(key.encode("utf-8")) >= 32,
            "network_scope": "LOOPBACK_ONLY",
            "clinical_use": False,
        }

    @app.get(f"{_API}/catalog")
    def catalog() -> dict[str, Any]:
        case_ids = sorted(
            p.name for p in config.inbox.iterdir()
            if p.is_dir() and not p.is_symlink() and _SLUG.fullmatch(p.name)
        )
        record_ids = sorted(
            p.stem for p in config.records.glob("*.json")
            if p.is_file() and not p.is_symlink() and _SLUG.fullmatch(p.stem)
        )
        return {
            "inbox_case_ids": case_ids,
            "dataset_record_ids": record_ids,
            "workspace_name": config.root.name,
        }

    @app.post(f"{_API}/runs", status_code=202)
    def create_run(request: RunRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
        key = os.environ.get(config.identity_key_env, "")
        if len(key.encode("utf-8")) < 32:
            raise HTTPException(status_code=503, detail="IDENTITY_KEY_NOT_CONFIGURED")
        case_root = _resolve_case(config, request.case_id)
        _, record = _resolve_record(config, request.dataset_record_id)
        file_count = _case_file_count(case_root, config.maximum_files_per_case)

        for state_file in config.state.glob("*.json"):
            if state_file.is_symlink() or not state_file.is_file():
                continue
            try:
                existing = _read_json(state_file)
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
                continue
            if existing.get("status") in {"QUEUED", "RUNNING"}:
                raise HTTPException(status_code=409, detail="ANOTHER_RUN_IS_ACTIVE")

        run_id = uuid4().hex
        output_dir = config.runs / run_id
        if output_dir.exists() or output_dir.is_symlink():
            raise HTTPException(status_code=409, detail="RUN_ID_COLLISION")
        state = {
            "schema_version": "1.0",
            "run_id": run_id,
            "status": "QUEUED",
            "case_id": request.case_id,
            "dataset_record_id": request.dataset_record_id,
            "dataset_id": record.dataset_id,
            "input_file_count": file_count,
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
            "error_code": None,
        }
        _write_state(config, state)
        background_tasks.add_task(
            _execute_run, config, run_id, request.case_id, request.dataset_record_id
        )
        return {
            "run_id": run_id,
            "status": "QUEUED",
            "case_id": request.case_id,
            "dataset_id": record.dataset_id,
            "input_file_count": file_count,
        }

    @app.get(f"{_API}/runs")
    def list_runs() -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        for path in config.state.glob("*.json"):
            if path.is_symlink() or not path.is_file():
                continue
            try:
                records.append(_read_json(path))
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
                continue
        records.sort(key=lambda item: item.get("created_at", ""), reverse=True)
        return {"runs": records[:100]}

    @app.get(f"{_API}/runs/{{run_id}}")
    def get_run(run_id: str) -> dict[str, Any]:
        return _read_state(config, run_id)

    @app.get(f"{_API}/runs/{{run_id}}/verify")
    def verify_run_endpoint(run_id: str) -> dict[str, Any]:
        output_dir = _run_directory(config, run_id)
        try:
            return verify_run(output_dir)
        except (OSError, ValueError, TypeError, KeyError, VerificationIssue) as exc:
            raise HTTPException(status_code=409, detail="RUN_INTEGRITY_VERIFICATION_FAILED") from exc

    @app.get(f"{_API}/runs/{{run_id}}/dossiers")
    def list_dossiers(run_id: str) -> dict[str, Any]:
        output_dir = _run_directory(config, run_id)
        return _load_run_json(output_dir, "study_dossiers_manifest.json")

    @app.get(f"{_API}/runs/{{run_id}}/dossiers/{{dossier_id}}")
    def get_dossier(run_id: str, dossier_id: str) -> dict[str, Any]:
        if not _SLUG.fullmatch(dossier_id):
            raise HTTPException(status_code=404, detail="DOSSIER_NOT_FOUND")
        output_dir = _run_directory(config, run_id)
        manifest = _load_run_json(output_dir, "study_dossiers_manifest.json")
        for item in manifest.get("dossiers", []):
            if item.get("dossier_id") == dossier_id:
                return _load_run_json(output_dir, item["artifact"])
        raise HTTPException(status_code=404, detail="DOSSIER_NOT_FOUND")

    @app.get(f"{_API}/runs/{{run_id}}/images")
    def list_images(run_id: str) -> dict[str, Any]:
        output_dir = _run_directory(config, run_id)
        manifest = _load_run_json(output_dir, "pixel_representation_manifest.json")
        grouped: dict[str, dict[str, Any]] = {}
        for item in manifest.get("artifacts", []):
            image_id = item.get("image_internal_id")
            if not isinstance(image_id, str) or not image_id:
                continue
            group = grouped.setdefault(
                image_id,
                {
                    "image_id": image_id,
                    "source_file_sha256": item.get("source_file_sha256"),
                    "representations": [],
                },
            )
            group["representations"].append({
                "name": item.get("name"),
                "representation_id": item.get("representation_id"),
                "dtype": item.get("dtype"),
                "shape": item.get("shape"),
                "pixel_sha256": item.get("pixel_sha256"),
            })
        return {
            "image_count": len(grouped),
            "images": [grouped[key] for key in sorted(grouped)],
        }

    @app.get(f"{_API}/runs/{{run_id}}/images/{{image_id}}/preview.png")
    def image_preview(
        run_id: str,
        image_id: str,
        representation: str = Query(default="stored_pixel_values_decoded"),
        lower_percentile: float = Query(default=0.5, ge=0.0, le=20.0),
        upper_percentile: float = Query(default=99.5, ge=80.0, le=100.0),
    ) -> Response:
        if lower_percentile >= upper_percentile:
            raise HTTPException(status_code=422, detail="PIXEL_WINDOW_INVALID")
        output_dir = _run_directory(config, run_id)
        manifest = _load_run_json(output_dir, "pixel_representation_manifest.json")
        for item in manifest.get("artifacts", []):
            if item.get("image_internal_id") == image_id and item.get("name") == representation:
                try:
                    artifact = safe_resolve_run_artifact(
                        output_dir, item["artifact_relative_path"]
                    )
                    array = np.load(artifact, allow_pickle=False, mmap_mode="r")
                except (OSError, ValueError, TypeError, KeyError, VerificationIssue) as exc:
                    raise HTTPException(status_code=409, detail="PIXEL_ARTIFACT_UNAVAILABLE") from exc
                return Response(
                    content=_render_preview(array, lower_percentile, upper_percentile),
                    media_type="image/png",
                    headers={"Cache-Control": "no-store"},
                )
        raise HTTPException(status_code=404, detail="IMAGE_REPRESENTATION_NOT_FOUND")

    @app.get(f"{_API}/runs/{{run_id}}/report.json")
    def research_report_json(run_id: str) -> dict[str, Any]:
        output_dir = _run_directory(config, run_id)
        return _load_run_json(output_dir, "research_output.json")

    @app.get(f"{_API}/runs/{{run_id}}/report.html", response_class=HTMLResponse)
    def research_report_html(run_id: str) -> HTMLResponse:
        state = _read_state(config, run_id)
        output_dir = _run_directory(config, run_id)
        report = _load_run_json(output_dir, "intake_report.json")
        summary = state.get("summary", {})
        safe_rows = {
            "Run": run_id,
            "Run status": state.get("status", "UNKNOWN"),
            "Dataset": state.get("dataset_id", "UNKNOWN"),
            "Admission": summary.get("admission_status", "UNKNOWN"),
            "QC": summary.get("qc_status", "NOT_REPORTED"),
            "Files": summary.get("file_count", "NOT_REPORTED"),
            "Processed images": summary.get("processed_images", 0),
            "Study dossiers": summary.get("study_dossier_count", 0),
            "Verification": state.get("verification", {}).get("status", "NOT_RUN"),
            "Report SHA-256": summary.get("report_sha256", "NOT_AVAILABLE"),
        }
        table = "".join(
            f"<tr><th>{html.escape(str(key))}</th><td>{html.escape(str(value))}</td></tr>"
            for key, value in safe_rows.items()
        )
        warning_items = "".join(
            f"<li>{html.escape(str(item))}</li>"
            for item in report.get("limitations", [])[:50]
        )
        document = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>OncoPrecision research dossier</title>
<style>
body{{font-family:Arial,sans-serif;max-width:960px;margin:36px auto;padding:0 20px;color:#18212f}}
.banner{{border:2px solid #9b2c2c;padding:14px;font-weight:700;text-align:center}}
table{{border-collapse:collapse;width:100%;margin:24px 0}}th,td{{text-align:left;border-bottom:1px solid #ddd;padding:10px}}
small{{color:#4b5563}}
</style></head><body>
<div class="banner">RESEARCH ONLY — NOT FOR CLINICAL USE</div>
<h1>OncoPrecision case research dossier</h1>
<p>Generated from the canonical local intake pipeline. Statuses below are
software and governance states, not diagnostic conclusions.</p>
<table>{table}</table>
<h2>Recorded limitations</h2><ul>{warning_items}</ul>
<small>OncoPrecision {html.escape(__version__)} · Run {html.escape(run_id)}</small>
</body></html>"""
        return HTMLResponse(
            content=document,
            headers={"Content-Disposition": f'attachment; filename="oncoprecision-{run_id}.html"'},
        )

    return app


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="oncoprecision-api",
        description="Start the loopback-only OncoPrecision local research API.",
    )
    parser.add_argument("--root", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    try:
        address = ipaddress.ip_address(args.host)
    except ValueError:
        parser.error("--host must be a numeric loopback IP address.")
        return 2
    if not address.is_loopback:
        parser.error("Non-loopback binding is disabled in the MVP research runtime.")
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535.")
    settings = (
        ResearchSettings(root=args.root)
        if args.root is not None
        else ResearchSettings.from_environment()
    )
    try:
        app = create_app(settings)
    except (OSError, ValueError):
        parser.error("Could not initialize the local research workspace.")
        return 2
    import uvicorn

    uvicorn.run(
        app,
        host=str(address),
        port=args.port,
        log_level="info",
        access_log=False,
        server_header=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
