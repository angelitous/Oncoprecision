from __future__ import annotations

import os

import pytest

from oncoprecision.training.compute_runtime import (
    ComputeRuntimeError,
    apply_device_policy,
    resolve_device_policy,
)


@pytest.mark.parametrize(
    ("requested", "cuda", "fallback", "expected"),
    [
        ("auto", True, True, "cuda"),
        ("auto", False, True, "cpu"),
        ("cpu", True, True, "cpu"),
        ("cuda", True, False, "cuda"),
        ("cuda", False, True, "cpu"),
    ],
)
def test_device_policy_resolution(requested, cuda, fallback, expected):
    profile = {"accelerators": {"cuda": {"available": cuda}}}
    assert resolve_device_policy(
        requested, profile, allow_cpu_fallback=fallback
    )["selected"] == expected


def test_cuda_policy_without_fallback_fails():
    with pytest.raises(ComputeRuntimeError, match="CUDA_REQUESTED_BUT_UNAVAILABLE"):
        resolve_device_policy(
            "cuda", {"accelerators": {"cuda": {"available": False}}},
            allow_cpu_fallback=False,
        )


def test_cpu_policy_hides_cuda_before_torch_import(monkeypatch):
    from types import SimpleNamespace
    import sys

    # Simulate a harmless already-imported torch module so this test is
    # independent of pytest collection order and optional model test imports.
    fake_torch = SimpleNamespace(
        cuda=SimpleNamespace(
            is_initialized=lambda: False,
            is_available=lambda: False,
        )
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.delitem(os.environ, "CUDA_VISIBLE_DEVICES", raising=False)
    apply_device_policy("cpu", cpu_threads=2)
    assert os.environ["CUDA_VISIBLE_DEVICES"] == ""
    assert os.environ["OMP_NUM_THREADS"] == "2"
    assert os.environ["MKL_NUM_THREADS"] == "2"
