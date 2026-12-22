from __future__ import annotations

import re

from oncoprecision_lab.foundation.errors import ContractError

CONTRACT_VERSION = "1.0.0-proposed"
_RELEASE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]*$")


def validate_release(release: str) -> str:
    if not isinstance(release, str) or not _RELEASE.match(release):
        raise ContractError(f"invalid release identifier {release!r}")
    return release


class ReleaseRegistry:
    """A (dataset, release) pair is frozen to one manifest hash the first time it is registered."""

    def __init__(self) -> None:
        self._frozen: dict[tuple[str, str], str] = {}

    def freeze(self, dataset_id: str, release: str, manifest_hash: str) -> None:
        key = (dataset_id, validate_release(release))
        prev = self._frozen.get(key)
        if prev is not None and prev != manifest_hash:
            raise ContractError(f"release {dataset_id}/{release} is already frozen with a different manifest hash")
        self._frozen[key] = manifest_hash

    def hash_of(self, dataset_id: str, release: str) -> str:
        try:
            return self._frozen[(dataset_id, release)]
        except KeyError:
            raise ContractError(f"release {dataset_id}/{release} is not frozen") from None
