from __future__ import annotations

import random

import numpy as np
import pytest

from oncoprecision.training import training_checkpoint as checkpoint
from oncoprecision.training.training_checkpoint import (
    TrainingCheckpointError,
    restore_training_checkpoint,
    save_training_checkpoint,
)


def _model_and_optimizer():
    torch = pytest.importorskip("torch")
    model = torch.nn.Linear(3, 2)
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.01)
    scheduler = torch.optim.lr_scheduler.StepLR(optimizer, step_size=1, gamma=0.5)
    return model, optimizer, scheduler


def test_full_state_checkpoint_round_trip_restores_optimizer_scheduler_and_rng(tmp_path):
    torch = pytest.importorskip("torch")
    random.seed(17)
    np.random.seed(18)
    torch.manual_seed(19)
    sampler = torch.Generator()
    sampler.manual_seed(20)

    model, optimizer, scheduler = _model_and_optimizer()
    inputs = torch.ones((4, 3))
    target = torch.tensor([0, 1, 0, 1])
    loss = torch.nn.functional.cross_entropy(model(inputs), target)
    loss.backward()
    optimizer.step()
    scheduler.step()

    history = [{"epoch": 1, "loss": float(loss.item())}]
    best_state = {
        key: value.detach().cpu().clone()
        for key, value in model.state_dict().items()
    }
    identity = {
        "dataset_manifest_sha256": "a" * 64,
        "split_manifest_sha256": "b" * 64,
        "protocol_sha256": "c" * 64,
        "code_commit_sha": "d" * 40,
        "training_config": {"seed": 19, "max_epochs": 5},
    }
    path = tmp_path / "campaign" / "resume.pt"
    digest = save_training_checkpoint(
        path,
        torch=torch,
        identity=identity,
        model=model,
        optimizer=optimizer,
        scheduler=scheduler,
        completed_epoch=1,
        global_step=1,
        best_metric=0.25,
        best_epoch=1,
        stale_epochs=0,
        history=history,
        best_model_state=best_state,
        sampler_generator=sampler,
        extra={"best_metric_name": "validation_loss"},
    )

    expected_python = random.random()
    expected_numpy = float(np.random.random())
    expected_torch = torch.rand(4)
    expected_sampler = sampler.get_state().clone()
    expected_parameters = {
        key: value.detach().clone()
        for key, value in model.state_dict().items()
    }
    expected_optimizer_state = optimizer.state_dict()
    expected_scheduler_state = scheduler.state_dict()

    resumed_model, resumed_optimizer, resumed_scheduler = _model_and_optimizer()
    resumed_sampler = torch.Generator()
    restored = restore_training_checkpoint(
        path,
        torch=torch,
        expected_identity=identity,
        model=resumed_model,
        optimizer=resumed_optimizer,
        scheduler=resumed_scheduler,
        sampler_generator=resumed_sampler,
    )

    assert restored["checkpoint_sha256"] == digest
    assert restored["completed_epoch"] == 1
    assert restored["global_step"] == 1
    assert restored["best_epoch"] == 1
    assert restored["history"] == history
    assert restored["extra"]["best_metric_name"] == "validation_loss"
    for key, expected in expected_parameters.items():
        assert torch.equal(resumed_model.state_dict()[key], expected)
    assert resumed_optimizer.state_dict()["param_groups"] == expected_optimizer_state["param_groups"]
    assert resumed_scheduler.state_dict() == expected_scheduler_state
    assert torch.equal(resumed_sampler.get_state(), expected_sampler)
    assert random.random() == expected_python
    assert float(np.random.random()) == expected_numpy
    assert torch.equal(torch.rand(4), expected_torch)


def test_checkpoint_rejects_a_different_campaign_identity_before_restoring(tmp_path):
    torch = pytest.importorskip("torch")
    model, optimizer, scheduler = _model_and_optimizer()
    path = tmp_path / "resume.pt"
    identity = {"dataset_manifest_sha256": "a" * 64}
    save_training_checkpoint(
        path,
        torch=torch,
        identity=identity,
        model=model,
        optimizer=optimizer,
        scheduler=scheduler,
        completed_epoch=0,
        global_step=0,
        best_metric=1.0,
        best_epoch=0,
        stale_epochs=0,
        history=[],
    )

    other_model, other_optimizer, other_scheduler = _model_and_optimizer()
    with pytest.raises(TrainingCheckpointError, match="TRAINING_CHECKPOINT_IDENTITY_MISMATCH"):
        restore_training_checkpoint(
            path,
            torch=torch,
            expected_identity={"dataset_manifest_sha256": "f" * 64},
            model=other_model,
            optimizer=other_optimizer,
            scheduler=other_scheduler,
        )


def test_checkpoint_persistence_callback_runs_after_atomic_write(tmp_path):
    torch = pytest.importorskip("torch")
    model, optimizer, scheduler = _model_and_optimizer()
    path = tmp_path / "resume.pt"
    observed = []

    def persist(destination):
        assert destination == path
        assert destination.is_file()
        observed.append(destination.read_bytes())

    checkpoint.set_checkpoint_persistence_callback(persist)
    try:
        digest = save_training_checkpoint(
            path,
            torch=torch,
            identity={"dataset_manifest_sha256": "a" * 64},
            model=model,
            optimizer=optimizer,
            scheduler=scheduler,
            completed_epoch=1,
            global_step=1,
            best_metric=0.5,
            best_epoch=1,
            stale_epochs=0,
            history=[],
        )
    finally:
        checkpoint.set_checkpoint_persistence_callback(None)

    assert len(observed) == 1
    assert observed[0]
    assert digest == checkpoint._sha256_file(path)


def test_checkpoint_persistence_callback_failure_blocks_false_durability_claim(tmp_path):
    torch = pytest.importorskip("torch")
    model, optimizer, scheduler = _model_and_optimizer()
    path = tmp_path / "resume.pt"

    def fail_persist(_destination):
        raise OSError("volume commit failed")

    checkpoint.set_checkpoint_persistence_callback(fail_persist)
    try:
        with pytest.raises(
            TrainingCheckpointError,
            match="TRAINING_CHECKPOINT_PERSISTENCE_CALLBACK_FAILED",
        ):
            save_training_checkpoint(
                path,
                torch=torch,
                identity={"dataset_manifest_sha256": "a" * 64},
                model=model,
                optimizer=optimizer,
                scheduler=scheduler,
                completed_epoch=1,
                global_step=1,
                best_metric=0.5,
                best_epoch=1,
                stale_epochs=0,
                history=[],
            )
    finally:
        checkpoint.set_checkpoint_persistence_callback(None)

    assert path.is_file()


