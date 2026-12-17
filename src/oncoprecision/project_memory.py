"""Metadata-only project memory with bounded context retrieval."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

CATALOG = Path("docs/memory/catalog.json")
ACTIVE = Path("docs/memory/ACTIVE_CONTEXT.json")
CHECKPOINTS = Path("docs/memory/CHECKPOINTS.jsonl")
ROOTS = ("README.md", "pyproject.toml", "docs", "src", "tests", "scripts", "schemas", ".github/workflows")
EXTENSIONS = {".md", ".rst", ".txt", ".json", ".yaml", ".yml", ".toml", ".py", ".ps1", ".sh", ".sql"}
EXCLUDED = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache",
            ".ruff_cache", "node_modules", "dist", "build", "datasets", "models",
            "weights", "artifacts", "runs", "cache", "downloads", "raw", "private", "secrets"}
MAX_FILE_BYTES = 1_000_000


class ProjectMemoryError(ValueError):
    """Project memory validation failure."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def _git(root: Path) -> dict[str, str | None]:
    def run(*args: str) -> str | None:
        try:
            result = subprocess.run(["git", *args], cwd=root, check=True,
                                    capture_output=True, text=True, timeout=2)
            return result.stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            return None
    return {"branch": run("branch", "--show-current"), "commit": run("rev-parse", "HEAD")}


def _iter_files(root: Path):
    for relative in ROOTS:
        item = root / relative
        if item.is_file() and item.suffix.lower() in EXTENSIONS and not item.is_symlink():
            yield item
        elif item.is_dir() and not item.is_symlink():
            for current, directories, filenames in os.walk(item, followlinks=False):
                folder = Path(current)
                directories[:] = sorted(
                    name for name in directories
                    if name not in EXCLUDED and not (folder / name).is_symlink()
                )
                for filename in sorted(filenames):
                    path = folder / filename
                    if path.is_symlink() or path.suffix.lower() not in EXTENSIONS:
                        continue
                    rel = path.relative_to(root).as_posix()
                    if rel in {CATALOG.as_posix(), CHECKPOINTS.as_posix()}:
                        continue
                    try:
                        if path.stat().st_size <= MAX_FILE_BYTES:
                            yield path
                    except OSError:
                        continue


def _kind(relative: str) -> str:
    parts = Path(relative).parts
    if relative == "docs/STATE.md":
        return "project_state"
    if "decisions" in parts:
        return "architecture_decision"
    if "pathways" in parts:
        return "research_pathway_or_protocol"
    if "registry" in parts:
        return "research_registry"
    if "validation" in parts:
        return "validation_contract"
    if "architecture" in parts:
        return "architecture"
    if "governance" in parts:
        return "governance"
    if "product" in parts:
        return "product_specification"
    if "integration" in parts:
        return "integration_contract"
    if "tests" in parts:
        return "test"
    if "src" in parts:
        return "implementation"
    if "scripts" in parts:
        return "operational_script"
    if ".github" in parts:
        return "continuous_integration"
    if "memory" in parts:
        return "project_memory"
    return "documentation"


def _record(path: Path, root: Path) -> dict[str, Any] | None:
    raw = path.read_bytes()
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    relative = path.relative_to(root).as_posix()
    lines = content.splitlines()
    headings = [line.lstrip("# ").strip() for line in lines if line.lstrip().startswith("#")][:20]
    title = headings[0] if headings else path.stem.replace("_", " ").replace("-", " ")
    summary = ""
    if path.suffix.lower() == ".json":
        try:
            payload = json.loads(content)
        except json.JSONDecodeError:
            payload = {}
        if isinstance(payload, dict):
            for key in ("title", "name", "registry_id", "pathway_id", "protocol_id", "dataset_id"):
                if isinstance(payload.get(key), str):
                    title = payload[key]
                    break
            summary = " ".join(
                str(payload[key]) for key in ("description", "purpose", "objective", "claim", "status")
                if isinstance(payload.get(key), str)
            )[:360]
    if not summary:
        summary = next(
            (line.strip() for line in lines
             if line.strip() and not line.lstrip().startswith("#") and not line.lstrip().startswith(chr(96) * 3)),
            "",
        )[:360]
    kind = _kind(relative)
    tags = sorted(set((relative + " " + title + " " + summary + " " + " ".join(headings)).casefold().split()))[:48]
    return {
        "id": f"{kind}:{relative}", "path": relative, "kind": kind, "title": title[:180],
        "summary": summary, "headings": headings, "tags": tags, "sha256": _sha(raw),
        "size_bytes": len(raw), "line_count": len(lines),
    }



def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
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


