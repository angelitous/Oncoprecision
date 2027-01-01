from __future__ import annotations

import json

from oncoprecision.training import worker


def test_worker_probe_emits_machine_readable_report(tmp_path, capsys):
    report = tmp_path / "compute.json"
    code = worker.main([
        "probe", "--device", "auto", "--report-json", str(report),
    ])
    assert code == 0
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["compute"]["schema_version"] == "1.0"
    assert payload["device_policy"]["selected"] in {"cpu", "cuda"}
    assert json.loads(capsys.readouterr().out)["device_policy"] == payload["device_policy"]
