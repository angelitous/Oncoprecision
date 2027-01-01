from __future__ import annotations

import base64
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



def test_kaggle_identity_secret_preserves_original_binary_key(monkeypatch):
    from types import SimpleNamespace
    import sys

    expected = bytes(range(32))
    secret_value = "base64:" + base64.b64encode(expected).decode("ascii")
    client = SimpleNamespace(get_secret=lambda name: secret_value)
    monkeypatch.setitem(
        sys.modules,
        "kaggle_secrets",
        SimpleNamespace(UserSecretsClient=lambda: client),
    )
    assert _kaggle._get_identity_secret() == expected


def test_kaggle_identity_secret_rejects_malformed_base64(monkeypatch):
    from types import SimpleNamespace
    import sys

    client = SimpleNamespace(get_secret=lambda name: "base64:not-valid!")
    monkeypatch.setitem(
        sys.modules,
        "kaggle_secrets",
        SimpleNamespace(UserSecretsClient=lambda: client),
    )
    with pytest.raises(_kaggle.KaggleWorkerError, match="KAGGLE_IDENTITY_SECRET_ENCODING_INVALID"):
        _kaggle._get_identity_secret()

def test_prior_result_accepts_matching_manifest(tmp_path):
    root = tmp_path / "prior"
    root.mkdir()
    _write_result(root)
    assert _kaggle._verify_prior_result(
        root, allowed_input_root=tmp_path
    ) == root.resolve()


def test_prior_result_rejects_changed_file_and_unlisted_file(tmp_path):
    root = tmp_path / "prior"
    root.mkdir()
    _write_result(root)
    (root / "runs/0/checkpoint.pt").write_bytes(b"tampered")
    with pytest.raises(_kaggle.KaggleWorkerError, match="PRIOR_RESULT_FILE_HASH_MISMATCH"):
        _kaggle._verify_prior_result(root, allowed_input_root=tmp_path)

    (root / "runs/0/checkpoint.pt").write_bytes(b"weights")
    (root / "unexpected.txt").write_text("unlisted", encoding="utf-8")
    with pytest.raises(_kaggle.KaggleWorkerError, match="PRIOR_RESULT_MANIFEST_FILE_SET_MISMATCH"):
        _kaggle._verify_prior_result(root, allowed_input_root=tmp_path)



def test_prior_result_zip_extracts_verified_package_and_rejects_path_traversal(tmp_path):
    import zipfile

    package_root = tmp_path / "package"
    package_root.mkdir()
    _write_result(package_root)
    archive = tmp_path / "artos-prior-result.zip"
    with zipfile.ZipFile(archive, "w") as output:
        for file in package_root.rglob("*"):
            if file.is_file():
                output.write(file, file.relative_to(package_root).as_posix())

    extracted = _kaggle._extract_prior_result_archive(
        archive, tmp_path / "restored"
    )
    assert (extracted / "runs/0/checkpoint.pt").read_bytes() == b"weights"

    traversal = tmp_path / "bad.zip"
    with zipfile.ZipFile(traversal, "w") as output:
        output.writestr("../outside.txt", b"escape")
    with pytest.raises(_kaggle.KaggleWorkerError, match="PRIOR_RESULT_ARCHIVE_PATH_REJECTED"):
        _kaggle._extract_prior_result_archive(traversal, tmp_path / "bad-restored")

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
    assert not any(".secrets" in path for path in records)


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
