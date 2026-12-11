"""SPC charts against values computed by hand."""

import numpy as np
import pytest

from forge.monitoring.spc import CUSUMChart, EWMAChart, Shewhart, make_chart, phase_one


def test_ewma_by_hand():
    chart = EWMAChart(mean=0.0, sigma=1.0, lam=0.2, L=3.0)
    out = [chart.update(x) for x in (1.0, 2.0, -1.0)]
    # z1 = 0.2 ; z2 = 0.2*2 + 0.8*0.2 = 0.56 ; z3 = -0.2 + 0.8*0.56 = 0.248
    assert [o["statistic"] for o in out] == pytest.approx([0.2, 0.56, 0.248])
    # half-width_1 = sqrt(0.2/1.8 * (1 - 0.8^2)) = 0.2 ; half-width_2 = sqrt(0.2/1.8 * (1 - 0.8^4))
    assert out[0]["upper"] == pytest.approx(3 * 0.2)
    assert out[1]["upper"] == pytest.approx(3 * np.sqrt(0.2 / 1.8 * (1 - 0.8**4)))
    assert not any(o["alarm"] for o in out)


def test_ewma_alarm_and_reset():
    chart = EWMAChart(mean=10.0, sigma=1.0, lam=0.5, L=1.0)
    first = chart.update(12.0)  # z = 11 ; width = sqrt(0.5/1.5*(1-0.25)) = 0.5
    assert first["statistic"] == pytest.approx(11.0) and first["alarm"]
    _, alarms = EWMAChart(mean=10.0, sigma=1.0, lam=0.5, L=1.0).run([12.0, 10.0])
    assert alarms.tolist() == [True, False]  # restarted from the centre after the alarm


def test_cusum_by_hand_with_reset():
    chart = CUSUMChart(mean=0.0, sigma=1.0, k=0.5, h=2.0)
    statistics, alarms = chart.run([1.0, 1.5, 2.0, -1.0])
    # C+ : 0.5, 1.5, 3.0 (> 2 : alarm, reset) ; then C- = max(0, -0.5 + 1) = 0.5
    assert statistics.tolist() == pytest.approx([0.5, 1.5, 3.0, 0.5])
    assert alarms.tolist() == [False, False, True, False]
    low = CUSUMChart(mean=0.0, sigma=2.0, k=0.5, h=1.0)
    assert [low.update(x)["low"] for x in (-2.0, -2.0)] == pytest.approx([1.0, 2.0])


def test_shewhart_and_phase_one():
    phase = phase_one([1.0, 3.0, 2.0, 4.0])
    assert phase.mean == pytest.approx(2.5)
    assert phase.sigma == pytest.approx(np.mean([2.0, 1.0, 2.0]) / 1.128)
    chart = make_chart("shewhart", phase, 2.0)
    assert isinstance(chart, Shewhart) and chart.k == 2.0
    assert chart.update(2.5 + 2.1 * phase.sigma)["alarm"]
    assert not chart.update(2.5 - 1.9 * phase.sigma)["alarm"]
    with pytest.raises(ValueError):
        phase_one([1.0, 1.0, 1.0])
    with pytest.raises(ValueError):
        EWMAChart(mean=0.0, sigma=1.0, lam=0.0)


def test_in_control_false_alarm_rate_is_low_for_wide_limits():
    rng = np.random.default_rng(0)
    values = rng.normal(0, 1, 5000)
    for kind, limit in (("shewhart", 3.5), ("ewma", 3.5), ("cusum", 6.0)):
        _, alarms = make_chart(kind, phase_one(values[:500]), limit).run(values[500:])
        assert alarms.mean() < 0.005, kind
