"""Experiment manifest without patient-level identifiers."""
import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class ExperimentManifest:
    experiment_id: str
    research_question: str
    dataset_manifest_sha256: str
    split_manifest_sha256: str
    code_revision: str
    model_name: str
    model_version: str
    random_seed: int
    primary_endpoint: str
    created_utc: str

    def validate(self) -> None:
        for name in ("experiment_id", "research_question", "code_revision", "model_name",
                     "model_version", "primary_endpoint", "created_utc"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must not be empty.")
        for name in ("dataset_manifest_sha256", "split_manifest_sha256"):
            value = getattr(self, name)
            if len(value) != 64 or any(c not in "0123456789abcdef" for c in value.lower()):
                raise ValueError(f"{name} must be a SHA-256 hex digest.")

    def write(self, path: str | Path) -> Path:
        self.validate()
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix(target.suffix + ".part")
        temp.write_text(json.dumps(asdict(self), indent=2) + "\n", encoding="utf-8")
        temp.replace(target)
        return target
