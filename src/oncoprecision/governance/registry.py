"""Atomic JSON persistence for the non-identifying dataset registry."""
import json
from pathlib import Path
from oncoprecision.governance.contracts import DatasetRecord, DatasetRegistry


class DatasetRegistryStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def load(self) -> DatasetRegistry:
        if not self.path.exists():
            return DatasetRegistry()
        value = json.loads(self.path.read_text(encoding="utf-8"))
        return DatasetRegistry.from_dict(value)

    def register(self, record: DatasetRecord) -> DatasetRegistry:
        record.validate()
        current = self.load()
        existing = next((item for item in current.datasets if item.dataset_id == record.dataset_id), None)
        if existing is not None:
            if existing != record:
                raise ValueError("Dataset ID already exists with different metadata; update explicitly.")
            return current
        updated = DatasetRegistry(
            schema_version=current.schema_version,
            datasets=tuple(sorted((*current.datasets, record), key=lambda item: item.dataset_id)),
        )
        updated.validate()
        return updated

    def save(self, registry: DatasetRegistry) -> Path:
        registry.validate()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".part")
        temporary.write_text(
            json.dumps(registry.to_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self.path)
        return self.path
