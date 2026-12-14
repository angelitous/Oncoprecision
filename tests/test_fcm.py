import numpy as np
import pytest
from oncoprecision.anatomy.fcm import fuzzy_c_means


def test_fcm_memberships_are_finite_and_sum_to_one():
    x = np.array([[0.0], [0.1], [0.2], [8.0], [8.1], [8.2]])
    result = fuzzy_c_means(x, 2, seed=7)
    assert result.centers.shape == (2, 1)
    assert result.memberships.shape == (6, 2)
    assert np.isfinite(result.memberships).all()
    assert np.allclose(result.memberships.sum(axis=1), 1.0)


def test_fcm_is_reproducible():
    x = np.array([[0.0], [0.2], [5.0], [5.2]])
    first, second = fuzzy_c_means(x, 2, seed=19), fuzzy_c_means(x, 2, seed=19)
    assert np.allclose(first.centers, second.centers)
    assert np.allclose(first.memberships, second.memberships)


def test_fcm_rejects_fuzzifier_at_or_below_one():
    with pytest.raises(ValueError):
        fuzzy_c_means(np.ones((4, 2)), 2, fuzzifier=1)


def test_fcm_iteration_count_matches_completed_updates():
    x = np.array([[0.0], [0.1], [5.0], [5.1]])
    result = fuzzy_c_means(x, 2, seed=23, max_iter=7, tolerance=1e-12)
    assert result.iterations == len(result.objective_history)
    assert 1 <= result.iterations <= 7



def test_fuzzy_memberships_for_fixed_centers_are_finite_and_sum_to_one():
    from oncoprecision.anatomy.fcm import fuzzy_memberships_for_centers

    features = np.array([[0.0], [0.25], [9.75], [10.0]])
    centers = np.array([[0.0], [10.0]])
    memberships = fuzzy_memberships_for_centers(features, centers)
    assert memberships.shape == (4, 2)
    assert np.isfinite(memberships).all()
    assert np.allclose(memberships.sum(axis=1), 1.0)
    assert np.array_equal(memberships[[0, 3]].argmax(axis=1), np.array([0, 1]))


def test_fuzzy_memberships_for_fixed_centers_rejects_invalid_inputs():
    from oncoprecision.anatomy.fcm import fuzzy_memberships_for_centers

    with pytest.raises(ValueError):
        fuzzy_memberships_for_centers(np.ones((2, 2)), np.ones((3, 1)))
    with pytest.raises(ValueError):
        fuzzy_memberships_for_centers(np.array([[np.nan]]), np.array([[0.0], [1.0]]))
