#!/usr/bin/env python3
"""Single-entry, resumable, fail-closed G0 orchestration for Windows."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import close_g0
import g0_acceptance
import g0_backup
import g0_evidence
import g0_sandbox
import g0_windows_storage

VERSION = "1.0.0"
REPOSITORY = "angelitous/Oncoprecision"
SOURCE = "oncoprecision_arp_aime_colab_v0_2.py"
MANIFEST = "docs/forensics/embedded_artifacts_manifest.json"

class OrchestratorError(RuntimeError):
    pass

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()

def state_root() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "OncoPrecision" / "G0"

def run_git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=False
    )
    if check and result.returncode:
        raise OrchestratorError((result.stderr or result.stdout or "Git failed").strip())
    return result

def atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise OrchestratorError("El archivo de estado no puede ser un symlink.")
    temporary = path.with_name(path.name + ".partial")
    payload = (json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    try:
        with temporary.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)

def _load_state(path: Path, commit: str) -> dict[str, Any]:
    if not path.exists():
        return {
            "schema_version": "1.0", "orchestrator_version": VERSION,
            "commit": commit, "run_id": uuid.uuid4().hex,
            "created_utc": utc_now(), "updated_utc": utc_now(),
            "stages": {}, "controls": {}, "backup": None, "sandbox": None,
        }
    old = json.loads(path.read_text(encoding="utf-8"))
    if old.get("commit") != commit:
        history = path.parent / "history" / str(old.get("commit", "unknown"))
        history.mkdir(parents=True, exist_ok=True)
        archive = history / f"{old.get('run_id', uuid.uuid4().hex)}.json"
        if not archive.exists():
            shutil.copy2(path, archive)
        return {
            "schema_version": "1.0", "orchestrator_version": VERSION,
            "commit": commit, "run_id": uuid.uuid4().hex,
            "created_utc": utc_now(), "updated_utc": utc_now(),
            "stages": {}, "controls": {}, "backup": None, "sandbox": None,
            "previous_commit_archived": True,
        }
    if old.get("orchestrator_version") != VERSION:
        # Keep source/quarantine/verified backup; rerun sandbox and evidence on code changes.
        old.setdefault("stages", {}).pop("sandbox", None)
        old.setdefault("stages", {}).pop("evidence", None)
        old["sandbox"] = None
        old["orchestrator_version"] = VERSION
    return old

def _save_state(path: Path, state: dict[str, Any]) -> None:
    state["updated_utc"] = utc_now()
    atomic_json(path, state)

def _acquire_lock(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    stream = (root / "orchestrator.lock").open("a+b")
    if os.name == "nt":
        import msvcrt
        if stream.seek(0, os.SEEK_END) == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            stream.close()
            raise OrchestratorError("Ya existe una ejecución G0 activa.")
    else:
        import fcntl
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            stream.close()
            raise OrchestratorError("Ya existe una ejecución G0 activa.")
    return stream

def _release_lock(stream) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    finally:
        stream.close()

def discover_environment(repo: Path) -> dict[str, Any]:
    report: dict[str, Any] = {
        "schema_version": "1.0", "created_utc": utc_now(),
        "platform": platform.platform(), "system": platform.system(),
        "release": platform.release(), "version": platform.version(),
        "architecture": platform.machine(), "python_version": platform.python_version(),
        "python_executable": sys.executable, "python_base_prefix": sys.base_prefix,
        "python_is_64bit": sys.maxsize > 2**32,
        "git_version": run_git(repo, "--version").stdout.strip(),
        "repository": REPOSITORY, "repository_branch": run_git(repo, "branch", "--show-current").stdout.strip(),
        "repository_commit": run_git(repo, "rev-parse", "HEAD").stdout.strip(),
        "repository_clean": not bool(run_git(repo, "status", "--porcelain").stdout.strip()),
        "repository_root_matches": Path(run_git(repo, "rev-parse", "--show-toplevel").stdout.strip()).resolve() == repo.resolve(),
    }
    if os.name == "nt":
        version = sys.getwindowsversion()
        report["windows"] = {
            "major": version.major, "minor": version.minor, "build": version.build,
            "platform": version.platform, "edition": platform.win32_edition() if hasattr(platform, "win32_edition") else "unknown",
        }
        try:
            report["external_volumes"] = [
                device.public_dict()
                for device in g0_windows_storage.discover_external_volumes(repo)
            ]
        except Exception as exc:
            report["external_volume_detection"] = f"UNAVAILABLE:{type(exc).__name__}"
        report["windows_sandbox_executable"] = str(g0_sandbox._find_sandbox_exe() or "")
        report["windows_sandbox_feature"] = g0_sandbox._feature_status()
    else:
        report["windows"] = None
        report["external_volumes"] = []
        report["windows_sandbox_executable"] = None
    try:
        disk = shutil.disk_usage(repo)
        report["repository_volume_free_bytes"] = disk.free
    except OSError:
        report["repository_volume_free_bytes"] = None
    return report

def validate_repository(repo: Path) -> dict[str, Any]:
    top = Path(run_git(repo, "rev-parse", "--show-toplevel").stdout.strip()).resolve()
    branch = run_git(repo, "branch", "--show-current").stdout.strip()
    commit = run_git(repo, "rev-parse", "HEAD").stdout.strip()
    remote = run_git(repo, "remote", "get-url", "origin").stdout.strip()
    remote_ok = remote in {
        "https://github.com/angelitous/Oncoprecision.git",
        "https://github.com/angelitous/Oncoprecision",
        "git@github.com:angelitous/Oncoprecision.git",
        "ssh://git@github.com/angelitous/Oncoprecision.git",
    }
    dirty = run_git(repo, "status", "--porcelain").stdout.strip()
    if top != repo.resolve():
        raise OrchestratorError("La raíz Git local no coincide con el repositorio esperado.")
    if branch != "sprint/S0":
        raise OrchestratorError("G0 requiere sprint/S0. No se cambia de rama automáticamente.")
    if not remote_ok:
        raise OrchestratorError("origin no corresponde a angelitous/Oncoprecision.")
    if dirty:
        raise OrchestratorError("El checkout contiene cambios locales; no se hace stash/reset ni se sobrescribe.")
    return {
        "schema_version": "1.0", "created_utc": utc_now(), "status": "PASS",
        "repository": REPOSITORY, "branch": branch, "commit": commit,
        "origin_verified": True, "worktree_clean": True,
        "main_modified": False, "force_push_used": False,
    }

def _verify_quarantine(root: Path, source_sha: str, forensic: dict[str, Any]) -> bool:
    manifest_path = root / "g0_quarantine_manifest.json"
    if not manifest_path.is_file():
        return False
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if data.get("status") != "STATIC_EXTRACTION_PASS" or data.get("source_sha256") != source_sha:
            return False
        def valid(relative: str, size: int, sha: str) -> bool:
            path = root / relative
            return path.is_file() and not path.is_symlink() and path.stat().st_size == size and close_g0.sha256_bytes(path.read_bytes()) == sha
        expected_python = {item["path"]: item for item in forensic.get("decoded_embedded_python", [])}
        observed_python = {item["path"]: item for item in data.get("embedded_python", [])}
        if set(expected_python) != set(observed_python):
            return False
        for path, expected in expected_python.items():
            item = observed_python[path]
            if item.get("sha256") != expected["sha256"] or item.get("size_bytes") != int(expected["size_bytes"]):
                return False
            if not valid(f"embedded_python/{path}", item["size_bytes"], item["sha256"]):
                return False
        expected_archives = {}
        for item in forensic.get("embedded_zip_archives", []):
            expected_archives[item["sha256"]] = item
        observed_archives = {item["sha256"]: item for item in data.get("archives", [])}
        if set(expected_archives) != set(observed_archives):
            return False
        for digest, expected in expected_archives.items():
            archive = observed_archives[digest]
            if archive.get("size_bytes") != int(expected["size_bytes"]):
                return False
            if not valid(f"archives/{digest}.zip", archive["size_bytes"], digest):
                return False
            expected_members = {member["path"]: member for member in expected.get("members", [])}
            observed_members = {member["path"]: member for member in archive.get("members", [])}
            if set(expected_members) != set(observed_members):
                return False
            for relative, member in expected_members.items():
                observed = observed_members[relative]
                if observed.get("sha256") != member["sha256"] or observed.get("size_bytes") != int(member["size_bytes"]):
                    return False
                if not valid(f"zip_members/{digest}/{relative}", observed["size_bytes"], observed["sha256"]):
                    return False
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False

def archive_unverified_quarantine(
    repository_root: Path, quarantine_root: Path, persistent_root: Path, commit: str
) -> Path | None:
    """Preserve a stale/partial quarantine outside Git before starting a clean extraction."""
    if not quarantine_root.exists() and not quarantine_root.is_symlink():
        return None
    if quarantine_root.is_symlink() or not quarantine_root.is_dir():
        raise OrchestratorError("La cuarentena previa no es un directorio seguro; se detiene sin modificarla.")
    repository = repository_root.resolve()
    quarantine = quarantine_root.resolve()
    history = persistent_root / "quarantine-history" / commit
    if quarantine.is_relative_to(repository) or history.resolve().is_relative_to(repository):
        raise OrchestratorError("El historial de cuarentena debe permanecer fuera del repositorio Git.")
    history.mkdir(parents=True, exist_ok=True)
    archive = history / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    if archive.exists() or archive.is_symlink():
        raise OrchestratorError("La ruta de archivo de cuarentena ya existe; no se sobrescribe.")
    os.replace(quarantine_root, archive)
    return archive


def _get_git_blob(repo: Path, path: str) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "blob", f"HEAD:{path}"],
        capture_output=True, check=False
    )
    if result.returncode:
        raise OrchestratorError(f"No se pudo recuperar el blob Git: {path}")
    return result.stdout

def _confirm_backup_disconnect(backup: dict[str, Any]) -> bool:
    root = Path(backup["volume_root"])
    print("")
    print("MANUAL_REQUIRED=SAFE_EJECT_AND_DISCONNECT")
    print(f"Expulsa de forma segura el dispositivo externo {root} desde Windows.")
    input("Cuando Windows confirme la expulsión y la unidad ya no esté montada, presiona Enter: ")
    if root.exists():
        print("El volumen continúa montado; no se declara OFFLINE_BACKUP=PASS.")
        return False
    return True

def run(repo: Path, timeout_seconds: int = 1800) -> int:
    repo = repo.expanduser().resolve()
    persistent = state_root()
    lock = _acquire_lock(persistent)
    try:
        state_path = persistent / "state.json"
        try:
            git_report = validate_repository(repo)
        except Exception as exc:
            print(f"REPOSITORY_INTEGRITY=FAIL: {exc}")
            return 20
        commit = git_report["commit"]
        state = _load_state(state_path, commit)
        state["branch"] = git_report["branch"]
        state["repository"] = REPOSITORY
        state["commit"] = commit
        _save_state(state_path, state)
        print("ONCOPRECISION G0 AUTONOMOUS ENGINEERING SYSTEM")
        print(f"COMMIT={commit}")
        print(f"RUN_ID={state['run_id']}")

        reports: dict[str, dict[str, Any]] = {}
        env = discover_environment(repo)
        reports["environment_report"] = env
        state["stages"]["environment"] = {"status": "PASS", "completed_utc": utc_now()}
        print("[1/10] ENVIRONMENT_DISCOVERY=PASS")
        print("[2/10] REPOSITORY_INTEGRITY=PASS")
        _save_state(state_path, state)

        forensic_path = repo / MANIFEST
        forensic = json.loads(forensic_path.read_text(encoding="utf-8"))
        expected = forensic["root_source"]
        source_blob = _get_git_blob(repo, SOURCE)
        observed_sha = close_g0.sha256_bytes(source_blob)
        source_report = {
            "schema_version": "1.0", "created_utc": utc_now(),
            "status": "PASS" if observed_sha == expected["sha256"] and len(source_blob) == int(expected["size_bytes"]) else "FAIL",
            "source_path_in_repo": SOURCE, "source_sha256": observed_sha,
            "expected_sha256": expected["sha256"], "size_bytes": len(source_blob),
            "source_origin": "GIT_BLOB_HEAD",
        }
        reports["source_integrity"] = source_report
        if source_report["status"] != "PASS":
            reports["extraction_report"] = {"status": "NOT_RUN", "reason": "source_integrity_failed"}
            raise OrchestratorError("El blob de origen no coincide con el manifiesto SHA-256 sellado.")
        state["stages"]["source"] = {"status": "PASS", "sha256": observed_sha, "completed_utc": utc_now()}
        print("[3/10] SOURCE_VERIFICATION=PASS")
        _save_state(state_path, state)

        quarantine = persistent.parent / "quarantine" / "S0"
        if _verify_quarantine(quarantine, observed_sha, forensic):
            extraction = json.loads((quarantine / "g0_quarantine_manifest.json").read_text(encoding="utf-8"))
            extraction["reused_existing_quarantine"] = True
            print("QUARANTINE_REUSE=PASS")
        else:
            archived_quarantine = archive_unverified_quarantine(repo, quarantine, persistent, commit)
            if archived_quarantine is not None:
                state["previous_quarantine_archive"] = str(archived_quarantine)
                print(f"PREVIOUS_QUARANTINE_PRESERVED={archived_quarantine}")
                _save_state(state_path, state)
            with tempfile.TemporaryDirectory(prefix="onco-g0-source-") as temp:
                source_path = Path(temp) / SOURCE
                source_path.write_bytes(source_blob)
                extraction = close_g0.seal_assets(source_path, forensic_path, quarantine, repo)
            extraction["reused_existing_quarantine"] = False
        reports["extraction_report"] = extraction
        if extraction.get("status") != "STATIC_EXTRACTION_PASS" or not _verify_quarantine(quarantine, observed_sha, forensic):
            raise OrchestratorError("La cuarentena no superó la validación posterior a escritura.")
        state["stages"]["static_extraction"] = {"status": "PASS", "completed_utc": utc_now()}
        state["stages"]["quarantine"] = {"status": "PASS", "completed_utc": utc_now()}
        print("[4/10] STATIC_EXTRACTION=PASS")
        print("[5/10] QUARANTINE_PERSISTENCE=PASS")
        _save_state(state_path, state)

        backup = state.get("backup") or {}
        if backup.get("offline_backup") != "PASS":
            if backup.get("status") == "BACKUP_CONTENTS_PASS":
                ejected = _confirm_backup_disconnect(backup)
                if not ejected:
                    backup["offline_backup"] = "INCOMPLETE"
                    state["backup"] = backup
                    _save_state(state_path, state)
                    reports["backup_report"] = backup
                    return _finish_incomplete(repo, state_path, state, reports, git_report, "SAFE_EJECT_AND_DISCONNECT")
                backup["eject_status"] = "USER_CONFIRMED_AND_DISCONNECTED"
                backup["offline_backup"] = "PASS"
            else:
                backup = g0_backup.create_verified_backup(repo, quarantine)
                state["backup"] = backup
                _save_state(state_path, state)
                if backup.get("status") != "BACKUP_CONTENTS_PASS":
                    reports["backup_report"] = backup
                    return _finish_incomplete(repo, state_path, state, reports, git_report, backup.get("manual_required") or "BACKUP_BLOCKED")
                ejected = _confirm_backup_disconnect(backup)
                if not ejected:
                    backup["offline_backup"] = "INCOMPLETE"
                    state["backup"] = backup
                    _save_state(state_path, state)
                    reports["backup_report"] = backup
                    return _finish_incomplete(repo, state_path, state, reports, git_report, "SAFE_EJECT_AND_DISCONNECT")
                backup["eject_status"] = "USER_CONFIRMED_AND_DISCONNECTED"
                backup["offline_backup"] = "PASS"
            state["backup"] = backup
        reports["backup_report"] = backup
        state["stages"]["backup"] = {"status": "PASS", "completed_utc": utc_now()}
        print("[6/10] PHYSICAL_BACKUP=PASS")
        print("[7/10] BACKUP_RESTORE_TEST=PASS")
        _save_state(state_path, state)

        sandbox_report = state.get("sandbox")
        if not sandbox_report or sandbox_report.get("legacy_sandbox") != "PASS":
            sandbox_report = g0_sandbox.run_sandbox(
                quarantine, persistent / "sandbox-runs", timeout_seconds=timeout_seconds
            )
            state["sandbox"] = sandbox_report
            _save_state(state_path, state)
        reports["sandbox_report"] = sandbox_report
        reports["test_report"] = {
            "schema_version": "1.0", "created_utc": utc_now(),
            "status": sandbox_report.get("legacy_tests", "INCOMPLETE"),
            "tests_executed": sandbox_report.get("tests_executed", 0),
            "tests_passed": sandbox_report.get("tests_passed", 0),
            "tests_failed": sandbox_report.get("tests_failed", 0),
            "tests_skipped": sandbox_report.get("tests_skipped", 0),
            "test_modules": sandbox_report.get("test_modules", []),
        }
        if sandbox_report.get("network_isolation") == "FAIL":
            state["critical_failures"] = list(set(state.get("critical_failures", [])) | {"SANDBOX_NETWORK_ISOLATION_FAILED"})
        if sandbox_report.get("tests_failed", 0):
            state["critical_failures"] = list(set(state.get("critical_failures", [])) | {"LEGACY_TEST_FAILURE"})
        print(f"[8/10] LEGACY_SANDBOX={sandbox_report.get('legacy_sandbox', 'NOT_RUN')}")
        print(f"LEGACY_TESTS_EXECUTED={sandbox_report.get('tests_executed', 0)}")
        print(f"LEGACY_TESTS_PASSED={sandbox_report.get('tests_passed', 0)}")
        print(f"LEGACY_TESTS_FAILED={sandbox_report.get('tests_failed', 0)}")
        print(f"LEGACY_TESTS_SKIPPED={sandbox_report.get('tests_skipped', 0)}")
        _save_state(state_path, state)

        controls = {
            "source_integrity": source_report["status"] == "PASS",
            "static_extraction": extraction.get("status") == "STATIC_EXTRACTION_PASS",
            "quarantine_persisted": _verify_quarantine(quarantine, observed_sha, forensic),
            "backup_physical_independence": backup.get("physical_independence") == "PASS",
            "backup_content_integrity": backup.get("content_integrity") == "PASS",
            "backup_git_bundle": backup.get("git_bundle") == "PASS",
            "backup_restore_test": backup.get("restore_test") == "PASS",
            "backup_ejected": backup.get("offline_backup") == "PASS" and backup.get("eject_status") == "USER_CONFIRMED_AND_DISCONNECTED",
            "sandbox_real": sandbox_report.get("legacy_sandbox") == "PASS",
            "sandbox_network_isolation": sandbox_report.get("network_isolation") == "PASS",
            "sandbox_host_filesystem_isolation": sandbox_report.get("host_filesystem_isolation") == "PASS",
            "legacy_tests": sandbox_report.get("legacy_tests") == "PASS",
            "evidence_complete": False,
            "git_integrity": git_report.get("status") == "PASS",
        }
        failures = state.get("critical_failures", [])
        acceptance = g0_acceptance.evaluate(controls, failures)
        run_evidence = persistent / "evidence" / f"{commit[:12]}-{state['run_id']}"
        reports["git_integrity"] = git_report
        reports["acceptance_report"] = acceptance
        first_evidence = g0_evidence.write_evidence(run_evidence, reports)
        verified_evidence = g0_evidence.verify_evidence(run_evidence)
        controls["evidence_complete"] = first_evidence.get("status") == "PASS" and verified_evidence.get("status") == "PASS"
        acceptance = g0_acceptance.evaluate(controls, failures)
        reports["acceptance_report"] = acceptance
        final_evidence = g0_evidence.write_evidence(run_evidence, reports)
        verified_evidence = g0_evidence.verify_evidence(run_evidence)
        if verified_evidence.get("status") != "PASS":
            acceptance = g0_acceptance.evaluate(controls, ["EVIDENCE_INTEGRITY_FAILED"])
        state["controls"] = controls
        state["acceptance"] = acceptance
        state["evidence"] = {**final_evidence, **verified_evidence}
        state["stages"]["evidence"] = {"status": verified_evidence["status"], "completed_utc": utc_now()}
        _save_state(state_path, state)
        print("[9/10] EVIDENCE_SEALED=" + verified_evidence["status"])
        print("[10/10] G0_GATE=" + acceptance["gate"])

        tag_report = {"status": "NOT_CREATED", "reason": "G0_GATE_NOT_PASS"}
        if acceptance["gate"] == "PASS":
            tag_report = g0_acceptance.create_g0_tag(repo, commit, acceptance)
            state["tag"] = tag_report
            _save_state(state_path, state)
            print("G0_TAG=" + tag_report.get("status", "UNKNOWN"))
        else:
            state["tag"] = tag_report
            print("G0_TAG=NOT_CREATED")
        # Seal the tag decision into the local acceptance report without changing its gate.
        reports["acceptance_report"]["tag"] = tag_report
        final_evidence = g0_evidence.write_evidence(run_evidence, reports)
        g0_evidence.verify_evidence(run_evidence)
        state["evidence"] = final_evidence
        _save_state(state_path, state)
        print(f"EVIDENCE_DIRECTORY={run_evidence}")
        print(f"G0_GATE={acceptance['gate']}")
        if acceptance["gate"] == "PASS" and tag_report.get("status") == "PASS":
            return 0
        return 20 if acceptance["gate"] == "FAIL" else 10
    except Exception as exc:
        print(f"G0_ORCHESTRATION_ERROR={type(exc).__name__}: {exc}")
        state = locals().get("state")
        if isinstance(state, dict):
            state.setdefault("errors", []).append({"created_utc": utc_now(), "type": type(exc).__name__, "message": str(exc)[:1000]})
            _save_state(state_path, state)
        return 20
    finally:
        _release_lock(lock)

def _finish_incomplete(repo: Path, state_path: Path, state: dict[str, Any],
                       reports: dict[str, dict[str, Any]], git_report: dict[str, Any],
                       manual_required: str | None) -> int:
    reports.setdefault("sandbox_report", state.get("sandbox") or {"status": "NOT_RUN"})
    reports.setdefault("test_report", {"status": "NOT_RUN"})
    reports["git_integrity"] = git_report
    controls = {key: False for key in g0_acceptance.REQUIRED_CONTROLS}
    controls["source_integrity"] = reports.get("source_integrity", {}).get("status") == "PASS"
    controls["static_extraction"] = reports.get("extraction_report", {}).get("status") == "STATIC_EXTRACTION_PASS"
    controls["quarantine_persisted"] = reports["extraction_report"].get("status") == "STATIC_EXTRACTION_PASS"
    controls["git_integrity"] = git_report.get("status") == "PASS"
    acceptance = g0_acceptance.evaluate(controls, state.get("critical_failures", []))
    reports["acceptance_report"] = acceptance
    evidence_root = state_root() / "evidence" / f"{state['commit'][:12]}-{state['run_id']}"
    evidence = g0_evidence.write_evidence(evidence_root, reports)
    state["controls"] = controls
    state["acceptance"] = acceptance
    state["evidence"] = evidence
    state["manual_required"] = manual_required
    _save_state(state_path, state)
    print("G0_GATE=INCOMPLETE")
    print("G0_TAG=NOT_CREATED")
    print(f"MANUAL_REQUIRED={manual_required or 'RESUME_REQUIRED'}")
    print(f"EVIDENCE_DIRECTORY={evidence_root}")
    return 10

class _Tee:
    def __init__(self, *streams):
        self.streams = streams
    def write(self, value):
        for stream in self.streams:
            stream.write(value)
            stream.flush()
        return len(value)
    def flush(self):
        for stream in self.streams:
            stream.flush()
    def isatty(self):
        return any(getattr(stream, "isatty", lambda: False)() for stream in self.streams)

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OncoPrecision G0 autonomous sealing")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--timeout-seconds", type=int, default=1800)
    args = parser.parse_args(argv)
    log_root = state_root() / "logs"
    log_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = log_root / f"g0-{stamp}-{uuid.uuid4().hex[:8]}.log"
    with log_path.open("a", encoding="utf-8", buffering=1) as log:
        out = _Tee(sys.stdout, log)
        err = _Tee(sys.stderr, log)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            print(f"LOG_FILE={log_path}")
            return run(args.repo_root, max(60, args.timeout_seconds))

if __name__ == "__main__":
    raise SystemExit(main())
