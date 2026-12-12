"""Precision analysis for repeated mammography phantom QA measurements.

The design estimates within-session repeatability and temporal, within-facility
intermediate precision for one fixed scanner/operator/protocol configuration.
It is not an inter-laboratory reproducibility study or an equipment acceptance
engine.
"""
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import StrEnum
import math
from typing import Any, Sequence

import numpy as np

from oncoprecision.contracts import QCCheck, QCReport, QCStatus
from oncoprecision.qc.engine import build_qc_report


PHANTOM_PRECISION_METHOD_ID = "ONCOPRECISION-PHANTOM-PRECISION"
PHANTOM_PRECISION_METHOD_VERSION = "1.0"


class PrecisionAnalysisState(StrEnum):
    NOT_EVALUABLE = "NOT_EVALUABLE"
    MEASURED = "MEASURED"


@dataclass(frozen=True)
class PrecisionStudyConfig:
    """Fixed study scope and explicit timing conditions.

    Reference fields must be opaque, non-identifying internal references. One
    study intentionally fixes facility, scanner, operator, phantom, protocol,
    metric, unit, method and processing pipeline.
    """

    study_id: str
    facility_reference: str
    scanner_profile_id: str
    operator_reference: str
    phantom_internal_id: str
    protocol_id: str
    protocol_version: str
    metric_name: str
    unit: str
    method_reference: str
    image_pipeline_id: str
    fixed_setup_reference: str
    repeatability_window_hours: float
    minimum_session_separation_hours: float


@dataclass(frozen=True)
class PrecisionObservation:
    """One independent phantom acquisition and one derived metric value."""

    observation_id: str
    session_id: str
    acquired_at: str
    value: float
    measurement_reference: str
    image_artifact_reference: str
    image_artifact_sha256: str
    environment_reference: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PrecisionSessionSummary:
    session_id: str
    observation_count: int
    mean: float
    sample_standard_deviation: float
    first_acquisition_at: str
    last_acquisition_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PrecisionANOVASummary:
    sessions: int
    replicates_per_session: int
    between_session_degrees_of_freedom: int
    within_session_degrees_of_freedom: int
    between_session_mean_square: float
    within_session_mean_square: float
    between_session_variance_component_raw: float
    between_session_variance_component: float
    variance_component_truncated_at_zero: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PhantomPrecisionResult:
    method_id: str
    method_version: str
    study_id: str
    state: PrecisionAnalysisState
    qc_report: QCReport
    facility_reference: str
    scanner_profile_id: str
    operator_reference: str
    phantom_internal_id: str
    protocol_id: str
    protocol_version: str
    metric_name: str
    unit: str
    method_reference: str
    image_pipeline_id: str
    fixed_setup_reference: str
    observation_count: int
    session_count: int
    replicates_per_session: int | None
    grand_mean: float | None
    repeatability_variance: float | None
    repeatability_standard_deviation: float | None
    repeatability_cv_percent: float | None
    between_session_variance: float | None
    between_session_standard_deviation: float | None
    intermediate_precision_variance: float | None
    intermediate_precision_standard_deviation: float | None
    intermediate_precision_cv_percent: float | None
    anova: PrecisionANOVASummary | None
    sessions: tuple[PrecisionSessionSummary, ...]
    observations: tuple[PrecisionObservation, ...]
    limitations: tuple[str, ...]

    def to_qa_measurements(self) -> tuple[Any, ...]:
        """Convert measured precision components to independent QA metrics."""
        if self.state is not PrecisionAnalysisState.MEASURED:
            return ()

        from oncoprecision.qa.equipment import QAMeasurement

        method = (
            f"{self.method_id} v{self.method_version}; "
            "balanced one-way random-effects ANOVA, method of moments"
        )
        values = [
            ("precision_grand_mean", self.grand_mean, self.unit),
            (
                "repeatability_standard_deviation",
                self.repeatability_standard_deviation,
                self.unit,
            ),
            (
                "between_session_standard_deviation",
                self.between_session_standard_deviation,
                self.unit,
            ),
            (
                "intermediate_precision_standard_deviation",
                self.intermediate_precision_standard_deviation,
                self.unit,
            ),
        ]
        if self.repeatability_cv_percent is not None:
            values.append(("repeatability_cv", self.repeatability_cv_percent, "%"))
        if self.intermediate_precision_cv_percent is not None:
            values.append(("intermediate_precision_cv", self.intermediate_precision_cv_percent, "%"))

        return tuple(
            QAMeasurement(
                metric_name=name,
                value=float(value),
                unit=unit,
                method_reference=method,
            )
            for name, value, unit in values
            if value is not None
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "method_id": self.method_id,
            "method_version": self.method_version,
            "study_id": self.study_id,
            "state": self.state.value,
            "qc": self.qc_report.to_dict(),
            "scope": {
                "facility_reference": self.facility_reference,
                "scanner_profile_id": self.scanner_profile_id,
                "operator_reference": self.operator_reference,
                "phantom_internal_id": self.phantom_internal_id,
                "protocol_id": self.protocol_id,
                "protocol_version": self.protocol_version,
                "metric_name": self.metric_name,
                "unit": self.unit,
                "method_reference": self.method_reference,
                "image_pipeline_id": self.image_pipeline_id,
                "fixed_setup_reference": self.fixed_setup_reference,
            },
            "observation_count": self.observation_count,
            "observations": [item.to_dict() for item in self.observations],
            "session_count": self.session_count,
            "replicates_per_session": self.replicates_per_session,
            "grand_mean": self.grand_mean,
            "repeatability_variance": self.repeatability_variance,
            "repeatability_standard_deviation": self.repeatability_standard_deviation,
            "repeatability_cv_percent": self.repeatability_cv_percent,
            "between_session_variance": self.between_session_variance,
            "between_session_standard_deviation": self.between_session_standard_deviation,
            "intermediate_precision_variance": self.intermediate_precision_variance,
            "intermediate_precision_standard_deviation": (
                self.intermediate_precision_standard_deviation
            ),
            "intermediate_precision_cv_percent": self.intermediate_precision_cv_percent,
            "anova": None if self.anova is None else self.anova.to_dict(),
            "sessions": [item.to_dict() for item in self.sessions],
            "interpretation": "WITHIN_FACILITY_TEMPORAL_INTERMEDIATE_PRECISION_ONLY",
            "equipment_acceptance": False,
            "clinical_interpretation": False,
            "limitations": list(self.limitations),
        }


