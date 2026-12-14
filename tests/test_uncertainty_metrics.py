import numpy as np
import pytest
from oncoprecision.anatomy.metrics import dice_coefficient, intersection_over_union
from oncoprecision.uncertainty.fuzzy import normalized_fuzzy_entropy


def test_overlap_metrics_on_identical_masks():
    a = np.array([[1, 1], [0, 0]], dtype=bool)
    assert dice_coefficient(a, a) == 1.0
    assert intersection_over_union(a, a) == 1.0


def test_empty_mask_metrics_are_undefined_not_perfect():
    a = np.zeros((2, 2), dtype=bool)
    assert dice_coefficient(a, a) is None
    assert intersection_over_union(a, a) is None


def test_fuzzy_entropy_distinguishes_certain_and_ambiguous_membership():
    values = np.array([[0.99, 0.01], [0.5, 0.5]])
    entropy, mean = normalized_fuzzy_entropy(values)
    assert entropy[0] < entropy[1]
    assert entropy[1] == pytest.approx(1.0)
    assert mean > 0.0
