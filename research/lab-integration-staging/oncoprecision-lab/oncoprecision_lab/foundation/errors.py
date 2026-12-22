class OncoPrecisionError(Exception):
    """Base class for all integration-layer errors."""


class ContractError(OncoPrecisionError):
    """A canonical record violates its contract."""


class SourceSchemaError(OncoPrecisionError):
    """A source file does not expose the structure the adapter requires."""


class SourceIntegrityError(OncoPrecisionError):
    """A source file is missing, truncated or does not match its recorded hash."""


class TaskBlocked(OncoPrecisionError):
    def __init__(self, decision):
        self.decision = decision
        codes = ", ".join(sorted({r.code for r in decision.reasons})) or "no reason recorded"
        super().__init__(f"{decision.dataset_id}/{decision.release} x {decision.task}: BLOCK ({codes})")


class RestrictionViolation(OncoPrecisionError):
    def __init__(self, violations):
        self.violations = tuple(violations)
        super().__init__("; ".join(f"{v.code}: {v.message}" for v in self.violations))


class LeakageError(OncoPrecisionError):
    def __init__(self, findings):
        self.findings = tuple(findings)
        super().__init__("; ".join(f"{f.code}: {f.message}" for f in self.findings))


class StorageError(OncoPrecisionError):
    """Bounded-storage failure (integrity, size bound, recovery)."""


class ReproducibilityError(OncoPrecisionError):
    """An experiment manifest cannot be reproduced or is incomplete."""