def _timestamp(value: str) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float, np.number))
        and not isinstance(value, (bool, np.bool_))
        and math.isfinite(float(value))
    )


def _valid_sha256(value: str) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        int(value, 16)
    except ValueError:
        return False
    return True


def _config_blockers(config: PrecisionStudyConfig) -> list[str]:
    required = (
        config.study_id,
        config.facility_reference,
        config.scanner_profile_id,
        config.operator_reference,
        config.phantom_internal_id,
        config.protocol_id,
        config.protocol_version,
        config.metric_name,
        config.unit,
        config.method_reference,
        config.image_pipeline_id,
        config.fixed_setup_reference,
    )
    blockers = []
    if not all(isinstance(value, str) and value.strip() for value in required):
        blockers.append("Every study scope field and fixed-setup reference is required.")
    if not _finite_number(config.repeatability_window_hours) or (
        config.repeatability_window_hours <= 0
    ):
        blockers.append("repeatability_window_hours must be positive and finite.")
    if not _finite_number(config.minimum_session_separation_hours) or (
        config.minimum_session_separation_hours <= 0
    ):
        blockers.append("minimum_session_separation_hours must be positive and finite.")
    return blockers


def _empty_result(
    config: PrecisionStudyConfig,
    observation_count: int,
    blockers: Sequence[str],
    observations: Sequence[PrecisionObservation] = (),
) -> PhantomPrecisionResult:
    check = QCCheck(
        "precision_study_design",
        QCStatus.ABSTAIN,
        "The precision study is incomplete or violates the declared design.",
        {"blockers": tuple(blockers)},
    )
    return PhantomPrecisionResult(
        method_id=PHANTOM_PRECISION_METHOD_ID,
        method_version=PHANTOM_PRECISION_METHOD_VERSION,
        study_id=config.study_id,
        state=PrecisionAnalysisState.NOT_EVALUABLE,
        qc_report=build_qc_report("phantom_precision", [check]),
        facility_reference=config.facility_reference,
        scanner_profile_id=config.scanner_profile_id,
        operator_reference=config.operator_reference,
        phantom_internal_id=config.phantom_internal_id,
        protocol_id=config.protocol_id,
        protocol_version=config.protocol_version,
        metric_name=config.metric_name,
        unit=config.unit,
        method_reference=config.method_reference,
        image_pipeline_id=config.image_pipeline_id,
        fixed_setup_reference=config.fixed_setup_reference,
        observation_count=observation_count,
        session_count=0,
        replicates_per_session=None,
        grand_mean=None,
        repeatability_variance=None,
        repeatability_standard_deviation=None,
        repeatability_cv_percent=None,
        between_session_variance=None,
        between_session_standard_deviation=None,
        intermediate_precision_variance=None,
        intermediate_precision_standard_deviation=None,
        intermediate_precision_cv_percent=None,
        anova=None,
        sessions=(),
        observations=tuple(observations),
        limitations=(
            "No precision component is reported when the declared study design is invalid.",
        ),
    )


