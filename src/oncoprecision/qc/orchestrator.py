"""Event-style aggregation of QC reports; this module does not rerun models."""
from collections.abc import Sequence
from oncoprecision.contracts import QCCheck, QCReport
from oncoprecision.qc.engine import build_qc_report


def aggregate_stage_reports(reports: Sequence[QCReport],
                            stage: str = "pipeline") -> QCReport:
    checks = []
    for report in reports:
        for check in report.checks:
            checks.append(QCCheck(
                name=f"{report.stage}.{check.name}",
                status=check.status,
                message=check.message,
                details=check.details,
                rule_id=check.rule_id or check.name,
            ))
    return build_qc_report(stage, checks)
