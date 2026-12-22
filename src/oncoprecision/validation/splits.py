"""Patient-level partition integrity checks."""
from collections.abc import Mapping, Sequence


class SplitLeakageError(ValueError):
    """A patient pseudonym occurs in more than one split."""


def validate_patient_splits(splits: Mapping[str, Sequence[str]],
                            required_names: tuple[str, ...] = ("train", "validation", "test")
                            ) -> dict[str, int]:
    missing = [name for name in required_names if name not in splits]
    if missing:
        raise ValueError(f"Missing required split names: {', '.join(missing)}")
    seen: dict[str, str] = {}
    counts = {}
    for name, identifiers in splits.items():
        if len(identifiers) != len(set(identifiers)):
            raise SplitLeakageError(f"Duplicate pseudonyms inside split '{name}'.")
        counts[name] = len(identifiers)
        for identifier in identifiers:
            if not identifier or not identifier.strip():
                raise ValueError("Patient pseudonyms must be non-empty.")
            if identifier in seen:
                raise SplitLeakageError(f"Patient overlap between '{seen[identifier]}' and '{name}'.")
            seen[identifier] = name
    if any(counts[name] == 0 for name in required_names):
        raise ValueError("Required patient splits must not be empty.")
    return counts
