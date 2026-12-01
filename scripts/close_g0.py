#!/usr/bin/env python3
"""Seal embedded OncoPrecision assets without importing or executing legacy code.

The tool parses the original notebook export as Python syntax, decodes only the
literal EMBEDDED_FILES dictionary and ZIP payloads, validates every SHA-256
against the committed forensic manifest, and writes a quarantine outside Git.
"""
from __future__ import annotations

import argparse
import ast
import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tokenize
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = REPOSITORY_ROOT / "oncoprecision_arp_aime_colab_v0_2.py"
DEFAULT_MANIFEST = REPOSITORY_ROOT / "docs" / "forensics" / "embedded_artifacts_manifest.json"
MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
MAX_MEMBER_BYTES = 64 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED = 256 * 1024 * 1024


class SealError(RuntimeError):
    """Raised when an asset cannot be safely and reproducibly sealed."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_relative_path(raw: str) -> tuple[str, ...]:
    normalized = str(raw).replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        not normalized
        or path.is_absolute()
        or not path.parts
        or ".." in path.parts
        or re.match(r"^[A-Za-z]:", normalized)
        or any(part in {"", "."} for part in path.parts)
    ):
        raise SealError(f"Ruta insegura en artefacto embebido: {raw!r}")
    return path.parts


def ensure_outside_repository(path: Path, repository_root: Path) -> Path:
    resolved = path.expanduser().resolve()
    root = repository_root.expanduser().resolve()
    if resolved == root or resolved.is_relative_to(root):
        raise SealError("La cuarentena debe permanecer fuera del checkout Git.")
    return resolved


def atomic_write(root: Path, relative: str, data: bytes) -> Path:
    parts = safe_relative_path(relative)
    root_resolved = root.resolve()
    target = root.joinpath(*parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.parent.resolve().is_relative_to(root_resolved):
        raise SealError("La ruta de salida escapa de la cuarentena.")
    if target.is_symlink():
        raise SealError(f"Se rechaza sobrescribir un symlink: {relative}")
    digest = sha256_bytes(data)
    if target.exists():
        if not target.is_file() or sha256_bytes(target.read_bytes()) != digest:
            raise SealError(f"Ya existe un archivo distinto; no se sobrescribe: {relative}")
        return target
    fd, temporary_name = tempfile.mkstemp(prefix=".onco-", suffix=".part", dir=target.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if target.exists() or target.is_symlink():
            raise SealError(f"El destino apareció durante la escritura: {relative}")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def decode_base64_literal(value: str, label: str) -> bytes:
    compact = re.sub(r"\s+", "", value)
    try:
        return base64.b64decode(compact, validate=True)
    except Exception as exc:
        raise SealError(f"Base64 inválido en {label}.") from exc


def assignment_targets(node: ast.Assign | ast.AnnAssign) -> set[str]:
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    return {target.id for target in targets if isinstance(target, ast.Name)}


def extract_assignment_literal(
    source_text: str, variable_name: str, tokens: list[tokenize.TokenInfo] | None = None
) -> Any:
    if tokens is None:
        try:
            tokens = list(tokenize.generate_tokens(io.StringIO(source_text).readline))
        except (tokenize.TokenError, IndentationError) as exc:
            raise SealError(f"No se pudieron tokenizar los literales del notebook: {exc}") from exc

    ignored = {
        tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT,
        tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER,
    }
    assignments: list[str] = []
    lines = source_text.splitlines()

    for index, token in enumerate(tokens):
        if token.type != tokenize.NAME or token.string != variable_name:
            continue

        cursor = index + 1
        while cursor < len(tokens) and tokens[cursor].type in ignored:
            cursor += 1
        if cursor >= len(tokens) or tokens[cursor].type != tokenize.OP or tokens[cursor].string != "=":
            continue

        cursor += 1
        while cursor < len(tokens) and tokens[cursor].type in ignored:
            cursor += 1
        if cursor >= len(tokens):
            raise SealError(f"Asignación {variable_name} incompleta.")
        first = tokens[cursor]
        if first.type != tokenize.OP or first.string not in {"{", "[", "("}:
            raise SealError(f"El valor de {variable_name} no es un literal compuesto.")

        pairs = {")": "(", "]": "[", "}": "{"}
        stack: list[str] = []
        last: tokenize.TokenInfo | None = None
        for current in tokens[cursor:]:
            if current.type == tokenize.OP:
                if current.string in {"{", "[", "("}:
                    stack.append(current.string)
                elif current.string in pairs:
                    if not stack or stack[-1] != pairs[current.string]:
                        raise SealError(f"Delimitadores desbalanceados en {variable_name}.")
                    stack.pop()
                    if not stack:
                        last = current
                        break
        if last is None:
            raise SealError(f"No se encontró el cierre del literal {variable_name}.")

        start_line, start_col = first.start
        end_line, end_col = last.end
        if start_line == end_line:
            expression = lines[start_line - 1][start_col:end_col]
        else:
            pieces = [lines[start_line - 1][start_col:]]
            pieces.extend(lines[start_line:end_line - 1])
            pieces.append(lines[end_line - 1][:end_col])
            expression = "\n".join(pieces)
        assignments.append(expression)

    if len(assignments) != 1:
        raise SealError(
            f"Se esperaba una única asignación literal {variable_name}; encontradas: {len(assignments)}."
        )
    try:
        return ast.literal_eval(assignments[0])
    except Exception as exc:
        raise SealError(f"El literal {variable_name} no se puede evaluar estáticamente.") from exc


def parse_embedded_python(source_text: str, expected: dict[str, dict[str, Any]]) -> dict[str, bytes]:
    values = extract_assignment_literal(source_text, "EMBEDDED_FILES")
    if not isinstance(values, dict) or not all(
        isinstance(key, str) and isinstance(value, str)
        for key, value in values.items()
    ):
        raise SealError("EMBEDDED_FILES debe ser un diccionario literal str -> str.")

    decoded: dict[str, bytes] = {}
    for raw_path, encoded in values.items():
        path = "/".join(safe_relative_path(raw_path))
        if path in decoded:
            raise SealError(f"Ruta Python embebida duplicada: {path}")
        decoded[path] = decode_base64_literal(encoded, path)

    if set(decoded) != set(expected):
        raise SealError(
            "Inventario de módulos distinto al manifiesto. "
            f"Faltan={sorted(set(expected) - set(decoded))}; "
            f"sobran={sorted(set(decoded) - set(expected))}."
        )
    for path, payload in decoded.items():
        item = expected[path]
        if len(payload) != int(item["size_bytes"]) or sha256_bytes(payload) != item["sha256"]:
            raise SealError(f"Integridad fallida para el módulo embebido {path}.")
        if path.lower().endswith(".py"):
            validate_python_syntax(path, payload)
    return decoded


def validate_python_syntax(path: str, payload: bytes) -> dict[str, str]:
    """Parse recovered Python as syntax only; never compile or execute it."""
    try:
        source = payload.decode("utf-8")
        ast.parse(source, filename=path)
    except UnicodeDecodeError as exc:
        raise SealError(f"El módulo Python embebido no es UTF-8 válido: {path}.") from exc
    except SyntaxError as exc:
        raise SealError(
            f"Sintaxis Python inválida en {path}: línea {exc.lineno}, columna {exc.offset}."
        ) from exc
    return {"path": path, "status": "SYNTAX_PASS"}


def read_zip_payloads(
    source_text: str, expected_archives: list[dict[str, Any]]
) -> list[tuple[int, str, bytes]]:
    expected_counts = Counter(item["sha256"] for item in expected_archives)
    candidates: list[tuple[int, str, bytes]] = []
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source_text).readline)
        for token in tokens:
            if token.type != tokenize.STRING:
                continue
            try:
                literal = ast.literal_eval(token.string)
            except Exception:
                continue
            if not isinstance(literal, str) or len(literal) < 64:
                continue
            try:
                payload = decode_base64_literal(literal, f"línea {token.start[0]}")
            except SealError:
                continue
            if len(payload) > MAX_ARCHIVE_BYTES:
                raise SealError(f"ZIP embebido demasiado grande en línea {token.start[0]}.")
            if not zipfile.is_zipfile(io.BytesIO(payload)):
                continue
            digest = sha256_bytes(payload)
            candidates.append((int(token.start[0]), digest, payload))
    except (tokenize.TokenError, IndentationError) as exc:
        raise SealError(f"No se pudieron tokenizar los literales del notebook: {exc}") from exc

    actual_counts = Counter(digest for _, digest, _ in candidates)
    if actual_counts != expected_counts:
        raise SealError(
            "Las inclusiones ZIP no coinciden con el manifiesto. "
            f"Esperado={dict(expected_counts)}; observado={dict(actual_counts)}."
        )
    if len(candidates) != len(expected_archives):
        raise SealError(
            f"Se esperaban {len(expected_archives)} inclusiones ZIP y se hallaron {len(candidates)}."
        )
    return sorted(candidates, key=lambda item: (item[0], item[1]))


def validate_and_extract_zip(
    payload: bytes,
    digest: str,
    expected_members: list[dict[str, Any]],
    output_root: Path,
) -> list[dict[str, Any]]:
    observed: dict[str, dict[str, Any]] = {}
    total_size = 0
    with zipfile.ZipFile(io.BytesIO(payload), "r") as archive:
        infos = archive.infolist()
        if len(infos) > 20000:
            raise SealError(f"Demasiados miembros en ZIP {digest[:12]}.")
        preflight_total = 0
        for info in infos:
            if info.is_dir():
                continue
            safe_relative_path(info.filename)
            if info.file_size > MAX_MEMBER_BYTES:
                raise SealError(f"Miembro ZIP excede el límite permitido: {info.filename}")
            mode = (info.external_attr >> 16) & 0xFFFF
            if (mode & 0o170000) == 0o120000:
                raise SealError(f"Symlink dentro de ZIP rechazado: {info.filename}")
            if info.flag_bits & 0x1:
                raise SealError(f"Miembro ZIP cifrado no permitido: {info.filename}")
            preflight_total += info.file_size
            if preflight_total > MAX_TOTAL_UNCOMPRESSED:
                raise SealError("El tamaño total descomprimido excede el límite de cuarentena.")
        bad_member = archive.testzip()
        if bad_member:
            raise SealError(f"CRC inválido en {digest[:12]}: {bad_member}")
        for info in infos:
            if info.is_dir():
                continue
            parts = safe_relative_path(info.filename)
            if info.file_size > MAX_MEMBER_BYTES:
                raise SealError(f"Miembro ZIP excede el límite permitido: {info.filename}")
            mode = (info.external_attr >> 16) & 0xFFFF
            if (mode & 0o170000) == 0o120000:
                raise SealError(f"Symlink dentro de ZIP rechazado: {info.filename}")
            if info.flag_bits & 0x1:
                raise SealError(f"Miembro ZIP cifrado no permitido: {info.filename}")
            total_size += info.file_size
            if total_size > MAX_TOTAL_UNCOMPRESSED:
                raise SealError("El tamaño total descomprimido excede el límite de cuarentena.")
            with archive.open(info, "r") as stream:
                content = stream.read(MAX_MEMBER_BYTES + 1)
            if len(content) != info.file_size or len(content) > MAX_MEMBER_BYTES:
                raise SealError(f"Tamaño anómalo al leer {info.filename}")
            relative = "/".join(parts)
            if relative in observed:
                raise SealError(f"Miembro ZIP duplicado: {relative}")
            member_digest = sha256_bytes(content)
            member_record = {
                "path": relative,
                "size_bytes": len(content),
                "sha256": member_digest,
            }
            if relative.lower().endswith(".py"):
                member_record["syntax_check"] = validate_python_syntax(relative, content)
            observed[relative] = member_record
            atomic_write(output_root, f"zip_members/{digest}/{relative}", content)

    expected = {
        item["path"]: item
        for item in expected_members
    }
    if set(observed) != set(expected):
        raise SealError(
            f"Miembros distintos en ZIP {digest[:12]}. "
            f"Faltan={sorted(set(expected) - set(observed))}; "
            f"sobran={sorted(set(observed) - set(expected))}."
        )
    for path, item in observed.items():
        source = expected[path]
        if item["size_bytes"] != int(source["size_bytes"]) or item["sha256"] != source["sha256"]:
            raise SealError(f"SHA/size no coincide para el miembro {path}.")
    return [observed[key] for key in sorted(observed)]


def read_git_blob_from_head(repository_root: Path, relative_path: str) -> bytes:
    """Read canonical committed bytes from Git without trusting the worktree.

    This avoids Windows CRLF conversion and local antivirus quarantine effects.
    The command reads an object from the local Git database; it does not execute
    the notebook or any recovered module and does not access the network.
    """
    parts = safe_relative_path(relative_path)
    normalized = "/".join(parts)
    root = repository_root.expanduser().resolve()

    top = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, check=False,
    )
    if top.returncode != 0:
        raise SealError("No se pudo identificar la raíz del repositorio Git local.")
    if Path(top.stdout.strip()).resolve() != root:
        raise SealError("La raíz Git local no coincide con el repositorio esperado.")

    branch = subprocess.run(
        ["git", "-C", str(root), "branch", "--show-current"],
        capture_output=True, text=True, check=False,
    )
    if branch.returncode != 0 or branch.stdout.strip() != "sprint/S0":
        raise SealError("La lectura del blob original requiere estar en la rama sprint/S0.")

    result = subprocess.run(
        ["git", "-C", str(root), "cat-file", "blob", f"HEAD:{normalized}"],
        capture_output=True, check=False,
    )
    if result.returncode != 0:
        raise SealError(
            f"No se pudo leer el blob comprometido HEAD:{normalized} desde el almacén Git local."
        )
    return result.stdout


def write_quarantine_manifest(output_root: Path, report: dict[str, Any]) -> Path:
    """Write a quarantine manifest idempotently without replacing conflicting evidence.

    The extraction timestamp is observational metadata. A repeated extraction of
    the same sealed source and artifacts must reuse the first timestamp instead
    of failing solely because a new wall-clock timestamp was generated.
    """
    relative = "g0_quarantine_manifest.json"
    target = output_root / relative
    if target.is_symlink():
        raise SealError("Se rechaza sobrescribir un symlink: g0_quarantine_manifest.json")

    if target.exists():
        if not target.is_file():
            raise SealError("El manifiesto de cuarentena existente no es un archivo regular.")
        try:
            previous = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise SealError("El manifiesto de cuarentena existente no es JSON válido; se preserva.") from exc
        previous_semantic = dict(previous) if isinstance(previous, dict) else None
        current_semantic = dict(report)
        if previous_semantic is None:
            raise SealError("El manifiesto de cuarentena existente tiene una estructura inválida; se preserva.")
        previous_created = previous_semantic.pop("created_utc", None)
        current_semantic.pop("created_utc", None)
        if previous_semantic != current_semantic:
            raise SealError(
                "Ya existe un manifiesto de cuarentena con contenido distinto; "
                "no se sobrescribe evidencia previa."
            )
        if isinstance(previous_created, str) and previous_created:
            report["created_utc"] = previous_created
        return target

    atomic_write(
        output_root,
        relative,
        (json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
    )
    return target


def seal_assets(
    source_path: Path,
    forensic_manifest_path: Path,
    output_root: Path,
    repository_root: Path = REPOSITORY_ROOT,
) -> dict[str, Any]:
    source_path = source_path.expanduser().resolve()
    forensic_manifest_path = forensic_manifest_path.expanduser().resolve()
    output_root = ensure_outside_repository(output_root, repository_root)
    source_bytes = source_path.read_bytes()
    source_sha = sha256_bytes(source_bytes)
    manifest = json.loads(forensic_manifest_path.read_text(encoding="utf-8"))
    root_entry = manifest["root_source"]
    if source_path.name != root_entry["path"]:
        raise SealError("El archivo fuente no coincide con la ruta del manifiesto.")
    if len(source_bytes) != int(root_entry["size_bytes"]) or source_sha != root_entry["sha256"]:
        raise SealError("El notebook original no coincide con su SHA-256 sellado.")

    try:
        source_text = source_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SealError("El notebook original no es UTF-8 válido.") from exc

    expected_python = {item["path"]: item for item in manifest["decoded_embedded_python"]}
    python_payloads = parse_embedded_python(source_text, expected_python)
    for relative, payload in python_payloads.items():
        atomic_write(output_root, f"embedded_python/{relative}", payload)

    expected_archives = manifest["embedded_zip_archives"]
    zip_payloads = read_zip_payloads(source_text, expected_archives)
    expected_by_digest: dict[str, dict[str, Any]] = {}
    for item in expected_archives:
        previous = expected_by_digest.get(item["sha256"])
        if previous is not None and previous["members"] != item["members"]:
            raise SealError(f"Manifiestos incompatibles para ZIP duplicado {item['sha256']}.")
        expected_by_digest[item["sha256"]] = item

    archives: dict[str, dict[str, Any]] = {}
    occurrences: list[dict[str, Any]] = []
    for line, digest, payload in zip_payloads:
        expected_item = expected_by_digest[digest]
        atomic_write(output_root, f"archives/{digest}.zip", payload)
        if digest not in archives:
            members = validate_and_extract_zip(
                payload, digest, expected_item["members"], output_root
            )
            archives[digest] = {
                "sha256": digest,
                "size_bytes": len(payload),
                "members": members,
            }
        occurrences.append({"line_in_notebook": line, "sha256": digest})

    report = {
        "schema_version": "1.0",
        "status": "STATIC_EXTRACTION_PASS",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "source_file": source_path.name,
        "source_sha256": source_sha,
        "source_size_bytes": len(source_bytes),
        "embedded_python_count": len(python_payloads),
        "embedded_python": [
            {
                "path": path,
                "size_bytes": len(payload),
                "sha256": sha256_bytes(payload),
                "syntax_check": validate_python_syntax(path, payload) if path.lower().endswith(".py") else None,
            }
            for path, payload in sorted(python_payloads.items())
        ],
        "zip_python_syntax_count": sum(
            1 for archive in archives.values()
            for member in archive["members"]
            if member["path"].lower().endswith(".py")
        ),
        "zip_inclusion_count": len(occurrences),
        "unique_zip_count": len(archives),
        "zip_occurrences": occurrences,
        "archives": [archives[key] for key in sorted(archives)],
        "legacy_code_executed": False,
        "network_accessed": False,
        "training_executed": False,
        "clinical_use": False,
    }
    write_quarantine_manifest(output_root, report)
    return report


def create_offline_backup(
    repository_root: Path,
    source_path: Path,
    forensic_manifest_path: Path,
    quarantine_root: Path,
    backup_root: Path,
) -> dict[str, Any]:
    """Create a backup only after physical independence has been established."""
    try:
        import g0_backup
        result = g0_backup.create_verified_backup(
            repository_root=repository_root,
            quarantine_root=quarantine_root,
            destination=backup_root,
        )
    except Exception as exc:
        raise SealError(f"El respaldo físico no pudo validarse: {type(exc).__name__}: {exc}") from exc
    if result.get("status") != "BACKUP_CONTENTS_PASS":
        raise SealError(
            "No se completó un respaldo físicamente independiente: "
            + str(result.get("reason") or result.get("manual_required") or result.get("status"))
        )
    return result


def default_quarantine_root() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "OncoPrecision" / "quarantine" / "S0"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sella los blobs embebidos de OncoPrecision sin ejecutar código heredado."
    )
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--output-root", type=Path, default=default_quarantine_root())
    parser.add_argument("--backup-root", type=Path, default=None)
    parser.add_argument(
        "--source-from-git",
        action="store_true",
        help="Lee el notebook directamente desde el blob HEAD de sprint/S0; ignora conversiones CRLF del worktree.",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Realiza extracción/hash en un directorio de trabajo temporal; no crea backup offline.",
    )
    args = parser.parse_args(argv)

    output_temporary = None
    source_temporary = None
    output_root = args.output_root
    source_path = args.source.expanduser().resolve()
    try:
        if args.source_from_git:
            manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
            root_entry = manifest["root_source"]
            try:
                relative_source = source_path.relative_to(REPOSITORY_ROOT.resolve()).as_posix()
            except ValueError as exc:
                raise SealError("--source-from-git solo admite fuentes dentro del repositorio.") from exc
            if relative_source != root_entry["path"] or source_path.name != root_entry["path"]:
                raise SealError("La fuente Git no coincide con la ruta sellada del manifiesto.")
            source_bytes = read_git_blob_from_head(REPOSITORY_ROOT, relative_source)
            source_sha = sha256_bytes(source_bytes)
            if (
                len(source_bytes) != int(root_entry["size_bytes"])
                or source_sha != root_entry["sha256"]
            ):
                raise SealError(
                    "El blob HEAD del notebook no coincide con el tamaño/SHA-256 del manifiesto. "
                    "No se ejecuta ni extrae código."
                )
            source_temporary = tempfile.TemporaryDirectory(prefix="oncoprecision-g0-source-")
            source_path = Path(source_temporary.name) / root_entry["path"]
            source_path.write_bytes(source_bytes)
            print("SOURCE_ORIGIN=GIT_BLOB_HEAD")
            print(f"SOURCE_SHA256=PASS ({source_sha})")

        if args.verify_only and output_root == default_quarantine_root():
            output_temporary = tempfile.TemporaryDirectory(prefix="oncoprecision-g0-")
            output_root = Path(output_temporary.name) / "quarantine"

        report = seal_assets(source_path, args.manifest, output_root)
        backup = None
        if args.backup_root and not args.verify_only:
            backup = create_offline_backup(
                REPOSITORY_ROOT,
                source_path,
                args.manifest.resolve(),
                Path(output_root).resolve(),
                args.backup_root,
            )
        print(f"ASSET_EXTRACTION={report['status']}")
        print(f"SOURCE_SHA256={report['source_sha256']}")
        print(
            f"EMBEDDED_PYTHON={report['embedded_python_count']} "
            f"ZIP_INCLUSIONS={report['zip_inclusion_count']} "
            f"UNIQUE_ZIPS={report['unique_zip_count']}"
        )
        print(f"ZIP_PYTHON_SYNTAX_FILES={report['zip_python_syntax_count']}")
        print("RECOVERED_PYTHON_SYNTAX=PASS")
        print("LEGACY_CODE_EXECUTED=FALSE")
        print("NETWORK_ACCESSED=FALSE")
        print("TRAINING_EXECUTED=FALSE")
        print(f"QUARANTINE_ROOT={Path(output_root).resolve()}")
        if backup:
            print(f"BACKUP_PHYSICAL_INDEPENDENCE={backup.get('physical_independence', 'INCOMPLETE')}")
            print(f"BACKUP_CONTENT_INTEGRITY={backup.get('content_integrity', 'INCOMPLETE')}")
            print(f"BACKUP_GIT_BUNDLE={backup.get('git_bundle', 'INCOMPLETE')}")
            print(f"BACKUP_RESTORE_TEST={backup.get('restore_test', 'INCOMPLETE')}")
            print(f"BACKUP_EJECT_STATUS={backup.get('eject_status', 'NOT_CONFIRMED')}")
            print(f"OFFLINE_BACKUP={backup.get('offline_backup', 'INCOMPLETE')}")
            print(f"BACKUP_PATH={backup['directory']}")
        else:
            print("BACKUP_PHYSICAL_INDEPENDENCE=INCOMPLETE")
            print("BACKUP_CONTENT_INTEGRITY=NOT_RUN")
            print("BACKUP_GIT_BUNDLE=NOT_RUN")
            print("BACKUP_RESTORE_TEST=NOT_RUN")
            print("BACKUP_EJECT_STATUS=NOT_CONFIRMED")
            print("OFFLINE_BACKUP=INCOMPLETE")
        print("G0_STAGE=STATIC_EXTRACTION_ONLY")
        print("G0_ACCEPTANCE=NOT_EVALUATED")
        return 0
    except Exception as exc:
        print(f"G0_EXTRACTION=FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    finally:
        if source_temporary is not None:
            source_temporary.cleanup()
        if output_temporary is not None:
            output_temporary.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