def analyze_phantom_precision(
    observations: Sequence[PrecisionObservation],
    config: PrecisionStudyConfig,
) -> PhantomPrecisionResult:
    """Estimate repeatability and temporal intermediate precision.

    A balanced one-way random-effects model is used:

        y_ij = grand_mean + session_effect_i + within_session_error_ij

    The variance components are method-of-moments ANOVA estimates. The session
    component is constrained to zero when its raw estimate is negative. This
    is an engineering analysis, not a complete ISO 5725 inter-laboratory study.
    """
    records = tuple(observations)
    blockers = _config_blockers(config)
    if len(records) < 4:
        blockers.append("At least two sessions with two independent acquisitions each are required.")
    if blockers:
        return _empty_result(config, len(records), blockers, records)

    ids = [item.observation_id for item in records]
    measurement_refs = [item.measurement_reference for item in records]
    artifact_refs = [item.image_artifact_reference for item in records]
    artifact_hashes = [item.image_artifact_sha256.casefold() for item in records]
    parsed_times: dict[str, datetime] = {}

    if any(not isinstance(value, str) or not value.strip() for value in ids):
        blockers.append("Every observation requires a non-empty observation_id.")
    if len(ids) != len(set(ids)):
        blockers.append("Observation identifiers must be unique.")
    if any(not isinstance(value, str) or not value.strip() for value in measurement_refs):
        blockers.append("Every observation requires a source measurement reference.")
    if len(measurement_refs) != len(set(measurement_refs)):
        blockers.append("Each observation must reference an independent source measurement.")
    if any(not isinstance(value, str) or not value.strip() for value in artifact_refs):
        blockers.append("Every observation requires an image artifact reference.")
    if any(not _valid_sha256(value) for value in artifact_hashes):
        blockers.append("Every source image artifact must have a valid SHA-256 digest.")
    if len(artifact_hashes) != len(set(artifact_hashes)):
        blockers.append("Independent replicate acquisitions must have distinct source image hashes.")

    for item in records:
        if not isinstance(item.session_id, str) or not item.session_id.strip():
            blockers.append("Every observation requires a non-empty session_id.")
            continue
        if not _finite_number(item.value):
            blockers.append("Every observation value must be a finite numeric scalar.")
        parsed = _timestamp(item.acquired_at)
        if parsed is None:
            blockers.append("acquired_at must be an ISO-8601 timestamp with a timezone.")
        else:
            parsed_times[item.observation_id] = parsed
        if not isinstance(item.environment_reference, str) or not item.environment_reference.strip():
            blockers.append("Each observation requires an environment-condition reference.")

    if blockers:
        return _empty_result(config, len(records), blockers, records)

    grouped: dict[str, list[PrecisionObservation]] = {}
    for item in records:
        grouped.setdefault(item.session_id, []).append(item)

    if len(grouped) < 2:
        blockers.append("At least two temporally separated sessions are required.")
    replicate_counts = {len(items) for items in grouped.values()}
    if len(replicate_counts) != 1 or (replicate_counts and min(replicate_counts) < 2):
        blockers.append("Every session must contain the same number of at least two replicates.")

    ordered_groups: list[tuple[str, list[PrecisionObservation], datetime, datetime]] = []
    for session_id, items in grouped.items():
        ordered = sorted(items, key=lambda value: parsed_times[value.observation_id])
        first_time = parsed_times[ordered[0].observation_id]
        last_time = parsed_times[ordered[-1].observation_id]
        duration_hours = (last_time - first_time).total_seconds() / 3600.0
        if duration_hours > config.repeatability_window_hours:
            blockers.append(
                f"Session {session_id} exceeds the declared repeatability time window."
            )
        ordered_groups.append((session_id, ordered, first_time, last_time))

    ordered_groups.sort(key=lambda item: item[2])
    for previous, current in zip(ordered_groups, ordered_groups[1:], strict=False):
        gap_hours = (current[2] - previous[3]).total_seconds() / 3600.0
        if gap_hours < config.minimum_session_separation_hours:
            blockers.append("Sessions do not meet the declared minimum temporal separation.")
            break

    if blockers:
        return _empty_result(config, len(records), blockers, records)

    replicate_count = next(iter(replicate_counts))
    session_values = [
        np.asarray([float(item.value) for item in items], dtype=np.float64)
        for _, items, _, _ in ordered_groups
    ]
    all_values = np.concatenate(session_values)
    session_means = np.asarray([float(values.mean()) for values in session_values])
    grand_mean = float(all_values.mean())
    session_count = len(session_values)

    ss_within = float(sum(np.square(values - values.mean()).sum() for values in session_values))
    ss_between = float(replicate_count * np.square(session_means - grand_mean).sum())
    df_within = session_count * (replicate_count - 1)
    df_between = session_count - 1
    ms_within = ss_within / df_within
    ms_between = ss_between / df_between

    raw_session_variance = (ms_between - ms_within) / replicate_count
    session_variance = max(0.0, raw_session_variance)
    repeatability_variance = ms_within
    intermediate_variance = repeatability_variance + session_variance

    repeatability_sd = math.sqrt(repeatability_variance)
    session_sd = math.sqrt(session_variance)
    intermediate_sd = math.sqrt(intermediate_variance)
    repeatability_cv = (
        repeatability_sd / abs(grand_mean) * 100.0
        if abs(grand_mean) > np.finfo(float).eps else None
    )
    intermediate_cv = (
        intermediate_sd / abs(grand_mean) * 100.0
        if abs(grand_mean) > np.finfo(float).eps else None
    )

    session_summaries = tuple(
        PrecisionSessionSummary(
            session_id=session_id,
            observation_count=len(values),
            mean=float(np.mean([item.value for item in values])),
            sample_standard_deviation=float(
                np.std([item.value for item in values], ddof=1)
            ),
            first_acquisition_at=first_time.isoformat(),
            last_acquisition_at=last_time.isoformat(),
        )
        for session_id, values, first_time, last_time in ordered_groups
    )
    anova = PrecisionANOVASummary(
        sessions=session_count,
        replicates_per_session=replicate_count,
        between_session_degrees_of_freedom=df_between,
        within_session_degrees_of_freedom=df_within,
        between_session_mean_square=ms_between,
        within_session_mean_square=ms_within,
        between_session_variance_component_raw=raw_session_variance,
        between_session_variance_component=session_variance,
        variance_component_truncated_at_zero=raw_session_variance < 0,
    )

    checks = [
        QCCheck(
            "balanced_precision_design",
            QCStatus.PASS,
            "The study has balanced repeated acquisitions within temporally separated sessions.",
            {
                "session_count": session_count,
                "replicates_per_session": replicate_count,
                "repeatability_window_hours": config.repeatability_window_hours,
                "minimum_session_separation_hours": config.minimum_session_separation_hours,
            },
        ),
        QCCheck(
            "independent_acquisition_provenance",
            QCStatus.PASS,
            "Each observation references a distinct source measurement and image artifact hash.",
            {"observation_count": len(records)},
        ),
        QCCheck(
            "variance_component_estimation",
            QCStatus.REVIEW_REQUIRED if raw_session_variance < 0 else QCStatus.PASS,
            (
                "The raw between-session variance estimate was negative and has been "
                "constrained to zero; interpret this component with caution."
                if raw_session_variance < 0
                else "Balanced one-way random-effects ANOVA components were estimated."
            ),
            {
                "between_session_variance_component_raw": raw_session_variance,
                "between_session_variance_component": session_variance,
                "within_session_mean_square": ms_within,
                "between_session_mean_square": ms_between,
            },
        ),
        QCCheck(
            "interpretation_scope",
            QCStatus.REVIEW_REQUIRED,
            (
                "This estimates repeatability and temporal, within-facility intermediate "
                "precision for one fixed scanner/operator configuration. It does not "
                "estimate inter-operator or inter-laboratory reproducibility and applies "
                "no equipment acceptance threshold."
            ),
            {
                "facility_reference": config.facility_reference,
                "scanner_profile_id": config.scanner_profile_id,
                "operator_reference": config.operator_reference,
                "phantom_internal_id": config.phantom_internal_id,
                "protocol_id": config.protocol_id,
                "protocol_version": config.protocol_version,
                "metric_name": config.metric_name,
                "unit": config.unit,
                "image_pipeline_id": config.image_pipeline_id,
                "fixed_setup_reference": config.fixed_setup_reference,
            },
        ),
    ]
    if intermediate_sd == 0:
        checks.append(QCCheck(
            "zero_observed_dispersion",
            QCStatus.WARNING,
            "All observed dispersion components are zero; verify source precision and rounding.",
            {},
        ))
    if repeatability_cv is None:
        checks.append(QCCheck(
            "coefficient_of_variation",
            QCStatus.WARNING,
            "CV was omitted because the grand mean is zero or numerically indistinguishable from zero.",
            {},
        ))

    return PhantomPrecisionResult(
        method_id=PHANTOM_PRECISION_METHOD_ID,
        method_version=PHANTOM_PRECISION_METHOD_VERSION,
        study_id=config.study_id,
        state=PrecisionAnalysisState.MEASURED,
        qc_report=build_qc_report("phantom_precision", checks),
        facility_reference=config.facility_reference,
        scanner_profile_id=config.scanner_profile_id,
        operator_reference=config.operator_reference,
        phantom_internal_id=config.phantom_internal_id,
        protocol_id=config.protocol_id,
        protocol_version=config.protocol_version,
        metric_name=config.metric_name,
        unit=config.unit,
        method_reference=config.method_reference,
        image_pipeline_id=config.image_pipeline_id,
        fixed_setup_reference=config.fixed_setup_reference,
        observation_count=len(records),
        session_count=session_count,
        replicates_per_session=replicate_count,
        grand_mean=grand_mean,
        repeatability_variance=repeatability_variance,
        repeatability_standard_deviation=repeatability_sd,
        repeatability_cv_percent=repeatability_cv,
        between_session_variance=session_variance,
        between_session_standard_deviation=session_sd,
        intermediate_precision_variance=intermediate_variance,
        intermediate_precision_standard_deviation=intermediate_sd,
        intermediate_precision_cv_percent=intermediate_cv,
        anova=anova,
        sessions=session_summaries,
        observations=records,
        limitations=(
            "The design holds facility, scanner, operator, phantom, protocol, metric, unit and image pipeline fixed.",
            "Between-session variation is temporal within-facility intermediate precision, not inter-laboratory reproducibility.",
            "The balanced one-way random-effects ANOVA uses method-of-moments variance components.",
            "The model assumes independent acquisitions, approximately normal within-session errors and comparable variance across sessions.",
            "Negative raw between-session variance components are truncated to zero and retained in the ANOVA audit fields.",
            "CV is reported only when the grand mean is non-zero and should be interpreted cautiously.",
            "No repeatability limit, manufacturer tolerance, acceptance threshold, baseline or PASS/FAIL decision is applied.",
            "No clinical performance, metrological traceability, dosimeter accuracy or physicist concordance is established.",
        ),
    )
