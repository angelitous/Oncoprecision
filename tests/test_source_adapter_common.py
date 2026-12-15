from __future__ import annotations

from pathlib import Path

import pytest

from oncoprecision.datasets.source_adapters.common import (
    SourceAdapterError,
    ensure_external_path,
)


def test_external_path_rejects_symlinked_input(tmp_path: Path):
    source = tmp_path / "real-source.csv"
    source.write_text("patient_id\n", encoding="utf-8")
    link = tmp_path / "linked-source.csv"
    try:
        link.symlink_to(source)
    except (NotImplementedError, OSError):
        pytest.skip("Symlink creation is unavailable in this runtime")

    with pytest.raises(SourceAdapterError, match="INPUT_PATH_SYMLINK_REJECTED"):
        ensure_external_path(link)


def test_external_path_accepts_normal_external_path(tmp_path: Path):
    source = tmp_path / "source.csv"
    source.write_text("patient_id\n", encoding="utf-8")
    assert ensure_external_path(source) == source.resolve()
