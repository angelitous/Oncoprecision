from __future__ import annotations

import ast
import base64
import hashlib
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "close_g0.py"
SPEC = importlib.util.spec_from_file_location("oncoprecision_close_g0", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class G0SealingTests(unittest.TestCase):
    def _fixture(self, temp: Path, member_name: str = "package/module.py"):
        embedded_payload = b"# quarantined only; this must never be imported\nraise RuntimeError('must not execute')\n"
        embedded_b64 = base64.b64encode(embedded_payload).decode("ascii")

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(member_name, b"# legacy test payload\n")
        zip_payload = buffer.getvalue()
        zip_b64 = base64.b64encode(zip_payload).decode("ascii")

        source_text = (
            "!pip install this-is-a-notebook-magic\n"
            "EMBEDDED_FILES = {\n"
            f"    'module.py': {embedded_b64!r},\n"
            "}\n"
            f"PACKAGE_ZIP_B64 = {zip_b64!r}\n"
        )
        source_path = temp / "oncoprecision_arp_aime_colab_v0_2.py"
        source_path.write_text(source_text, encoding="utf-8")
        member_payload = b"# legacy test payload\n"
        manifest = {
            "root_source": {
                "path": source_path.name,
                "size_bytes": source_path.stat().st_size,
                "sha256": hashlib.sha256(source_path.read_bytes()).hexdigest(),
            },
            "decoded_embedded_python": [{
                "path": "module.py",
                "size_bytes": len(embedded_payload),
                "sha256": hashlib.sha256(embedded_payload).hexdigest(),
            }],
            "embedded_zip_archives": [{
                "line_in_notebook": 5,
                "size_bytes": len(zip_payload),
                "sha256": hashlib.sha256(zip_payload).hexdigest(),
                "members": [{
                    "path": member_name,
                    "size_bytes": len(member_payload),
                    "sha256": hashlib.sha256(member_payload).hexdigest(),
                }],
            }],
        }
        manifest_path = temp / "embedded_artifacts_manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        return source_path, manifest_path, embedded_payload, zip_payload

    def test_static_seal_extracts_and_verifies_without_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, manifest, python_payload, zip_payload = self._fixture(root)
            quarantine = root / "quarantine"
            with self.assertRaises(SyntaxError):
                ast.parse(source.read_text(encoding="utf-8"))
            result = MODULE.seal_assets(source, manifest, quarantine, repository_root=root / "repo")

            self.assertEqual(result["status"], "STATIC_EXTRACTION_PASS")
            self.assertEqual(result["embedded_python_count"], 1)
            self.assertEqual(result["zip_inclusion_count"], 1)
            self.assertEqual(result["unique_zip_count"], 1)
            self.assertEqual(
                (quarantine / "embedded_python" / "module.py").read_bytes(),
                python_payload,
            )
            self.assertEqual(
                (quarantine / "archives" / f"{MODULE.sha256_bytes(zip_payload)}.zip").read_bytes(),
                zip_payload,
            )
            self.assertTrue((quarantine / "zip_members" / MODULE.sha256_bytes(zip_payload) / "package" / "module.py").is_file())
            self.assertFalse((root / "EXECUTED").exists())
            self.assertFalse(result["legacy_code_executed"])
            self.assertFalse(result["network_accessed"])

    def test_static_seal_is_idempotent_and_preserves_first_manifest_timestamp(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, manifest, _, _ = self._fixture(root)
            quarantine = root / "quarantine"

            first = MODULE.seal_assets(source, manifest, quarantine, repository_root=root / "repo")
            manifest_path = quarantine / "g0_quarantine_manifest.json"
            first_bytes = manifest_path.read_bytes()

            second = MODULE.seal_assets(source, manifest, quarantine, repository_root=root / "repo")

            self.assertEqual(first["status"], "STATIC_EXTRACTION_PASS")
            self.assertEqual(second["status"], "STATIC_EXTRACTION_PASS")
            self.assertEqual(second["created_utc"], first["created_utc"])
            self.assertEqual(manifest_path.read_bytes(), first_bytes)

    def test_conflicting_existing_quarantine_manifest_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, manifest, _, _ = self._fixture(root)
            quarantine = root / "quarantine"
            MODULE.seal_assets(source, manifest, quarantine, repository_root=root / "repo")

            manifest_path = quarantine / "g0_quarantine_manifest.json"
            original = json.loads(manifest_path.read_text(encoding="utf-8"))
            modified = dict(original)
            modified["source_sha256"] = "f" * 64
            manifest_path.write_text(json.dumps(modified), encoding="utf-8")
            conflicting_bytes = manifest_path.read_bytes()

            with self.assertRaises(MODULE.SealError):
                MODULE.seal_assets(source, manifest, quarantine, repository_root=root / "repo")

            self.assertEqual(manifest_path.read_bytes(), conflicting_bytes)

    def test_git_blob_source_ignores_windows_worktree_line_endings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = root / "repo"
            repository.mkdir()
            subprocess.run(["git", "-C", str(repository), "init"], check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(repository), "checkout", "-b", "sprint/S0"],
                check=True, capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(repository), "config", "user.email", "g0-test@example.invalid"],
                check=True, capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(repository), "config", "user.name", "G0 Test"],
                check=True, capture_output=True,
            )

            relative = "oncoprecision_arp_aime_colab_v0_2.py"
            source = repository / relative
            canonical = b"first line\nsecond line\n"
            source.write_bytes(canonical)
            subprocess.run(
                ["git", "-C", str(repository), "add", relative],
                check=True, capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(repository), "commit", "-m", "seal test source"],
                check=True, capture_output=True,
            )

            # Simulate a Windows checkout that changed LF to CRLF.
            source.write_bytes(canonical.replace(b"\n", b"\r\n"))
            observed = MODULE.read_git_blob_from_head(repository, relative)

            self.assertEqual(observed, canonical)
            self.assertNotEqual(observed, source.read_bytes())

    def test_python_syntax_check_never_executes_and_rejects_invalid_source(self):
        with self.assertRaises(MODULE.SealError):
            MODULE.validate_python_syntax("invalid.py", b"def broken(:\n    pass\n")

        marker = Path(tempfile.gettempdir()) / "oncoprecision_g0_must_not_execute"
        marker.unlink(missing_ok=True)
        payload = (
            "from pathlib import Path\n"
            f"Path({str(marker)!r}).write_text('executed')\n"
        ).encode("utf-8")
        result = MODULE.validate_python_syntax("quarantined.py", payload)
        self.assertEqual(result["status"], "SYNTAX_PASS")
        self.assertFalse(marker.exists())

    def test_zip_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, manifest, _, _ = self._fixture(root, "../escape.py")
            with self.assertRaises(MODULE.SealError):
                MODULE.seal_assets(source, manifest, root / "quarantine", repository_root=root / "repo")
            self.assertFalse((root / "escape.py").exists())

    def test_source_hash_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, manifest, _, _ = self._fixture(root)
            source.write_text(source.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")
            with self.assertRaises(MODULE.SealError):
                MODULE.seal_assets(source, manifest, root / "quarantine", repository_root=root / "repo")

    def test_quarantine_inside_repository_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, manifest, _, _ = self._fixture(root)
            repository = root / "repository"
            repository.mkdir()
            with self.assertRaises(MODULE.SealError):
                MODULE.seal_assets(source, manifest, repository / "quarantine", repository_root=repository)

    def test_existing_conflicting_output_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, manifest, python_payload, _ = self._fixture(root)
            quarantine = root / "quarantine"
            target = quarantine / "embedded_python" / "module.py"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"different content")
            with self.assertRaises(MODULE.SealError):
                MODULE.seal_assets(source, manifest, quarantine, repository_root=root / "repo")
            self.assertEqual(target.read_bytes(), b"different content")


if __name__ == "__main__":
    unittest.main(verbosity=2)
