from __future__ import annotations

import importlib.metadata as metadata
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

TARGET_COLAB_RUNTIME = "2026.10"
REQUIRED_PACKAGES = (
    "numpy", "scipy", "scikit-image", "matplotlib", "pandas", "Pillow", "gradio"
)
OPTIONAL_PACKAGES = ("pydicom", "pylibjpeg", "pylibjpeg-libjpeg", "pylibjpeg-openjpeg")


def package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _version_tuple(value: str) -> tuple[int, ...]:
    parts: list[int] = []
    for token in value.split("."):
        digits = "".join(ch for ch in token if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def _starlette_compatible(version: str | None) -> bool:
    if not version:
        return False
    v = _version_tuple(version)
    return v >= (1, 3, 1) and v < (2, 0)


def _gradio_compatible(version: str | None) -> bool:
    if not version:
        return False
    v = _version_tuple(version)
    return v >= (6, 31, 0) and v < (7, 0)


def _memory_gb() -> float | None:
    try:
        if Path("/proc/meminfo").exists():
            line = next(x for x in Path("/proc/meminfo").read_text().splitlines() if x.startswith("MemTotal:"))
            kb = int(line.split()[1])
            return round(kb / 1024**2, 2)
    except Exception:
        pass
    return None


def _disk_free_gb(path: str = "/content") -> float | None:
    try:
        return round(shutil.disk_usage(path).free / 1024**3, 2)
    except Exception:
        return None


def pip_check() -> dict[str, Any]:
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "check"],
            capture_output=True, text=True, timeout=60, check=False,
        )
        output = (result.stdout + "\n" + result.stderr).strip()
        return {
            "returncode": int(result.returncode),
            "ok": result.returncode == 0,
            "output": output[:12000],
        }
    except Exception as exc:
        return {"returncode": None, "ok": False, "output": f"pip check no pudo ejecutarse: {type(exc).__name__}: {exc}"}


def inspect_environment() -> dict[str, Any]:
    versions = {name: package_version(name) for name in REQUIRED_PACKAGES + OPTIONAL_PACKAGES + ("starlette",)}
    missing_required = [name for name in REQUIRED_PACKAGES if versions.get(name) is None]
    starlette_ok = _starlette_compatible(versions.get("starlette"))
    gradio_ok = _gradio_compatible(versions.get("gradio"))
    checks = {
        "required_packages_present": not missing_required,
        "starlette_compatible_with_colab_stack": starlette_ok,
        "gradio_compatible_with_controlled_app": gradio_ok,
        "python_supported": (3, 10) <= sys.version_info[:2] < (3, 14),
    }
    blockers = []
    if missing_required:
        blockers.append("Faltan paquetes base preinstalados: " + ", ".join(missing_required))
    if not starlette_ok:
        blockers.append(
            f"Starlette {versions.get('starlette')} es incompatible. Se requiere >=1.3.1 y <2. "
            "No intentes repararlo con pip: restablece el runtime de Colab."
        )
    if not gradio_ok:
        blockers.append(
            f"Gradio {versions.get('gradio')} no coincide con el perfil controlado (>=6.31,<7). "
            "No instales ni actualices Gradio en el entorno global. Restablece el runtime."
        )
    if not checks["python_supported"]:
        blockers.append(f"Python {platform.python_version()} fuera del rango validado (3.10–3.13).")

    profile = {
        "application": "OncoPrecision_BCQE",
        "version": "0.3.0-colab-controlled-alpha",
        "target_colab_runtime": TARGET_COLAB_RUNTIME,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "is_colab": bool(os.environ.get("COLAB_RELEASE_TAG") or Path("/content").exists()),
        "package_versions": versions,
        "checks": checks,
        "blockers": blockers,
        "memory_total_gb": _memory_gb(),
        "disk_free_gb_content": _disk_free_gb("/content"),
    }
    return profile


def write_environment_report(path: str | Path, profile: dict[str, Any] | None = None) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(profile or inspect_environment(), indent=2, ensure_ascii=False), encoding="utf-8")
    return out


def dependency_simulation() -> dict[str, Any]:
    """Reproduce the observed Starlette conflict and compare it with Colab's 2026.10 baseline."""
    bad_starlette = "0.52.1"
    good_starlette = "1.10.0"
    scenarios = {
        "observed_conflict_after_gradio_6_5_1_install": {
            "gradio": "6.5.1",
            "starlette": bad_starlette,
            "google_adk_requirement": ">=1.3.1,<2",
            "python_fasthtml_requirement": ">=1.0.1",
            "google_adk_satisfied": _starlette_compatible(bad_starlette),
            "python_fasthtml_satisfied": _version_tuple(bad_starlette) >= (1, 0, 1),
            "expected_result": "FAIL",
        },
        "colab_2026_10_controlled_baseline": {
            "gradio": "6.31.0",
            "starlette": good_starlette,
            "google_adk_requirement": ">=1.3.1,<2",
            "python_fasthtml_requirement": ">=1.0.1",
            "google_adk_satisfied": _starlette_compatible(good_starlette),
            "python_fasthtml_satisfied": _version_tuple(good_starlette) >= (1, 0, 1),
            "expected_result": "PASS",
        },
    }
    for row in scenarios.values():
        row["actual_result"] = "PASS" if row["google_adk_satisfied"] and row["python_fasthtml_satisfied"] else "FAIL"
        row["simulation_matches_expectation"] = row["actual_result"] == row["expected_result"]
    return {
        "simulation": "BCQE_STARLETTE_DEPENDENCY_CONFLICT",
        "scenarios": scenarios,
        "all_simulations_match": all(x["simulation_matches_expectation"] for x in scenarios.values()),
        "policy": "Do not run pip install/upgrade for Gradio, Starlette, FastAPI, NumPy, SciPy or scikit-image in Colab global runtime.",
    }
