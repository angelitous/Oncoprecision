from __future__ import annotations
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import g0_evidence

class EvidenceTests(unittest.TestCase):
    def _reports(self):
        return {
            "environment_report": {"status": "PASS"},
            "extraction_report": {"status": "PASS"},
            "source_integrity": {"status": "PASS"},
            "backup_report": {"status": "PASS"},
            "sandbox_report": {"status": "PASS"},
            "test_report": {"status": "PASS"},
            "git_integrity": {"status": "PASS"},
            "acceptance_report": {"gate": "INCOMPLETE"},
        }

    def test_all_reports_are_written_and_verified(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            result = g0_evidence.write_evidence(root, self._reports())
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(g0_evidence.verify_evidence(root)["status"], "PASS")

    def test_tampered_report_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evidence"
            g0_evidence.write_evidence(root, self._reports())
            (root / "source_integrity.json").write_text('{"status":"fake"}', encoding="utf-8")
            with self.assertRaises(g0_evidence.EvidenceError):
                g0_evidence.verify_evidence(root)

    def test_missing_report_is_marked_incomplete(self):
        with tempfile.TemporaryDirectory() as temp:
            reports = self._reports()
            del reports["sandbox_report"]
            result = g0_evidence.write_evidence(Path(temp), reports)
            self.assertEqual(result["status"], "INCOMPLETE")
            self.assertIn("sandbox_report.json", result["missing_reports"])

if __name__ == "__main__":
    unittest.main(verbosity=2)
