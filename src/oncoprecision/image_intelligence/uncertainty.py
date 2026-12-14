from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class UncertaintyComponent:
    name: str
    standard_uncertainty: float
    sensitivity_coefficient: float = 1.0
    source: str = "unspecified"

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("Uncertainty component name is required")
        if self.standard_uncertainty < 0 or not math.isfinite(self.standard_uncertainty):
            raise ValueError("Standard uncertainty must be finite and non-negative")
        if not math.isfinite(self.sensitivity_coefficient):
            raise ValueError("Sensitivity coefficient must be finite")


@dataclass(frozen=True)
class Measurement:
    value: float
    unit: str
    standard_uncertainty: float
    expanded_uncertainty: float
    coverage_factor: float
    components: tuple[UncertaintyComponent, ...]
    evidence_class: str
    method: str
    limitations: tuple[str, ...] = ()


def combine_uncertainty(
    value: float,
    unit: str,
    components: tuple[UncertaintyComponent, ...] | list[UncertaintyComponent],
    *,
    evidence_class: str,
    method: str,
    coverage_factor: float = 2.0,
    limitations: tuple[str, ...] = (),
) -> Measurement:
    """Combine independent standard uncertainties using first-order root-sum-square."""
    if not math.isfinite(value):
        raise ValueError("Measurement value must be finite")
    if coverage_factor <= 0 or not math.isfinite(coverage_factor):
        raise ValueError("Coverage factor must be positive and finite")
    variance = sum(
        (component.sensitivity_coefficient * component.standard_uncertainty) ** 2
        for component in components
    )
    standard = math.sqrt(variance)
    return Measurement(
        value=float(value),
        unit=unit,
        standard_uncertainty=standard,
        expanded_uncertainty=coverage_factor * standard,
        coverage_factor=coverage_factor,
        components=tuple(components),
        evidence_class=evidence_class,
        method=method,
        limitations=limitations,
    )
