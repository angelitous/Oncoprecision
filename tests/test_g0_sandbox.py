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


    def test_guest_route_pattern_detects_default_ipv4_route(self):
        connected = "IPv4 Route Table\\n0.0.0.0    0.0.0.0    192.168.1.1    192.168.1.20"
        isolated = "IPv4 Route Table\\n192.168.1.0    255.255.255.0    On-link"
        self.assertIsNotNone(g0_sandbox.re.search(g0_sandbox.DEFAULT_ROUTE_PATTERN, connected))
        self.assertIsNone(g0_sandbox.re.search(g0_sandbox.DEFAULT_ROUTE_PATTERN, isolated))

    def test_wsb_config_validation_rejects_network_and_extra_mounts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            input_root, runtime_root, output_root = root / "input", root / "runtime", root / "output"
            config = g0_sandbox.build_wsb_config(input_root, runtime_root, output_root)
            self.assertTrue(g0_sandbox.validate_wsb_config(config, input_root, runtime_root, output_root))
            enabled_network = config.replace("<Networking>Disable</Networking>", "<Networking>Enable</Networking>")
            self.assertFalse(g0_sandbox.validate_wsb_config(enabled_network, input_root, runtime_root, output_root))
            extra_mount = config.replace("</MappedFolders>", "<MappedFolder><HostFolder>C:\\\\</HostFolder><ReadOnly>false</ReadOnly><SandboxFolder>C:\\Extra</SandboxFolder></MappedFolder></MappedFolders>")
            self.assertFalse(g0_sandbox.validate_wsb_config(extra_mount, input_root, runtime_root, output_root))

    def test_guest_report_must_match_exact_modules_and_counts(self):
        allowed = [{"guest_relative": "embedded_python/tests/test_one.py"}]
        guest = {
            "test_modules": [{
                "path": "embedded_python/tests/test_one.py", "status": "PASS",
                "tests_run": 3, "failures": 0, "errors": 0, "skipped": 0,
            }],
            "tests_total": 3, "tests_passed": 3, "tests_failed": 0, "tests_skipped": 0,
        }
        self.assertTrue(g0_sandbox.validate_guest_test_report(guest, allowed)[0])
        tampered = dict(guest)
        tampered["tests_passed"] = 99
        self.assertFalse(g0_sandbox.validate_guest_test_report(tampered, allowed)[0])
        extra_module = dict(guest)
        extra_module["test_modules"] = guest["test_modules"] + [{"path": "forged.py", "status": "PASS"}]
        self.assertFalse(g0_sandbox.validate_guest_test_report(extra_module, allowed)[0])

    def test_guest_skipped_tests_are_not_counted_as_passed(self):
        allowed = [{"guest_relative": "test_one.py"}]
        guest = {
            "test_modules": [{
                "path": "test_one.py", "status": "PASS",
                "tests_run": 3, "failures": 0, "errors": 0, "skipped": 1,
            }],
            "tests_total": 3, "tests_passed": 2, "tests_failed": 0, "tests_skipped": 1,
        }
        self.assertFalse(g0_sandbox.validate_guest_test_report(guest, allowed)[0])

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
