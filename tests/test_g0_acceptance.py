from __future__ import annotations
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import g0_acceptance

class AcceptanceTests(unittest.TestCase):
    def _controls(self):
        return {key: True for key in g0_acceptance.REQUIRED_CONTROLS}

    def test_all_controls_are_required(self):
        result = g0_acceptance.evaluate(self._controls())
        self.assertEqual(result["gate"], "PASS")
        self.assertTrue(result["tag_creation_allowed"])

    def test_missing_controls_are_incomplete(self):
        controls = self._controls()
        del controls["backup_ejected"]
        result = g0_acceptance.evaluate(controls)
        self.assertEqual(result["gate"], "INCOMPLETE")
        self.assertFalse(result["tag_creation_allowed"])

    def test_false_control_is_incomplete(self):
        controls = self._controls()
        controls["sandbox_network_isolation"] = False
        result = g0_acceptance.evaluate(controls)
        self.assertEqual(result["gate"], "INCOMPLETE")

    def test_critical_failure_is_fail(self):
        result = g0_acceptance.evaluate(self._controls(), ["HASH_MISMATCH"])
        self.assertEqual(result["gate"], "FAIL")
        self.assertFalse(result["tag_creation_allowed"])

    def test_tag_is_never_created_for_incomplete_gate(self):
        with tempfile.TemporaryDirectory() as temp:
            result = g0_acceptance.create_g0_tag(Path(temp), "f" * 40, {"gate":"INCOMPLETE"})
            self.assertEqual(result["status"], "BLOCKED")
            self.assertEqual(result["reason"], "G0_GATE_NOT_PASS")

if __name__ == "__main__":
    unittest.main(verbosity=2)
