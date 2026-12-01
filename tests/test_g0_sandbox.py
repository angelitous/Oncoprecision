from __future__ import annotations
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import g0_sandbox

class SandboxTests(unittest.TestCase):
    def test_wsb_disables_network_and_redirections(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = g0_sandbox.build_wsb_config(root / "input", root / "runtime", root / "output")
            for item in (
                "<Networking>Disable</Networking>", "<VGpu>Disable</VGpu>",
                "<ClipboardRedirection>Disable</ClipboardRedirection>",
                "<AudioInput>Disable</AudioInput>", "<VideoInput>Disable</VideoInput>",
                "<PrinterRedirection>Disable</PrinterRedirection>",
            ):
                self.assertIn(item, config)
            self.assertEqual(config.count("<ReadOnly>true</ReadOnly>"), 2)
            self.assertEqual(config.count("<ReadOnly>false</ReadOnly>"), 1)

    def test_static_preflight_rejects_network_import(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            test = root / "test_network.py"
            test.write_text("import requests\n\ndef test_x():\n    pass\n", encoding="utf-8")
            result = g0_sandbox.scan_test_file(test, root)
            self.assertFalse(result["allowed"])
            self.assertIn("requests", result["forbidden"][0])

    def test_static_preflight_rejects_dynamic_execution(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            test = root / "test_exec.py"
            test.write_text("def test_x():\n    exec('pass')\n", encoding="utf-8")
            result = g0_sandbox.scan_test_file(test, root)
            self.assertFalse(result["allowed"])

    def test_missing_dependency_is_not_treated_as_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            test = root / "test_dependency.py"
            test.write_text("import package_that_does_not_exist_g0\n", encoding="utf-8")
            result = g0_sandbox.scan_test_file(test, root)
            self.assertFalse(result["allowed"])
            self.assertIn("package_that_does_not_exist_g0", result["missing_dependencies"])

    def test_ci_host_does_not_claim_real_sandbox(self):
        if sys.platform != "win32":
            with tempfile.TemporaryDirectory() as temp:
                result = g0_sandbox.run_sandbox(Path(temp), Path(temp) / "reports")
                self.assertEqual(result["legacy_sandbox"], "NOT_AVAILABLE")
                self.assertEqual(result["status"], "INCOMPLETE")

if __name__ == "__main__":
    unittest.main(verbosity=2)
