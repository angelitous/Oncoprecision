from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Iterable

from oncoprecision_lab.dataset_registry.manifests import DatasetSourceProfile
from oncoprecision_lab.foundation.errors import ContractError

PROFILE_DIR = Path(__file__).parent / "profiles"


class DatasetSourceRegistry:
    def __init__(self) -> None:
        self._profiles: dict[str, DatasetSourceProfile] = {}

    def register(self, profile: DatasetSourceProfile) -> None:
        if profile.dataset_id in self._profiles:
            raise ContractError(f"dataset {profile.dataset_id!r} already registered")
        self._profiles[profile.dataset_id] = profile

    def get(self, dataset_id: str) -> DatasetSourceProfile:
        try:
            return self._profiles[dataset_id]
        except KeyError:
            raise ContractError(f"unknown dataset {dataset_id!r}") from None

    def ids(self) -> list[str]:
        return sorted(self._profiles)

    def profiles(self) -> dict[str, DatasetSourceProfile]:
        return dict(self._profiles)

    def add_reference_release(self, dataset_id: str, release: str) -> DatasetSourceProfile:
        """Declare that this profile's capability claims apply to `release` (after you verified them)."""
        p = self.get(dataset_id)
        if release not in p.reference_releases:
            p = dataclasses.replace(p, reference_releases=p.reference_releases + (release,))
            self._profiles[dataset_id] = p
        return p

    def load_dir(self, path: Path) -> None:
        for f in sorted(Path(path).glob("*.json")):
            self.register(DatasetSourceProfile.from_dict(json.loads(f.read_text(encoding="utf-8"))))

    @classmethod
    def load_default(cls) -> "DatasetSourceRegistry":
        reg = cls()
        reg.load_dir(PROFILE_DIR)
        return reg