def _load_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProjectMemoryError("MEMORY_FILE_UNREADABLE") from exc
    if not isinstance(value, dict):
        raise ProjectMemoryError("MEMORY_OBJECT_REQUIRED")
    return value


def _load_catalog(root: Path) -> dict[str, Any]:
    value = _load_object(root / CATALOG)
    if value.get("schema_version") != "1.0" or value.get("catalog_id") != "ONCOPRECISION-PROJECT-MEMORY-CATALOG":
        raise ProjectMemoryError("MEMORY_CATALOG_SCHEMA_INVALID")
    if not isinstance(value.get("records"), list):
        raise ProjectMemoryError("MEMORY_CATALOG_RECORDS_INVALID")
    return value


def _safe_source(root: Path, relative: str) -> Path:
    candidate = Path(relative)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ProjectMemoryError("MEMORY_PATH_INVALID")
    path = root / candidate
    if path.is_symlink():
        raise ProjectMemoryError("MEMORY_SYMLINK_REJECTED")
    try:
        resolved = path.resolve(strict=True)
        resolved.relative_to(root.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise ProjectMemoryError("MEMORY_SOURCE_MISSING") from exc
    if not resolved.is_file():
        raise ProjectMemoryError("MEMORY_SOURCE_NOT_FILE")
    return resolved


def refresh_index(root: Path) -> dict[str, Any]:
    root = root.resolve(strict=True)
    records = []
    for path in sorted(_iter_files(root), key=lambda value: value.relative_to(root).as_posix()):
        try:
            record = _record(path, root)
        except OSError:
            continue
        if record is not None:
            records.append(record)
    if not records:
        raise ProjectMemoryError("MEMORY_INDEX_EMPTY")
    catalog = {
        "schema_version": "1.0",
        "catalog_id": "ONCOPRECISION-PROJECT-MEMORY-CATALOG",
        "generated_utc": _now(),
        "git": _git(root),
        "record_count": len(records),
        "records": records,
        "policy": {
            "stores": "references, metadata, short summaries, headings, tags and SHA-256 only",
            "never_indexes": ["DICOM/images", "patient exports", "model weights", "run data", "secrets"],
            "max_file_bytes": MAX_FILE_BYTES,
        },
    }
    destination = root / CATALOG
    _atomic_json(destination, catalog)
    return {
        "status": "PASS",
        "catalog": CATALOG.as_posix(),
        "record_count": len(records),
        "catalog_sha256": _sha(destination.read_bytes()),
        "git": catalog["git"],
    }


def verify_checkpoints(root: Path) -> dict[str, Any]:
    path = root / CHECKPOINTS
    if not path.exists():
        return {"status": "PASS", "count": 0, "last_hash": None}
    previous, count = None, 0
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ProjectMemoryError("MEMORY_CHECKPOINT_LOG_UNREADABLE") from exc
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ProjectMemoryError("MEMORY_CHECKPOINT_JSON_INVALID") from exc
        supplied = record.get("record_sha256")
        payload = {key: value for key, value in record.items() if key != "record_sha256"}
        if record.get("previous_record_sha256") != previous or supplied != _sha(_canonical(payload)):
            raise ProjectMemoryError("MEMORY_CHECKPOINT_CHAIN_INVALID")
        previous, count = supplied, count + 1
    return {"status": "PASS", "count": count, "last_hash": previous}


def verify_memory(root: Path) -> dict[str, Any]:
    root = root.resolve(strict=True)
    catalog = _load_catalog(root)
    stale, missing, seen = [], [], set()
    for record in catalog["records"]:
        relative = record.get("path")
        if not isinstance(relative, str) or relative in seen:
            raise ProjectMemoryError("MEMORY_CATALOG_PATH_DUPLICATE_OR_INVALID")
        seen.add(relative)
        try:
            source = _safe_source(root, relative)
        except ProjectMemoryError:
            missing.append(relative)
            continue
        if _sha(source.read_bytes()) != record.get("sha256"):
            stale.append(relative)
    context = _load_object(root / ACTIVE)
    required = {
        "schema_version", "project_id", "project_status", "active_workstream",
        "current_summary", "completed", "decisions", "blockers", "next_actions",
        "canonical_sources",
    }
    if required - set(context):
        raise ProjectMemoryError("MEMORY_ACTIVE_CONTEXT_INCOMPLETE")
    chain = verify_checkpoints(root)
    return {
        "status": "PASS" if not stale and not missing else "STALE",
        "record_count": len(catalog["records"]),
        "stale_count": len(stale),
        "missing_count": len(missing),
        "stale_paths": stale[:40],
        "missing_paths": missing[:40],
        "checkpoint_chain": chain,
        "active_context": "PASS",
    }
