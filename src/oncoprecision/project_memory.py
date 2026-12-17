"""Metadata-only project memory with bounded context retrieval."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

CATALOG = Path("docs/memory/catalog.json")
ACTIVE = Path("docs/memory/ACTIVE_CONTEXT.json")
CHECKPOINTS = Path("docs/memory/CHECKPOINTS.jsonl")
ROOTS = ("README.md", "pyproject.toml", "docs", "src", "tests", "scripts", "schemas", "contracts", "examples", "solutions", ".github/workflows")
EXTENSIONS = {".md", ".rst", ".txt", ".json", ".yaml", ".yml", ".toml", ".py", ".ps1", ".sh", ".sql"}
EXCLUDED = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache",
            ".ruff_cache", "node_modules", "dist", "build", "models",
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
                    if rel in {CATALOG.as_posix(), ACTIVE.as_posix(), CHECKPOINTS.as_posix()}:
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
    stop_words = {
        "about", "after", "also", "and", "are", "for", "from", "into", "only",
        "that", "the", "their", "this", "with", "una", "unas", "uno", "unos",
        "para", "como", "desde", "sobre", "entre", "este", "esta", "esto", "los",
        "las", "del", "que", "por", "con", "sin",
    }
    frequencies: dict[str, int] = {}
    for term in re.findall(r"[^\W_][\w-]{1,}", content.casefold()):
        if term not in stop_words and not term.isdigit():
            frequencies[term] = frequencies.get(term, 0) + 1
    keywords = [
        term for term, _ in sorted(frequencies.items(), key=lambda item: (-item[1], item[0]))[:100]
    ]
    return {
        "id": f"{kind}:{relative}", "path": relative, "kind": kind, "title": title[:180],
        "summary": summary, "headings": headings, "tags": tags, "keywords": keywords, "sha256": _sha(raw),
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
    current = root
    for part in candidate.parts:
        current = current / part
        if current.is_symlink():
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
    analysis = context.get("active_analysis")
    analysis_required = {
        "analysis_id", "title", "research_question", "objective", "status",
        "verified_findings", "hypotheses", "open_questions", "evidence_refs", "limitations",
    }
    if not isinstance(analysis, dict) or analysis_required - set(analysis):
        raise ProjectMemoryError("MEMORY_ACTIVE_ANALYSIS_INCOMPLETE")
    for key in ("verified_findings", "hypotheses", "open_questions", "evidence_refs", "limitations"):
        if not isinstance(analysis.get(key), list) or any(not isinstance(item, str) for item in analysis[key]):
            raise ProjectMemoryError(f"MEMORY_ACTIVE_ANALYSIS_LIST_INVALID:{key}")
    chain = verify_checkpoints(root)
    active_checkpoint_sha = context.get("last_checkpoint_sha256")
    if active_checkpoint_sha != chain["last_hash"]:
        raise ProjectMemoryError("MEMORY_ACTIVE_CHECKPOINT_POINTER_MISMATCH")
    if (chain["count"] == 0) != (context.get("last_checkpoint") is None):
        raise ProjectMemoryError("MEMORY_ACTIVE_CHECKPOINT_ID_MISMATCH")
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



def _excerpt(root: Path, relative: str, query: str, max_chars: int = 650) -> tuple[str, int, int]:
    lines = _safe_source(root, relative).read_text(encoding="utf-8").splitlines()
    terms = [term for term in query.casefold().split() if term]
    best_line, best_score = 0, -1
    for index, line in enumerate(lines):
        score = sum(term in line.casefold() for term in terms)
        if score > best_score:
            best_line, best_score = index, score
    start = max(0, best_line - 3)
    end = min(len(lines), start + 16)
    return "\n".join(lines[start:end])[:max_chars], start + 1, end


def search(
    root: Path,
    query: str,
    limit: int = 8,
    max_tokens: int = 2400,
    kind: str | None = None,
) -> dict[str, Any]:
    if not query.strip() or not 1 <= limit <= 30 or not 128 <= max_tokens <= 8000:
        raise ProjectMemoryError("MEMORY_SEARCH_ARGUMENTS_INVALID")
    root = root.resolve(strict=True)
    catalog = _load_catalog(root)
    terms = [term for term in query.casefold().split() if term]
    ranked = []
    for record in catalog["records"]:
        if kind and record.get("kind") != kind:
            continue
        title = str(record.get("title", "")).casefold()
        path = str(record.get("path", "")).casefold()
        summary = str(record.get("summary", "")).casefold()
        headings = " ".join(record.get("headings", [])).casefold()
        score = 12 if query.casefold() in title else 0
        score += 8 if query.casefold() in path else 0
        for term in terms:
            score += 7 if term in title else 0
            score += 5 if term in path else 0
            score += 3 if term in headings else 0
            score += 2 if term in summary else 0
            score += 4 if term in record.get("keywords", []) else 0
            score += 1 if term in record.get("tags", []) else 0
        if score:
            ranked.append((score, record))
    ranked.sort(key=lambda item: (-item[0], item[1]["path"]))

    results = []
    for score, record in ranked[:limit]:
        source_path = _safe_source(root, record["path"])
        if _sha(source_path.read_bytes()) != record.get("sha256"):
            raise ProjectMemoryError("MEMORY_CATALOG_STALE_REFRESH_REQUIRED")
        excerpt, line_start, line_end = _excerpt(root, record["path"], query)
        item = {
            "id": record["id"],
            "path": record["path"],
            "kind": record["kind"],
            "title": record["title"],
            "sha256": record["sha256"],
            "score": score,
            "line_start": line_start,
            "line_end": line_end,
            "summary": record["summary"][:220],
            "excerpt": excerpt,
        }
        trial = {"query": query, "results": results + [item]}
        if len(json.dumps(trial, ensure_ascii=False)) // 4 > max_tokens:
            remaining_chars = max_tokens * 3 - len(
                json.dumps({"query": query, "results": results}, ensure_ascii=False)
            )
            if remaining_chars < 128:
                break
            item["excerpt"] = item["excerpt"][:remaining_chars]
            if len(json.dumps({"query": query, "results": results + [item]},
                              ensure_ascii=False)) // 4 > max_tokens:
                break
        results.append(item)

    return {
        "status": "PASS",
        "query": query,
        "result_count": len(results),
        "estimated_tokens": max(1, len(json.dumps(results, ensure_ascii=False)) // 4),
        "token_budget": max_tokens,
        "results": results,
    }


def context(root: Path, query: str | None = None, max_tokens: int = 1200) -> dict[str, Any]:
    if not 128 <= max_tokens <= 8000:
        raise ProjectMemoryError("MEMORY_CONTEXT_BUDGET_INVALID")
    root = root.resolve(strict=True)
    data = _load_object(root / ACTIVE)
    if not (root / CATALOG).is_file():
        refresh_index(root)
    integrity = verify_memory(root)
    raw_analysis = data.get("active_analysis", {})
    analysis_list_limits = {
        "verified_findings": 3,
        "hypotheses": 3,
        "open_questions": 5,
        "evidence_refs": 6,
        "limitations": 3,
    }
    active_analysis = {
        key: str(raw_analysis.get(key, ""))[:360]
        for key in ("analysis_id", "title", "research_question", "objective", "status")
    }
    for key, limit in analysis_list_limits.items():
        active_analysis[key] = [
            str(item)[:240] for item in raw_analysis.get(key, [])[:limit]
        ]
    bounded_lists = {
        "completed": 4,
        "decisions": 4,
        "blockers": 5,
        "next_actions": 5,
        "canonical_sources": 8,
    }
    result = {
        "status": "PASS" if integrity["status"] == "PASS" else "STALE",
        "project_id": data.get("project_id"),
        "project_status": data.get("project_status"),
        "active_workstream": data.get("active_workstream"),
        "current_summary": str(data.get("current_summary", ""))[:360],
        "active_analysis": active_analysis,
        **{
            key: [str(item)[:240] for item in data.get(key, [])[:limit]]
            for key, limit in bounded_lists.items()
        },
        "last_checkpoint": data.get("last_checkpoint"),
        "repository_state": _git(root),
        "memory_integrity": {
            "status": integrity["status"],
            "record_count": integrity["record_count"],
            "stale_count": integrity["stale_count"],
            "checkpoint_count": integrity["checkpoint_chain"]["count"],
        },
        "retrieved_evidence": [],
    }
    if query and integrity["status"] == "PASS":
        current_tokens = max(1, len(json.dumps(result, ensure_ascii=False)) // 4)
        remaining = max_tokens - current_tokens - 50
        if remaining >= 128:
            result["retrieved_evidence"] = search(
                root, query, limit=5, max_tokens=min(remaining, 8000)
            )["results"]
    while len(json.dumps(result, ensure_ascii=False)) // 4 > max_tokens:
        reduced = False
        for key in ("retrieved_evidence", "canonical_sources", "completed", "decisions"):
            if result.get(key):
                result[key].pop()
                reduced = True
                break
        if not reduced:
            for key in ("evidence_refs", "verified_findings", "hypotheses", "open_questions", "limitations"):
                if result["active_analysis"].get(key):
                    result["active_analysis"][key].pop()
                    reduced = True
                    break
        if not reduced:
            result["current_summary"] = str(result.get("current_summary", ""))[:160]
            result["active_analysis"]["objective"] = str(result["active_analysis"]["objective"])[:180]
            break
    result["estimated_tokens"] = max(1, len(json.dumps(result, ensure_ascii=False)) // 4)
    result["token_budget"] = max_tokens
    return result


def show(root: Path, record_id: str, max_tokens: int = 2400) -> dict[str, Any]:
    if not 128 <= max_tokens <= 8000:
        raise ProjectMemoryError("MEMORY_SHOW_BUDGET_INVALID")
    root = root.resolve(strict=True)
    catalog = _load_catalog(root)
    record = next((item for item in catalog["records"] if item.get("id") == record_id), None)
    if record is None:
        raise ProjectMemoryError("MEMORY_RECORD_NOT_FOUND")
    source_path = _safe_source(root, record["path"])
    raw = source_path.read_bytes()
    if _sha(raw) != record.get("sha256"):
        raise ProjectMemoryError("MEMORY_CATALOG_STALE_REFRESH_REQUIRED")
    source_text = raw.decode("utf-8")
    content = source_text[:max_tokens * 3]
    return {
        "status": "PASS",
        "id": record_id,
        "path": record["path"],
        "kind": record["kind"],
        "title": record["title"],
        "sha256": record["sha256"],
        "content": content,
        "truncated": len(content) < len(source_text),
        "token_budget": max_tokens,
    }


def checkpoint(root: Path, input_json: Path) -> dict[str, Any]:
    root = root.resolve(strict=True)
    payload = _load_object(input_json.resolve(strict=True))
    required = {"summary", "completed", "decisions", "blockers", "next_actions", "source_refs"}
    if required - set(payload) or not isinstance(payload.get("summary"), str):
        raise ProjectMemoryError("MEMORY_CHECKPOINT_INPUT_INVALID")
    for key in required - {"summary"}:
        if not isinstance(payload.get(key), list) or any(
            not isinstance(item, str) or not item.strip() for item in payload[key]
        ):
            raise ProjectMemoryError(f"MEMORY_CHECKPOINT_LIST_INVALID:{key}")
    if "active_analysis" in payload:
        analysis = payload["active_analysis"]
        analysis_required = {
            "analysis_id", "title", "research_question", "objective", "status",
            "verified_findings", "hypotheses", "open_questions", "evidence_refs", "limitations",
        }
        if not isinstance(analysis, dict) or analysis_required - set(analysis):
            raise ProjectMemoryError("MEMORY_CHECKPOINT_ACTIVE_ANALYSIS_INVALID")
        for key in ("verified_findings", "hypotheses", "open_questions", "evidence_refs", "limitations"):
            if not isinstance(analysis.get(key), list) or any(not isinstance(item, str) for item in analysis[key]):
                raise ProjectMemoryError(f"MEMORY_CHECKPOINT_ACTIVE_ANALYSIS_LIST_INVALID:{key}")
    chain = verify_checkpoints(root)
    record = {
        "checkpoint_id": f"checkpoint-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}",
        "created_utc": _now(),
        "git": _git(root),
        **payload,
        "previous_record_sha256": chain["last_hash"],
    }
    record["record_sha256"] = _sha(_canonical(record))
    log_path = root / CHECKPOINTS
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        stream.flush()
        os.fsync(stream.fileno())

    active = _load_object(root / ACTIVE)
    active.update({
        "updated_utc": record["created_utc"],
        "current_summary": payload["summary"],
        "completed": payload["completed"],
        "decisions": payload["decisions"],
        "blockers": payload["blockers"],
        "next_actions": payload["next_actions"],
        "last_checkpoint": record["checkpoint_id"],
        "last_checkpoint_sha256": record["record_sha256"],
    })
    if "active_analysis" in payload:
        active["active_analysis"] = payload["active_analysis"]
    _atomic_json(root / ACTIVE, active)
    return {
        "status": "PASS",
        "checkpoint_id": record["checkpoint_id"],
        "record_sha256": record["record_sha256"],
        "checkpoint_count": chain["count"] + 1,
        "git": record["git"],
    }



def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="oncoprecision memory")
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("refresh-index", help="Generate the metadata-only project catalog.")
    context_parser = commands.add_parser("context", help="Return the compact active project context.")
    context_parser.add_argument("--query")
    context_parser.add_argument("--max-tokens", type=int, default=1200)
    search_parser = commands.add_parser("search", help="Search project records within a token budget.")
    search_parser.add_argument("query")
    search_parser.add_argument("--limit", type=int, default=8)
    search_parser.add_argument("--max-tokens", type=int, default=2400)
    search_parser.add_argument("--kind")
    show_parser = commands.add_parser("show", help="Retrieve one indexed source record.")
    show_parser.add_argument("record_id")
    show_parser.add_argument("--max-tokens", type=int, default=2400)
    checkpoint_parser = commands.add_parser("checkpoint", help="Append a hash-chained analysis checkpoint.")
    checkpoint_parser.add_argument("--input-json", type=Path, required=True)
    commands.add_parser("verify", help="Verify catalog, source hashes and checkpoint chain.")
    args = parser.parse_args(argv)
    root = args.repo_root.expanduser().resolve()
    try:
        if args.action == "refresh-index":
            report = refresh_index(root)
        elif args.action == "context":
            report = context(root, args.query, args.max_tokens)
        elif args.action == "search":
            report = search(root, args.query, args.limit, args.max_tokens, args.kind)
        elif args.action == "show":
            report = show(root, args.record_id, args.max_tokens)
        elif args.action == "checkpoint":
            report = checkpoint(root, args.input_json)
        else:
            report = verify_memory(root)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        reason = str(exc) if isinstance(exc, ProjectMemoryError) else type(exc).__name__
        print(json.dumps({"status": "ERROR", "reason": reason}, indent=2, ensure_ascii=False))
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report.get("status") == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
