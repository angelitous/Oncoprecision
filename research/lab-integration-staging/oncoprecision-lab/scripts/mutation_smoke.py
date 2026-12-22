"""Mutation smoke test: deliberately breaks one safeguard at a time and checks that the suite notices.
A mutant that SURVIVES (suite still green) means a safeguard is untested. Run from the repo root."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
P = "oncoprecision_lab/"
MUTANTS = [
    ("failed evidence ignored by rules", P + "compatibility/capability_checks.py", "if ev.status is EvidenceStatus.FAILED:", "if False:"),
    ("stale evidence accepted", P + "compatibility/capability_checks.py", "    if stale:", "    if False:"),
    ("BLOCK never produced", P + "compatibility/source_task_matrix.py", "if any(res.outcome is RuleOutcome.BLOCK for res in results):", "if False:"),
    ("TEST allowed in optimization", P + "compatibility/restrictions.py", "return \"TEST split used for fitting, tuning or normalization\" if used else None", "return None"),
    ("physical units always allowed", P + "compatibility/restrictions.py", "return \"physical units (mm) were requested\" if req.report_physical_units else None", "return None"),
    ("BI-RADS accepted as histopathology", P + "canonical/labels.py", "if self.origin is LabelOrigin.HISTOPATHOLOGY:", "if False:"),
    ("BI-RADS 2 treated as explicit negative", P + "dataset_adapters/vindr_mammo/adapter.py", 'if birads == "1":', 'if birads in ("1", "2"):'),
    ("verified pathology link without temporal relation", P + "canonical/pathology.py", "if lk.temporal is TemporalRelation.UNKNOWN:", "if False:"),
    ("patient in several splits undetected", P + "domain_validation/distribution.py", "if len(splits) > 1:", "if False:"),
    ("invalid box geometry undetected", P + "domain_validation/geometry.py", "if not (g.x_min < g.x_max and g.y_min < g.y_max):", "if False:"),
    ("optimization on sealed split undetected", P + "experiments/leakage.py", "elif u.split_roles.get(o.split, UseRole.NOT_USED) is not UseRole.OPTIMIZATION:", "elif False:"),
    ("cache serves unverified bytes", P + "ingestion/image_streaming.py", "if expected_sha256 is not None and digest != expected_sha256:", "if False:"),
    ("absolute paths allowed in provenance", P + "foundation/provenance.py", "if self.origin_file is not None and is_unsafe_path(self.origin_file):", "if False:"),
    ("patient splits generated without identity", P + "dataset_registry/splits.py", "if any(p.identity_resolution is not IdentityResolution.SOURCE_PATIENT_ID for p in snap.patients.values()):", "if False:"),
]


def main() -> int:
    survivors = 0
    for name, rel, old, new in MUTANTS:
        path = ROOT / rel
        original = path.read_text()
        if old not in original:
            print(f"?? {name}: pattern not found in {rel}")
            survivors += 1
            continue
        try:
            path.write_text(original.replace(old, new, 1))
            r = subprocess.run([sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider"], cwd=ROOT,
                               capture_output=True, text=True)
        finally:
            path.write_text(original)
        killed = r.returncode != 0
        survivors += not killed
        print(f"{'KILLED  ' if killed else 'SURVIVED'} {name}")
    print(f"\n{len(MUTANTS) - survivors}/{len(MUTANTS)} mutants killed")
    return 1 if survivors else 0


if __name__ == "__main__":
    sys.exit(main())
