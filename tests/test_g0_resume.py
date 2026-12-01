from __future__ import annotations
import json
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import g0_orchestrator

class ResumeTests(unittest.TestCase):
    def test_same_commit_reuses_completed_state(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "state.json"
            path.write_text(json.dumps({
                "commit":"a"*40, "orchestrator_version":g0_orchestrator.VERSION,
                "run_id":"run-1", "stages":{"source":{"status":"PASS"}},
                "controls":{"source_integrity":True}, "backup":None, "sandbox":None
            }), encoding="utf-8")
            state = g0_orchestrator._load_state(path, "a"*40)
            self.assertEqual(state["run_id"], "run-1")
            self.assertEqual(state["stages"]["source"]["status"], "PASS")

    def test_new_commit_archives_previous_state_and_starts_clean(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "state.json"
            old = {"commit":"a"*40, "orchestrator_version":g0_orchestrator.VERSION,
                   "run_id":"old-run", "stages":{"source":{"status":"PASS"}}}
            path.write_text(json.dumps(old), encoding="utf-8")
            state = g0_orchestrator._load_state(path, "b"*40)
            self.assertEqual(state["commit"], "b"*40)
            self.assertEqual(state["stages"], {})
            archived = path.parent / "history" / ("a"*40) / "old-run.json"
            self.assertTrue(archived.is_file())

    def test_state_lock_is_created_and_released(self):
        with tempfile.TemporaryDirectory() as temp:
            stream = g0_orchestrator._acquire_lock(Path(temp))
            g0_orchestrator._release_lock(stream)
            self.assertTrue((Path(temp) / "orchestrator.lock").is_file())

if __name__ == "__main__":
    unittest.main(verbosity=2)
