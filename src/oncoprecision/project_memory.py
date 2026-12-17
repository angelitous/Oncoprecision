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
