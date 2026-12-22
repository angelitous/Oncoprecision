import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "phase0_inventory.py"


def test_phase0_inventory_observes_names_and_marks_the_rest_unknown(tmp_path):
    repo = tmp_path / "repo"
    (repo / "oncoprecision_lab" / "ingestion").mkdir(parents=True)     # collides with the integration layer
    (repo / "engines").mkdir()
    (repo / "engines" / "bcqe_engine.py").write_text("class BCQEEngine:\n    def run(self): ...\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_bcqe.py").write_text("def test_x():\n    assert True\n")
    out = tmp_path / "inv.json"
    subprocess.run([sys.executable, str(SCRIPT), str(repo), "--out", str(out)], check=True, capture_output=True)
    rep = json.loads(out.read_text())
    comp = {c["component_name"]: c for c in rep["components"]}
    assert comp["BCQE"]["classification"] == "OBSERVED" and "BCQEEngine" in comp["BCQE"]["existing_implementation"]
    assert comp["MLLE"]["classification"] == "UNKNOWN" and "confirm manually" in comp["MLLE"]["proposed_action"]
    assert comp["BCQE"]["verified_capabilities"] == []                       # a name is not a verified capability
    assert comp["BCQE"]["tests"] == ["tests/test_bcqe.py"]
    assert rep["merge_collisions"] == ["oncoprecision_lab/ingestion"]
    assert rep["repository"]["classification"] == "UNKNOWN" and rep["tests"]["run"] is None
