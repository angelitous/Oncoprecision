from __future__ import annotations
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import close_g0
import g0_orchestrator

class OrchestratorTests(unittest.TestCase):
    def test_atomic_state_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "state.json"
            value = {"commit":"abc", "stage":"STATIC_EXTRACTION_PASS"}
            g0_orchestrator.atomic_json(path, value)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), value)

    def test_quarantine_manifest_hashes_are_rechecked(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            payload = b"sealed"
            (root / "embedded_python").mkdir()
            (root / "embedded_python" / "module.py").write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()
            item = {"path":"module.py","size_bytes":len(payload),"sha256":digest}
            report = {
                "status":"STATIC_EXTRACTION_PASS", "source_sha256":"source",
                "embedded_python":[item], "archives":[],
            }
            forensic = {
                "decoded_embedded_python":[item],
                "embedded_zip_archives":[],
            }
            (root / "g0_quarantine_manifest.json").write_text(json.dumps(report), encoding="utf-8")
            self.assertTrue(g0_orchestrator._verify_quarantine(root, "source", forensic))
            (root / "embedded_python" / "module.py").write_bytes(b"modified")
            self.assertFalse(g0_orchestrator._verify_quarantine(root, "source", forensic))

    def test_repository_rejects_wrong_branch_without_switching(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            import subprocess
            def git(*args):
                subprocess.run(["git","-C",str(root),*args],check=True,capture_output=True)
            git("init","-b","main")
            git("config","user.email","g0-test@example.invalid")
            git("config","user.name","G0 Test")
            (root / "README.md").write_text("test")
            git("add","README.md")
            git("commit","-m","test")
            git("remote","add","origin","https://github.com/angelitous/Oncoprecision.git")
            with self.assertRaises(g0_orchestrator.OrchestratorError):
                g0_orchestrator.validate_repository(root)
            self.assertEqual(git_output(root, "branch", "--show-current"), "main")

def git_output(root, *args):
    import subprocess
    return subprocess.run(["git","-C",str(root),*args],check=True,capture_output=True,text=True).stdout.strip()

if __name__ == "__main__":
    unittest.main(verbosity=2)
