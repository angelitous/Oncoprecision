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


def test_worker_marks_blocked_campaign_as_blocked():
    status, code, blocked = worker._classify_supervisor_result(
        "run",
        {
            "last_cycle": {
                "campaigns": [
                    {"task_id": "density", "status": "BLOCKED", "reason_code": "NO_DATA"},
                ]
            }
        },
    )
    assert status == "BLOCKED"
    assert code == 2
    assert blocked[0]["reason_code"] == "NO_DATA"


def test_worker_accepts_only_completed_or_already_completed_campaigns():
    status, code, blocked = worker._classify_supervisor_result(
        "run",
        {
            "last_cycle": {
                "campaigns": [
                    {"task_id": "density", "status": "COMPLETED"},
                    {"task_id": "nvce", "status": "ALREADY_COMPLETED"},
                ]
            }
        },
    )
    assert status == "COMPLETED"
    assert code == 0
    assert blocked == []


def test_worker_blocks_when_no_campaigns_were_reported():
    status, code, blocked = worker._classify_supervisor_result(
        "run",
        {"last_cycle": {"campaigns": []}},
    )
    assert status == "BLOCKED"
    assert code == 2
    assert blocked == []


def test_worker_marks_all_completed_campaigns_as_no_work():
    status, code, blocked = worker._classify_supervisor_result(
        "run",
        {
            "last_cycle": {
                "campaigns": [
                    {"task_id": "density", "status": "ALREADY_COMPLETED"},
                    {"task_id": "nvce", "status": "ALREADY_COMPLETED"},
                ]
            }
        },
    )
    assert status == "NO_WORK"
    assert code == 0
    assert blocked == []


def test_worker_runs_new_campaign_when_some_campaigns_are_not_yet_complete():
    status, code, blocked = worker._classify_supervisor_result(
        "run",
        {
            "last_cycle": {
                "campaigns": [
                    {"task_id": "density", "status": "ALREADY_COMPLETED"},
                    {"task_id": "nvce", "status": "COMPLETED"},
                ]
            }
        },
    )
    assert status == "COMPLETED"
    assert code == 0
    assert blocked == []
