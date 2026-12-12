from dataclasses import replace

import numpy as np
import pytest

from oncoprecision.phantom.iec_stp import (
    IECSignalTransferConfig,
    IECSignalTransferExposure,
    IECSTPState,
    calibrate_iec_signal_transfer,
)
from oncoprecision.phantom.response_noise import KermaKind, KermaSource
from tests.test_phantom_iec_stp import make_config, make_exposures


def calibrate(exposures=None, config=None):
    return calibrate_iec_signal_transfer(
        make_exposures() if exposures is None else exposures,
        make_config() if config is None else config,
    )


def test_missing_kerma_value_abstains_without_exception():
    exposures = make_exposures()
    exposures[1] = replace(exposures[1], air_kerma_at_detector_ugy="invalid")
    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE
    assert result.qc_report.checks[0].status.value == "ABSTAIN"


def test_missing_artifact_reference_abstains_without_unhashable_error():
    exposures = make_exposures()
    exposures[0] = replace(exposures[0], image_artifact_reference=[])
    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE


def test_malformed_filter_metadata_abstains_without_exception():
    exposures = make_exposures()
    exposures[0] = replace(
        exposures[0],
        metadata=replace(exposures[0].metadata, filter_materials=None),
    )
    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE


def test_geometry_corrected_kerma_kind_must_be_incident_air_kerma():
    exposures = make_exposures()
    exposures[0] = replace(exposures[0], kerma_kind=KermaKind.ESAK)
    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE
    assert any(
        "not ESAK" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_each_exposure_requires_unique_setting_and_source_references():
    exposures = make_exposures()
    exposures[2] = replace(
        exposures[2],
        exposure_setting_reference=exposures[1].exposure_setting_reference,
    )
    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE
    assert any(
        "setting references must be unique" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_invalid_filter_material_contract_abstains():
    result = calibrate(
        config=make_config(snr_in_squared_filter_materials=None),
    )

    assert result.state is IECSTPState.NOT_EVALUABLE
