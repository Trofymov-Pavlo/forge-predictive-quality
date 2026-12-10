import math
import random

import pytest

from forge.evaluation.thresholds import NO_ALERT_THRESHOLD, choose_threshold, confusion


def test_confusion_and_rare_class():
    metrics = confusion([0, 0, 0, 1], [0.1, 0.2, 0.8, 0.7], 0.5)
    assert (metrics["tn"], metrics["fp"], metrics["fn"], metrics["tp"]) == (2, 1, 0, 1)
    assert metrics["precision"] == 0.5
    assert metrics["recall"] == 1
    assert metrics["f1"] == pytest.approx(2 / 3)
    assert confusion([0, 0, 1], [0, 0, 0], 0.5)["recall"] == 0


def test_threshold_obeys_false_negative_cost():
    y, scores = [0, 0, 1], [0.1, 0.8, 0.4]
    cheap = choose_threshold(y, scores, 1, 10)
    expensive = choose_threshold(y, scores, 10, 1)
    assert confusion(y, scores, cheap)["fn"] == 1
    assert confusion(y, scores, expensive)["fn"] == 0


def test_threshold_matches_brute_force_with_ties():
    rng = random.Random(7)
    for _ in range(50):
        y = [rng.randrange(2) for _ in range(25)]
        scores = [rng.choice([0.0, 0.1, 0.4, 0.6, 0.9, 1.0]) for _ in y]

        def key(t, labels=y, predictions=scores):
            m = confusion(labels, predictions, t)
            return (m["fn"] * 7 + m["fp"] * 2, m["fp"], -t)

        expected = min({0.0, 1.0, NO_ALERT_THRESHOLD, *scores}, key=key)
        assert choose_threshold(y, scores, 7, 2) == expected


@pytest.mark.parametrize(
    "labels,scores,threshold",
    [
        ([], [], 0.5),
        ([1], [], 0.5),
        ([2], [0.1], 0.5),
        ([1], [math.nan], 0.5),
        ([1], [1.1], 0.5),
        ([1], [0.1], -1),
    ],
)
def test_invalid_metrics_rejected(labels, scores, threshold):
    with pytest.raises(ValueError):
        confusion(labels, scores, threshold)


def test_invalid_cost_rejected():
    with pytest.raises(ValueError):
        choose_threshold([0, 1], [0.1, 0.9], 0, 1)


def test_no_alert_is_possible_when_a_score_is_exactly_one():
    threshold = choose_threshold([0, 1], [1.0, 0.2], 1, 100)
    assert threshold == NO_ALERT_THRESHOLD
    metrics = confusion([0, 1], [1.0, 0.2], threshold)
    assert metrics["fp"] == 0
    assert metrics["fn"] == 1


@pytest.mark.parametrize("cost", [float("nan"), float("inf"), -1])
def test_nonfinite_cost_rejected(cost):
    with pytest.raises(ValueError):
        choose_threshold([0, 1], [0.1, 0.9], cost, 1)
