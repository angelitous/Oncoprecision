"""Canonical experiment manifest re-export.

The former metadata-only dataclass has been superseded by the strict manifest
contract used by the append-only experiment registry.
"""
from oncoprecision.experiments.registry import ExperimentManifest

__all__ = ["ExperimentManifest"]
