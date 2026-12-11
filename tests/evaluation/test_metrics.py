"""Metrics against scikit-learn reference cases; block bootstrap behaviour."""

import numpy as np
import pytest
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    mean_absolute_error,
    mean_squared_error,
    roc_curve,
)

from forge.evaluation.metrics import (
    average_precision,
    block_bootstrap_ci,
    classification_metrics,
    recall_at_budget,
    recall_at_fpr,
    regression_metrics,
)


@pytest.mark.parametrize("seed", range(5))
def test_regression_matches_sklearn(seed):
    rng = np.random.default_rng(seed)
    y = rng.normal(0, 3, 200)
    pred = y + rng.normal(0.5, 1, 200)
    groups = rng.choice(["M1", "M2", "M3"], 200)
    metrics = regression_metrics(y, pred, groups)
    assert metrics["mae"] == pytest.approx(mean_absolute_error(y, pred))
    assert metrics["rmse"] == pytest.approx(np.sqrt(mean_squared_error(y, pred)))
    assert metrics["bias"] == pytest.approx(np.mean(pred - y))
    for group in ("M1", "M2", "M3"):
        mask = groups == group
        assert metrics["by_group"][group]["mae"] == pytest.approx(
            mean_absolute_error(y[mask], pred[mask])
        )
        assert metrics["by_group"][group]["n"] == mask.sum()


@pytest.mark.parametrize("seed", range(10))
def test_classification_matches_sklearn_with_ties(seed):
    rng = np.random.default_rng(seed)
    y = (rng.random(300) < 0.1).astype(int)
    y[0] = 1
    scores = np.round(np.clip(0.3 * y + rng.random(300) * 0.7, 0, 1), 1)  # many ties
    assert average_precision(y, scores) == pytest.approx(average_precision_score(y, scores))
    metrics = classification_metrics(y, scores)
    assert metrics["brier"] == pytest.approx(brier_score_loss(y, scores))
    fpr, tpr, _ = roc_curve(y, scores, drop_intermediate=False)
    for max_fpr in (0.01, 0.05, 0.2):
        expected = tpr[fpr <= max_fpr].max()
        assert recall_at_fpr(y, scores, max_fpr)["recall"] == pytest.approx(expected)


def test_recall_at_budget_brute_force():
    rng = np.random.default_rng(3)
    y = (rng.random(100) < 0.2).astype(int)
    scores = np.round(rng.random(100), 1)
    result = recall_at_budget(y, scores, 0.15)
    best = 0.0
    for threshold in np.unique(scores):
        alert = scores >= threshold
        if alert.sum() <= 15:
            best = max(best, (alert & (y == 1)).sum() / y.sum())
    assert result["recall"] == pytest.approx(best) and result["alerts"] <= 15


def test_threshold_and_hypothetical_cost_use_thresholds_module():
    metrics = classification_metrics(
        [0, 0, 1, 1],
        [0.1, 0.6, 0.4, 0.9],
        threshold=0.5,
        costs={"false_negative": 10, "false_positive": 1},
    )
    at = metrics["at_threshold"]
    assert (at["tp"], at["fp"], at["fn"], at["tn"]) == (1, 1, 1, 1)
    assert at["hypothetical_cost"] == 11


def test_invalid_inputs_refused():
    with pytest.raises(ValueError):
        regression_metrics([1, 2], [1])
    with pytest.raises(ValueError):
        average_precision([0, 0], [0.1, 0.2])
    with pytest.raises(ValueError):
        classification_metrics([0, 2], [0.1, 0.2])


def _ar1(n, phi, rng):
    x = np.empty(n)
    x[0] = rng.normal()
    for i in range(1, n):
        x[i] = phi * x[i - 1] + rng.normal()
    return x


def test_block_bootstrap_wider_than_iid_on_autocorrelated_series():
    rng = np.random.default_rng(0)
    series = _ar1(600, 0.9, rng)
    mean = lambda x: x.mean()  # noqa: E731
    iid = block_bootstrap_ci(mean, {"x": series}, np.arange(600), n_boot=800)
    blocks = block_bootstrap_ci(mean, {"x": series}, np.arange(600) // 30, n_boot=800)
    assert blocks["blocks"] == 20
    assert (blocks["high"] - blocks["low"]) > 2 * (iid["high"] - iid["low"])


def test_iid_bootstrap_coverage_is_close_to_nominal():
    rng = np.random.default_rng(1)
    covered = 0
    repetitions = 200
    for i in range(repetitions):
        sample = rng.normal(0.0, 1.0, 100)
        ci = block_bootstrap_ci(
            lambda x: x.mean(), {"x": sample}, np.arange(100), n_boot=400, seed=i
        )
        covered += ci["low"] <= 0.0 <= ci["high"]
    assert 0.88 <= covered / repetitions <= 0.99


def test_block_bootstrap_keeps_rows_of_a_block_together():
    values = np.repeat([0.0, 10.0], 50)
    blocks = np.repeat([0, 1], 50)
    seen = set()

    def statistic(x):
        seen.add(round(x.mean(), 6))
        return x.mean()

    block_bootstrap_ci(statistic, {"x": values}, blocks, n_boot=200)
    assert seen <= {0.0, 5.0, 10.0}  # only whole blocks are drawn
    with pytest.raises(ValueError):
        block_bootstrap_ci(statistic, {"x": values}, np.zeros(100), n_boot=10)
