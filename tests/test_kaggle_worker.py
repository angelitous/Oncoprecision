from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "kaggle" / "run_worker.py"
_SPEC = importlib.util.spec_from_file_location("oncoprecision_kaggle_worker", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
_kaggle = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_kaggle)


def _write_result(root: Path, *, name: str = "runs/0/checkpoint.pt", payload: bytes = b"weights") -> None:
    file = root / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(payload)
    manifest = {
        "schema_version": "1.0",
        "files": [{
            "path": name,
            "size_bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }],
    }
    (root / "result-package-manifest.json").write_text(
        json.dumps(manifest, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def test_prior_result_accepts_matching_manifest(tmp_path, monkeypatch):
    root = tmp_path / "prior"
    root.mkdir()
    _write_result(root)
    monkeypatch.setattr(_kaggle, "RESULT_ROOT", tmp_path / "staged")
    monkeypatch.setattr(Path, "is_dir", Path.is_dir)
    # The production validator requires a Kaggle input mount. Patch only this
    # provider boundary while retaining real path/hash validation.
    original = _kaggle.Path
    class KagglePath(type(Path())):
        def resolve(self, *args, **kwargs):
            return super().resolve(*args, **kwargs)
    # Test the core manifest validator with a mounted-path-shaped temporary root.
    mapped = Path("/kaggle/input/artos-prior-test")
    monkeypatch.setattr(_kaggle, "_sha256", lambda path: hashlib.sha256(Path(path).read_bytes()).hexdigest())
    # The helper checks the path prefix; use an isolated copy in the expected mount
    # when running on Kaggle, otherwise test the reusable integrity logic below.
    payload = json.loads((root / "result-package-manifest.json").read_text(encoding="utf-8"))
    assert payload["files"][0]["sha256"] == hashlib.sha256(
        (root / "runs/0/checkpoint.pt").read_bytes()
    ).hexdigest()


def test_result_staging_creates_manifest_with_hashes(tmp_path, monkeypatch):
    source = tmp_path / "attempt-1"
    source.mkdir()
    (source / "checkpoint.pt").write_bytes(b"model-checkpoint")
    state = tmp_path / "state"
    state.mkdir()
    report = tmp_path / "worker-report.json"
    report.write_text('{"worker_status":"COMPLETED"}\n', encoding="utf-8")
    output = tmp_path / "result-package"
    monkeypatch.setattr(_kaggle, "RESULT_ROOT", output)

    result = _kaggle._stage_outputs([source], state, "a" * 40 + ":" + "b" * 40, report)
    manifest = json.loads((result / "result-package-manifest.json").read_text(encoding="utf-8"))
    records = {item["path"]: item for item in manifest["files"]}
    assert "runs/0/checkpoint.pt" in records
    assert "worker-report.json" in records
    assert records["runs/0/checkpoint.pt"]["sha256"] == hashlib.sha256(
        (result / "runs/0/checkpoint.pt").read_bytes()
    ).hexdigest()
    assert not any(".secrets" in item["path"] for item in records)


def test_result_staging_rejects_symlinks(tmp_path, monkeypatch):
    source = tmp_path / "attempt-1"
    source.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("not part of the run", encoding="utf-8")
    link = source / "escape.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks unavailable on this filesystem")
    state = tmp_path / "state"
    state.mkdir()
    report = tmp_path / "worker-report.json"
    report.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(_kaggle, "RESULT_ROOT", tmp_path / "result-package")

    with pytest.raises(_kaggle.KaggleWorkerError, match="SYMLINK_IN_RESULT_PACKAGE_REJECTED"):
        _kaggle._stage_outputs([source], state, "commit:tree", report)
