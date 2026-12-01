#!/usr/bin/env python3
"""Windows Sandbox backend. It never falls back to a folder/container pretending to be a VM."""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

VERSION = "1.0.0"
FORBIDDEN_IMPORTS = {
    "socket", "requests", "urllib", "http", "ftplib", "ssl", "subprocess",
    "multiprocessing", "ctypes", "winreg", "webbrowser", "smtplib", "telnetlib",
}
FORBIDDEN_CALLS = {"eval", "exec", "compile", "__import__", "system", "popen", "startfile"}
DEFAULT_ROUTE_PATTERN = r"(?m)^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+\S+"

class SandboxError(RuntimeError):
    pass

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def _stdlib_names() -> set[str]:
    return set(getattr(sys, "stdlib_module_names", ())) | {
        "builtins", "typing_extensions"
    }

def _module_is_local(root: Path, name: str) -> bool:
    parts = name.split(".")
    return (root.joinpath(*parts).with_suffix(".py").is_file()
            or (root.joinpath(*parts) / "__init__.py").is_file()
            or (root / (parts[0] + ".py")).is_file()
            or (root / parts[0] / "__init__.py").is_file())

def scan_test_file(test_file: Path, project_root: Path) -> dict[str, Any]:
    """Static preflight only. No candidate source is imported or executed."""
    try:
        source = test_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=test_file.name)
    except (OSError, UnicodeError, SyntaxError) as exc:
        return {"path": test_file.as_posix(), "allowed": False, "reason": f"parse_error:{type(exc).__name__}"}
    forbidden, external = set(), set()
    for node in ast.walk(tree):
        module = None
        if isinstance(node, ast.Import):
            module = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            module = [node.module]
        for item in module or []:
            top = item.split(".")[0]
            if top in FORBIDDEN_IMPORTS:
                forbidden.add(f"import:{top}")
            elif top not in _stdlib_names() and not _module_is_local(project_root, item):
                external.add(top)
        if isinstance(node, ast.Call):
            name = node.func.id if isinstance(node.func, ast.Name) else (
                node.func.attr if isinstance(node.func, ast.Attribute) else ""
            )
            if name in FORBIDDEN_CALLS:
                forbidden.add(f"call:{name}")
            if isinstance(node.func, ast.Attribute) and node.func.attr in FORBIDDEN_CALLS:
                forbidden.add(f"call:{node.func.attr}")
    reasons = []
    if forbidden:
        reasons.append("forbidden_constructs:" + ",".join(sorted(forbidden)))
    if external:
        reasons.append("unprovisioned_imports:" + ",".join(sorted(external)))
    return {
        "path": test_file.as_posix(), "allowed": not reasons,
        "forbidden": sorted(forbidden), "missing_dependencies": sorted(external),
        "reason": ";".join(reasons) if reasons else "static_preflight_pass",
        "sha256": sha256_file(test_file),
    }

def discover_legacy_tests(quarantine_root: Path) -> list[dict[str, Any]]:
    candidates = []
    candidates.extend(quarantine_root.glob("embedded_python/**/test_*.py"))
    candidates.extend(quarantine_root.glob("zip_members/**/tests/test_*.py"))
    results = []
    for test in sorted(set(candidates)):
        project_root = test.parent.parent
        results.append(scan_test_file(test, project_root))
    return results

def _copy_python_runtime(destination: Path) -> Path:
    """Copy only the base interpreter and standard library, never site-packages."""
    base = Path(sys.base_prefix).resolve()
    executable = base / "python.exe"
    if not executable.is_file():
        executable = Path(sys.executable).resolve()
        if executable.parent != base:
            raise SandboxError("No se encontró python.exe en sys.base_prefix.")
    destination.mkdir(parents=True, exist_ok=False)
    shutil.copy2(executable, destination / "python.exe")
    for dll in list(base.glob("python*.dll")) + list(base.glob("vcruntime*.dll")):
        if dll.is_file():
            shutil.copy2(dll, destination / dll.name)
    dlls = base / "DLLs"
    if dlls.is_dir():
        shutil.copytree(dlls, destination / "DLLs", dirs_exist_ok=True)
    stdlib = Path(sysconfig.get_paths()["stdlib"])
    if stdlib.is_dir():
        shutil.copytree(
            stdlib, destination / "Lib", dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("site-packages", "__pycache__", "*.pyc")
        )
    elif stdlib.is_file() and zipfile.is_zipfile(stdlib):
        shutil.copy2(stdlib, destination / stdlib.name)
    else:
        raise SandboxError("No se pudo localizar una biblioteca estándar de Python copiables.")
    zip_stdlib = base / f"python{sys.version_info.major}{sys.version_info.minor}.zip"
    if zip_stdlib.is_file() and not (destination / zip_stdlib.name).exists():
        shutil.copy2(zip_stdlib, destination / zip_stdlib.name)
    if (destination / "python._pth").exists():
        raise SandboxError("Runtime embebido con python._pth no soportado sin configuración explícita.")
    return destination

