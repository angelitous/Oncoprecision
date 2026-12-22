"""Every field of every contract class must have a documented semantic contract."""
import dataclasses

import pytest

from oncoprecision_lab.canonical.acquisition import AcquisitionRecord
from oncoprecision_lab.canonical.annotation import AnnotationRecord
from oncoprecision_lab.canonical.breast import BreastRecord
from oncoprecision_lab.canonical.evidence import EvidenceRecord
from oncoprecision_lab.canonical.field_specs import FIELD_SPECS
from oncoprecision_lab.canonical.image import ImageRecord, ScaleInfo
from oncoprecision_lab.canonical.labels import LabelAssertion
from oncoprecision_lab.canonical.pathology import PathologyLinkage, PathologyRecord
from oncoprecision_lab.canonical.patient import PatientRecord
from oncoprecision_lab.canonical.study import StudyRecord
from oncoprecision_lab.compatibility.decision import CompatibilityDecision
from oncoprecision_lab.dataset_registry.manifests import DatasetManifest, DatasetSourceProfile
from oncoprecision_lab.experiments.manifest import DatasetUse, ExperimentManifest

CLASSES = [PatientRecord, StudyRecord, BreastRecord, AcquisitionRecord, ScaleInfo, ImageRecord, AnnotationRecord,
           LabelAssertion, PathologyLinkage, PathologyRecord, EvidenceRecord, CompatibilityDecision, ExperimentManifest,
           DatasetUse, DatasetManifest, DatasetSourceProfile]


@pytest.mark.parametrize("cls", CLASSES, ids=lambda c: c.__name__)
def test_every_field_has_a_semantic_spec(cls):
    specs = FIELD_SPECS[cls.__name__]
    fields = {f.name for f in dataclasses.fields(cls)}
    assert fields <= set(specs), f"undocumented fields in {cls.__name__}: {sorted(fields - set(specs))}"
    assert set(specs) <= fields, f"specs for non-existent fields in {cls.__name__}: {sorted(set(specs) - fields)}"
    for name, spec in specs.items():
        assert len(spec) == 4 and all(isinstance(s, str) and s for s in spec), (cls.__name__, name)
