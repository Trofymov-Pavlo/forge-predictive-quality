"""Only labels received after a shadow prediction may authorize a promotion."""

import pytest

from forge.registry.retrain import Shadow


def prepared():
    model = Shadow(train=3, holdout=2)
    for i in range(3):
        model.predict(i, 0, i)
        model.measure(i, 2)
    assert model.candidate is None
    model.predict(3, 0, 3)
    model.alert()
    return model


@pytest.mark.parametrize(("observed", "won"), [(0, False), (1, False), (2, True)])
def test_strict_out_of_sample_improvement(observed, won):
    model = prepared()
    model.measure(3, 2)  # Predicted before the fit.
    model.measure(3, 2)
    model.measure(1234, 2)
    assert model.errors == []
    for i in (4, 5):
        assert model.predict(i, 0, i) == 0
        assert model.champion is None
        model.measure(i, observed)
    assert model.candidate is None
    assert model.promotions == int(won)
    assert model.predict(6, 0, 6) == (2 if won else 0)


def test_no_labels_no_promotion():
    model = Shadow(train=3, holdout=2)
    for i in range(10):
        model.predict(i, 0, i)
        model.measure(i, float("nan"))
        model.alert()
    assert model.trials == model.promotions == 0


def test_new_challenger_ignores_late_results_from_previous_trial():
    model = prepared()
    model.predict(4, 0, 4)
    for i in (5, 6, 7):
        model.predict(i, 0, i)
        model.measure(i, 2)
    model.alert()
    assert model.trials == 2
    model.measure(4, 2)
    assert not model.errors
    assert model.predict(8, 0, 8) == 2