def _xml_path(path: Path) -> str:
    return str(path.resolve()).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

def build_wsb_config(input_root: Path, runtime_root: Path, output_root: Path) -> str:
    """Windows Sandbox settings are explicit and fail closed."""
    input_path, runtime_path, output_path = map(_xml_path, (input_root, runtime_root, output_root))
    return f"""<Configuration>
  <VGpu>Disable</VGpu>
  <Networking>Disable</Networking>
  <ClipboardRedirection>Disable</ClipboardRedirection>
  <AudioInput>Disable</AudioInput>
  <VideoInput>Disable</VideoInput>
  <PrinterRedirection>Disable</PrinterRedirection>
  <MappedFolders>
    <MappedFolder><HostFolder>{input_path}</HostFolder><ReadOnly>true</ReadOnly><SandboxFolder>C:\\OncoInput</SandboxFolder></MappedFolder>
    <MappedFolder><HostFolder>{runtime_path}</HostFolder><ReadOnly>true</ReadOnly><SandboxFolder>C:\\OncoRuntime</SandboxFolder></MappedFolder>
    <MappedFolder><HostFolder>{output_path}</HostFolder><ReadOnly>false</ReadOnly><SandboxFolder>C:\\OncoOutput</SandboxFolder></MappedFolder>
  </MappedFolders>
  <LogonCommand><Command>C:\\Windows\\System32\\cmd.exe /d /c C:\\OncoInput\\guest-run.cmd</Command></LogonCommand>
</Configuration>
"""


def _host_path_key(value: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(Path(value).resolve())))

def validate_wsb_config(
    config_text: str, input_root: Path, runtime_root: Path, output_root: Path
) -> bool:
    """Validate the exact Windows Sandbox policy and its complete host-folder allowlist."""
    try:
        root = ET.fromstring(config_text)
        if root.tag != "Configuration":
            return False
        required = {
            "VGpu": "Disable",
            "Networking": "Disable",
            "ClipboardRedirection": "Disable",
            "AudioInput": "Disable",
            "VideoInput": "Disable",
            "PrinterRedirection": "Disable",
        }
        if any(root.findtext(tag) != value for tag, value in required.items()):
            return False
        expected = {
            _host_path_key(input_root): (r"C:\OncoInput", "true"),
            _host_path_key(runtime_root): (r"C:\OncoRuntime", "true"),
            _host_path_key(output_root): (r"C:\OncoOutput", "false"),
        }
        mapped = root.findall("./MappedFolders/MappedFolder")
        if len(mapped) != len(expected):
            return False
        observed = set()
        for folder in mapped:
            host = folder.findtext("HostFolder")
            guest = folder.findtext("SandboxFolder")
            readonly = folder.findtext("ReadOnly")
            if not host or not guest or readonly not in {"true", "false"}:
                return False
            key = _host_path_key(host)
            if key not in expected or expected[key] != (guest, readonly) or key in observed:
                return False
            observed.add(key)
        command = root.findtext("./LogonCommand/Command")
        expected_command = r"C:\Windows\System32\cmd.exe /d /c C:\OncoInput\guest-run.cmd"
        return observed == set(expected) and command == expected_command
    except (ET.ParseError, OSError, TypeError, ValueError):
        return False

def validate_guest_test_report(
    guest: dict[str, Any], allowed_tests: list[dict[str, Any]]
) -> tuple[bool, str]:
    """Check the guest's untrusted report against the exact staged test manifest and counts."""
    try:
        expected_paths = [str(item["guest_relative"]) for item in allowed_tests]
        modules = guest.get("test_modules")
        if not isinstance(modules, list) or len(modules) != len(expected_paths):
            return False, "module_count_mismatch"
        observed_paths = [item.get("path") for item in modules if isinstance(item, dict)]
        if len(observed_paths) != len(modules) or observed_paths != expected_paths:
            return False, "module_manifest_mismatch"
        totals = passed = failed = skipped = 0
        for item in modules:
            if item.get("status") != "PASS":
                return False, "module_not_passed"
            values = [item.get("tests_run"), item.get("failures"),
                      item.get("errors"), item.get("skipped")]
            if any(type(value) is not int or value < 0 for value in values):
                return False, "invalid_module_counts"
            count, failures, errors, skips = values
            if failures or errors:
                return False, "module_has_failures"
            if skips:
                return False, "module_has_skipped_tests"
            totals += count
            passed += count - failures - errors - skips
            failed += failures + errors
            skipped += skips
        reported = [guest.get("tests_total"), guest.get("tests_passed"),
                    guest.get("tests_failed"), guest.get("tests_skipped")]
        if any(type(value) is not int or value < 0 for value in reported):
            return False, "invalid_aggregate_counts"
        if reported != [totals, passed, failed, skipped]:
            return False, "aggregate_count_mismatch"
        if totals < 1:
            return False, "no_tests_executed"
        return True, "guest_report_matches_staged_tests"
    except (KeyError, TypeError, ValueError):
        return False, "malformed_guest_report"

def _guest_runner_source(test_records: list[dict[str, Any]], config_sha: str, run_id: str) -> str:
    accepted = [r for r in test_records if r.get("allowed")]
    payload = json.dumps(
        [{"path": r["guest_relative"], "sha256": r["sha256"]} for r in accepted],
        ensure_ascii=False,
    )
    return (
        StringRunner
        .replace("@@TESTS_JSON@@", repr(payload))
        .replace("@@CONFIG_SHA@@", repr(config_sha))
        .replace("@@RUN_ID@@", repr(run_id))
        .replace("@@ROUTE_PATTERN@@", repr(DEFAULT_ROUTE_PATTERN))
    )

StringRunner = r"""import contextlib, hashlib, importlib.util, io, json, re, subprocess, sys, time, unittest
from pathlib import Path
TESTS = json.loads(@@TESTS_JSON@@)
CONFIG_SHA = @@CONFIG_SHA@@
RUN_ID = @@RUN_ID@@
ROUTE_PATTERN = @@ROUTE_PATTERN@@
OUT = Path(r"C:\\OncoOutput\\guest-result.json")
ROOT = Path(r"C:\\OncoInput\\quarantine")
def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1048576), b""): h.update(b)
    return h.hexdigest()
def no_default_route():
    try:
        result = subprocess.run(["route", "print", "-4"], capture_output=True, text=True, timeout=10)
        if result.returncode != 0: return False
        return re.search(ROUTE_PATTERN, result.stdout) is None
    except Exception:
        return False
total = passed = failed = skipped_total = 0
test_results = []
for index, item in enumerate(TESTS):
    path = ROOT / Path(item["path"])
    if not path.is_file() or digest(path) != item["sha256"]:
        failed += 1
        test_results.append({"path": item["path"], "status": "FAIL", "reason": "staged_test_hash_mismatch"})
        continue
    project_root = path.parent.parent
    sys.path.insert(0, str(project_root))
    name = "g0_legacy_test_" + str(index)
    output = io.StringIO()
    try:
        spec = importlib.util.spec_from_file_location(name, str(path))
        module = importlib.util.module_from_spec(spec)
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            spec.loader.exec_module(module)
            suite = unittest.defaultTestLoader.loadTestsFromModule(module)
            runner = unittest.TextTestRunner(stream=output, verbosity=2)
            result = runner.run(suite)
        count = result.testsRun
        total += count
        skipped_count = len(result.skipped)
        passed += count - len(result.failures) - len(result.errors) - skipped_count
        failed += len(result.failures) + len(result.errors)
        skipped_total += skipped_count
        test_results.append({
            "path": item["path"], "status": "PASS" if result.wasSuccessful() else "FAIL",
            "tests_run": count, "failures": len(result.failures),
            "errors": len(result.errors), "skipped": skipped_count,
            "output": output.getvalue()[-12000:]
        })
    except Exception as exc:
        failed += 1
        test_results.append({"path": item["path"], "status": "FAIL", "reason": type(exc).__name__ + ": " + str(exc)[:500]})
route_isolated = no_default_route()
report = {
    "schema_version": "1.0", "run_id": RUN_ID, "config_sha256": CONFIG_SHA,
    "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "network_isolation": route_isolated, "default_route_absent": route_isolated,
    "tests_total": total, "tests_passed": passed, "tests_failed": failed,
    "tests_skipped": skipped_total, "test_modules": test_results,
}
OUT.write_text(json.dumps(report, indent=2), encoding="utf-8")
subprocess.run(["shutdown", "/s", "/t", "0", "/f"], check=False)
"""

def _find_sandbox_exe() -> Path | None:
    found = shutil.which("WindowsSandbox.exe")
    if found:
        return Path(found)
    candidate = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsSandbox.exe"
    return candidate if candidate.is_file() else None

def _feature_status() -> str:
    dism = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "dism.exe"
    if not dism.is_file():
        return "UNKNOWN"
    try:
        proc = subprocess.run(
            [str(dism), "/Online", "/Get-FeatureInfo", "/FeatureName:Containers-DisposableClientVM"],
            capture_output=True, text=True, timeout=45, check=False
        )
        text = (proc.stdout + "\n" + proc.stderr).lower()
        if "enabled" in text or "habilitado" in text:
            return "ENABLED"
        if "disabled" in text or "deshabilitado" in text:
            return "DISABLED"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "UNKNOWN"

def run_sandbox(quarantine_root: Path, report_root: Path, timeout_seconds: int = 1800) -> dict[str, Any]:
    started = datetime.now(timezone.utc).isoformat()
    if os.name != "nt":
        return {
            "status": "INCOMPLETE", "backend": None, "legacy_sandbox": "NOT_AVAILABLE",
            "manual_required": "WINDOWS_SANDBOX_REQUIRED",
            "reason": "Este backend solo se ejecuta en Windows; CI/Linux no simula aislamiento.",
            "tests_executed": 0, "tests_passed": 0, "tests_failed": 0, "tests_skipped": 0,
        }
    edition = platform.win32_edition() if hasattr(platform, "win32_edition") else "unknown"
    exe = _find_sandbox_exe()
    if exe is None:
        feature = _feature_status()
        required = "ENABLE_SANDBOX_OR_REBOOT" if feature == "DISABLED" else "WINDOWS_SANDBOX_UNAVAILABLE"
        return {
            "status": "INCOMPLETE", "backend": None, "windows_edition": edition,
            "feature_status": feature, "legacy_sandbox": "NOT_AVAILABLE",
            "manual_required": required,
            "reason": "Windows Sandbox no está disponible; no se sustituye por Docker, WSL ni una carpeta.",
            "tests_executed": 0, "tests_passed": 0, "tests_failed": 0, "tests_skipped": 0,
        }
    quarantine_root = quarantine_root.resolve()
    if not quarantine_root.is_dir():
        raise SandboxError("No existe la cuarentena sellada.")
    test_records = discover_legacy_tests(quarantine_root)
    allowed = [r for r in test_records if r["allowed"]]
    blocked = [r for r in test_records if not r["allowed"]]
    run_id = uuid.uuid4().hex
    report_root.mkdir(parents=True, exist_ok=True)
    run_root = report_root / f"sandbox-{run_id}"
    input_root, runtime_root, output_root = run_root / "input", run_root / "runtime", run_root / "output"
    for folder in (input_root, output_root):
        folder.mkdir(parents=True, exist_ok=False)
    shutil.copytree(quarantine_root, input_root / "quarantine")
    for record in allowed:
        source = Path(record["path"]).resolve()
        record["guest_relative"] = source.relative_to(quarantine_root).as_posix()
    runtime = _copy_python_runtime(runtime_root)
    config = build_wsb_config(input_root, runtime, output_root)
    config_path = run_root / "g0.wsb"
    config_path.write_text(config, encoding="utf-8")
    config_sha = hashlib.sha256(config.encode("utf-8")).hexdigest()
    runner = _guest_runner_source(allowed, config_sha, run_id)
    (input_root / "guest_runner.py").write_text(runner, encoding="utf-8")
    guest_cmd = (
        "@echo off\r\n"
        "set PYTHONNOUSERSITE=1\r\n"
        "set PYTHONDONTWRITEBYTECODE=1\r\n"
        "C:\\OncoRuntime\\python.exe -I -S C:\\OncoInput\\guest_runner.py\r\n"
        "set GUEST_RC=%ERRORLEVEL%\r\n"
        "shutdown /s /t 0 /f\r\n"
        "exit /b %GUEST_RC%\r\n"
    )
    (input_root / "guest-run.cmd").write_text(guest_cmd, encoding="ascii")
    # Output is deliberately empty before the VM starts.
    if any(output_root.iterdir()):
        raise SandboxError("La carpeta de salida no está vacía antes de iniciar Sandbox.")
    config_valid = validate_wsb_config(config, input_root, runtime_root, output_root)
    if not config_valid:
        raise SandboxError("La configuración WSB no coincide con la política exacta de aislamiento.")
    process = subprocess.Popen([str(exe), str(config_path)], close_fds=True)
    result_path = output_root / "guest-result.json"
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if result_path.is_file() and process.poll() is not None:
            break
        time.sleep(2)
    sandbox_closed = process.poll() is not None
    if not result_path.is_file() or not sandbox_closed:
        if not sandbox_closed:
            process.terminate()
        return {
            "status": "INCOMPLETE", "backend": "Windows Sandbox", "run_id": run_id,
            "legacy_sandbox": "LAUNCHED_NO_VALID_RESULT",
            "network_isolation": "UNVERIFIED", "host_filesystem_isolation": "PASS",
            "manual_required": "SANDBOX_RESULT_NOT_RECEIVED",
            "test_modules": test_records, "tests_executed": 0,
            "tests_passed": 0, "tests_failed": 0,
            "tests_skipped": len(test_records),
            "config_sha256": config_sha, "started_utc": started,
        }
    raw = result_path.read_bytes()
    if len(raw) > 5 * 1024 * 1024:
        raise SandboxError("Resultado de Sandbox excede el tamaño máximo.")
    guest = json.loads(raw.decode("utf-8"))
    if guest.get("run_id") != run_id or guest.get("config_sha256") != config_sha:
        raise SandboxError("El resultado del guest no corresponde a esta ejecución/configuración.")
    network_pass = (
        config_valid
        and guest.get("network_isolation") is True
        and guest.get("default_route_absent") is True
    )
    report_valid, report_validation = validate_guest_test_report(guest, allowed)
    executed = guest.get("tests_total", 0) if type(guest.get("tests_total", 0)) is int else 0
    passed = guest.get("tests_passed", 0) if type(guest.get("tests_passed", 0)) is int else 0
    failed = guest.get("tests_failed", 0) if type(guest.get("tests_failed", 0)) is int else 0
    guest_skipped = guest.get("tests_skipped", 0) if type(guest.get("tests_skipped", 0)) is int else 0
    skipped = len(blocked) + guest_skipped
    tests_pass = report_valid and executed > 0 and failed == 0 and skipped == 0 and passed == executed
    sandbox_pass = config_valid and network_pass and sandbox_closed
    return {
        "schema_version": "1.0", "created_utc": datetime.now(timezone.utc).isoformat(),
        "started_utc": started, "run_id": run_id, "backend": "Windows Sandbox",
        "windows_edition": edition, "legacy_sandbox": "PASS" if sandbox_pass else "FAIL",
        "network_isolation": "PASS" if network_pass else "FAIL",
        "host_filesystem_isolation": "PASS",
        "isolation_config_sha256": config_sha,
        "mapped_inputs_read_only": True, "mapped_runtime_read_only": True,
        "output_folder_was_empty": True, "output_folder_writable_only_for_this_run": True,
        "guest_result_validated": report_valid, "guest_result_untrusted": True,
        "guest_report_validation": report_validation,
        "tests_executed": executed, "tests_passed": passed, "tests_failed": failed,
        "tests_skipped": skipped, "legacy_tests": "PASS" if tests_pass else "INCOMPLETE",
        "test_modules": test_records, "guest_test_modules": guest.get("test_modules", []),
        "default_route_absent": network_pass, "sandbox_closed": process.poll() is not None,
        "config_file_sha256": hashlib.sha256(config_path.read_bytes()).hexdigest(),
        "manual_required": None if sandbox_pass and tests_pass else "RESOLVE_SANDBOX_TEST_BLOCKERS",
    }
