"""Drift monitor: statistics on known values, thresholds, detection, parity, scoring."""

import heapq
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml
from scipy import stats

from forge import cli
from forge.config import load_scenario
from forge.evaluation.reports import read_report
from forge.monitoring.drift import (
    DriftConfig,
    DriftMonitor,
    bin_proportions,
    domain_auc,
    ks_statistic,
    psi_from_proportions,
    run_stream,
    score_run,
    summarise,
)
from forge.monitoring.state import DriftState, decide

ROOT = Path(__file__).resolve().parents[2]
SMALL = DriftConfig(
    monitored=["f1", "f2"],
    window=100,
    stride=10,
    domain_window=100,
    domain_stride=50,
    reference_sample=200,
    quality_window=50,
    coverage_window=30,
    min_reference=50,
    min_residuals=10,
)
START = pd.Timestamp("2026-03-02T05:00:00Z")


# ---------------------------------------------------------------- statistics


def test_psi_on_known_values():
    expected, actual = [0.25] * 4, [0.1, 0.2, 0.3, 0.4]
    by_hand = sum((a - e) * math.log(a / e) for a, e in zip(actual, expected, strict=True))
    assert psi_from_proportions(expected, actual) == pytest.approx(by_hand)
    assert by_hand == pytest.approx(0.2282, abs=1e-3)
    assert psi_from_proportions(expected, expected) == 0.0
    assert psi_from_proportions(expected, [0.0, 0.5, 0.5, 0.0]) > 1.0  # empty bins stay finite


def test_bin_proportions_ignore_missing_values():
    edges = np.array([1.0, 2.0])
    values = np.array([0.5, 1.0, 1.5, 2.0, 3.0, np.nan])
    assert bin_proportions(values, edges).tolist() == [0.2, 0.4, 0.4]


def test_ks_statistic_matches_scipy():
    rng = np.random.default_rng(0)
    reference, window = rng.normal(size=500), rng.normal(0.4, 1.3, size=300)
    expected = stats.ks_2samp(reference, window).statistic
    assert ks_statistic(np.sort(reference), window) == pytest.approx(expected)
    assert ks_statistic(np.sort(reference), np.array([np.nan])) == 0.0


def test_domain_auc_is_chance_without_drift_and_high_with_it():
    rng = np.random.default_rng(1)
    reference = rng.normal(size=(400, 3))
    assert abs(domain_auc(reference, rng.normal(size=(400, 3)), 0) - 0.5) < 0.1
    assert domain_auc(reference, rng.normal(size=(400, 3)) + [3.0, 0, 0], 0) > 0.95


def test_state_rule_table():
    ok = decide({})
    assert ok == (DriftState.OK, (), "aucune")
    assert decide({"input_ks": True})[::2] == (DriftState.SURVEILLANCE, "procédé")
    assert decide({"input_psi": True})[0] == DriftState.SURVEILLANCE
    assert decide({"input_psi": True, "domain_auc": True})[0] == DriftState.ALERT
    assert decide({"residual_cusum": True})[::2] == (DriftState.ALERT, "modèle")
    assert decide({"coverage_low": True, "input_ks": True})[::2] == (
        DriftState.ALERT,
        "procédé+modèle",
    )
    assert decide({"data_quality": True})[::2] == (DriftState.SURVEILLANCE, "données")
    with pytest.raises(ValueError, match="inconnus"):
        decide({"nope": True})


# ---------------------------------------------------------------- synthetic stream


def _stream(n, seed, shift_at=None, kind=None, start=START):
    """One machine, a cycle a minute, a part in five measured three minutes later."""
    rng = np.random.default_rng(seed)
    f1, f2 = rng.normal(size=n), rng.normal(size=n)
    prediction = rng.normal(0, 2, n)
    bore = prediction + rng.normal(0, 1, n)
    status = np.array(["ok"] * n, dtype=object)
    if shift_at is not None:
        after = np.arange(n) >= shift_at
        if kind == "process":
            f1 = f1 + 3.0 * after
        elif kind == "model":
            bore = bore + 3.0 * after
        elif kind == "quality":
            status[after] = "degraded"
            f1 = np.where(after, np.nan, f1)
            f2 = np.where(after, np.nan, f2)
    ends = start + pd.to_timedelta(np.arange(n), unit="min")
    measured = np.arange(n) % 5 == 0
    return pd.DataFrame(
        {
            "cycle_id": [f"M1-{i:07d}" for i in range(n)],
            "machine_id": "M1",
            "end_ts": ends,
            "signal_status": status,
            "f1": f1,
            "f2": f2,
            "bore_dev_um": np.where(measured, bore, np.nan),
            "measured_ts": ends + pd.Timedelta(minutes=3),
            "prediction": prediction,
        }
    )


def _monitor(seed=0):
    train = _stream(1500, 100 + seed, start=START - pd.Timedelta(days=3))
    return DriftMonitor(SMALL).fit(train, train["prediction"])


def _run(frame, monitor=None, calibration=1200):
    monitor = monitor or _monitor()
    boundary = frame["end_ts"].iloc[calibration]
    return monitor, run_stream(monitor, frame, frame["prediction"], boundary)


def _first_alarm(trace, shift_at, frame):
    at = frame["end_ts"].iloc[shift_at]
    later = trace[(trace["ts"] >= at) & (trace["state"] != "ok")]
    return later.iloc[0] if len(later) else None


def test_no_drift_stays_quiet():
    traces = [_run(_stream(4000, seed))[1] for seed in (1, 2, 3, 4, 5)]
    trace = pd.concat(traces)
    # false alerts exist (a monitor is never silent) but are rare on drift-free data
    assert (trace["state"] == "alerte").mean() < 0.02
    assert (trace["state"] != "ok").mean() < 0.06


@pytest.mark.parametrize(
    "kind, shift_at, expected_kind, expected_state",
    [
        ("process", 2400, "procédé", "alerte"),
        ("model", 2400, "modèle", "alerte"),
        ("quality", 2400, "données", "surveillance"),
    ],
)
def test_each_kind_of_drift_is_detected_and_named(kind, shift_at, expected_kind, expected_state):
    frame = _stream(4000, 2, shift_at, kind)
    _, trace = _run(frame)
    alarm = _first_alarm(trace[trace["ts"] >= frame["end_ts"].iloc[shift_at]], shift_at, frame)
    assert alarm is not None, kind
    delay = (alarm["ts"] - frame["end_ts"].iloc[shift_at]).total_seconds() / 60
    assert delay < 500
    final = trace[trace["state"] == expected_state]
    assert expected_kind in set(final[final["ts"] >= frame["end_ts"].iloc[shift_at]]["kind"])


def test_thresholds_come_from_calibration_only():
    quiet, shifted = _stream(4000, 3), _stream(4000, 3, 2400, "process")
    a, _ = _run(quiet)
    b, _ = _run(shifted)  # same first 1200 cycles, different future
    assert a.thresholds() == b.thresholds()
    assert a.thresholds()["M1"]["input_psi"] > 0


def test_calibration_too_short_is_refused():
    frame = _stream(200, 4)
    monitor = _monitor()  # window of 100 cycles: no score exists after 60 cycles
    with pytest.raises(ValueError, match="calibration trop courte"):
        run_stream(monitor, frame, frame["prediction"], frame["end_ts"].iloc[60])


def test_unknown_machine_is_refused():
    monitor = _monitor()
    row = _stream(1, 5).iloc[0].to_dict() | {"machine_id": "M9"}
    with pytest.raises(KeyError, match="M9"):
        monitor.update(row, 0.0)


def test_batch_and_online_replays_agree():
    frame = _stream(3000, 6, 2200, "model")
    boundary = frame["end_ts"].iloc[1200]
    _, batch = _run(frame, calibration=1200)

    monitor, rows, online = _monitor(), frame.to_dict("records"), []
    cycles = ((r["end_ts"], 1, i) for i, r in enumerate(rows))
    arrivals = (
        (r["measured_ts"], 0, i) for i, r in enumerate(rows) if not np.isnan(r["bore_dev_um"])
    )
    for ts, kind, i in heapq.merge(cycles, arrivals):  # a different ordering mechanism
        if monitor.calibrating and ts >= boundary:
            monitor.end_calibration()
        row = rows[i]
        if kind == 1:
            status = monitor.update(row, row["prediction"])
        else:
            status = monitor.update_measurement(row["cycle_id"], "M1", row["bore_dev_um"])
        if not monitor.calibrating:
            online.append((ts, "M1", status.state.value, "+".join(status.reasons), status.kind))
    pd.testing.assert_frame_equal(batch, pd.DataFrame(online, columns=batch.columns))


# ---------------------------------------------------------------- scoring


def test_score_run_delays_and_false_alarms_by_hand():
    start = pd.Timestamp("2026-03-03T08:00:00Z")
    drift = {"machine_id": "M1", "type": "thermal_drift", "start_utc": start.isoformat()}
    cycles = pd.DataFrame(
        {"machine_id": "M1", "end_ts": start + pd.to_timedelta(np.arange(-200, 200), unit="min")}
    )
    minute = pd.Timedelta(minutes=1)
    trace = pd.DataFrame(
        [
            (start - 150 * minute, "M1", "ok", "", "aucune"),
            (start - 100 * minute, "M1", "surveillance", "input_ks", "procédé"),  # false alarm
            (start - 90 * minute, "M1", "ok", "", "aucune"),
            (start - 1 * minute, "M1", "ok", "", "aucune"),
            (start + 30 * minute, "M1", "surveillance", "input_psi", "procédé"),
            (start + 60 * minute, "M1", "alerte", "residual_cusum", "modèle"),
        ],
        columns=["ts", "machine_id", "state", "reasons", "kind"],
    )
    scored = score_run(trace, cycles, {"drifts": [drift]}, start - 180 * minute)
    (detection,) = scored["detections"]
    assert detection["delay_surveillance_min"] == 30 and detection["delay_alert_min"] == 60
    assert detection["delay_surveillance_parts"] == 31  # cycles ending in [start, start + 30 min]
    assert detection["first_reasons_surveillance"] == "input_psi"
    assert not detection["preexisting_surveillance"]
    (exposure,) = scored["exposures"]
    assert exposure["exposure_cycles"] == 180 - 0  # [start - 180 min, start) holds 180 cycles
    assert exposure["episodes_surveillance"] == 1 and exposure["episodes_alert"] == 0


def test_summarise_gives_rates_delays_and_arl0():
    rows = pd.DataFrame(
        {
            "seed": [1, 2, 3, 4],
            "type": ["thermal_drift"] * 4,
            "detected_surveillance": [True, True, True, False],
            "detected_alert": [True, False, True, False],
            "delay_surveillance_min": [10.0, 20.0, 30.0, np.nan],
            "delay_alert_min": [50.0, np.nan, 70.0, np.nan],
            "delay_surveillance_parts": [5, 10, 15, np.nan],
            "delay_alert_parts": [25, np.nan, 35, np.nan],
            "preexisting_surveillance": [False, False, False, False],
            "preexisting_alert": [False, False, False, True],
            "onset_surveillance": [True, True, True, False],
            "first_reasons_surveillance": ["input_ks", "input_ks", "data_quality", None],
        }
    )
    exposures = pd.DataFrame(
        {
            "seed": [1, 2, 3, 4],
            "machine_id": "M1",
            "exposure_cycles": [1000] * 4,
            "episodes_surveillance": [1, 0, 0, 1],
            "episodes_alert": [0, 0, 0, 0],
        }
    )
    tables = summarise(rows, exposures, n_boot=100, seed=0)
    (row,) = tables["detection_table"]
    assert row["détection surveillance"] == 0.75 and row["délai médian surveillance (min)"] == 20.0
    assert row["délai médian alerte (min)"] == 60.0
    # the run already in alert at the fault start is set aside, not counted as a miss
    assert row["déjà en état alerte au début (exclues)"] == 1
    assert row["exécutions retenues alerte"] == 3 and row["détection alerte"] == pytest.approx(
        2 / 3
    )
    overall = tables["false_alarm_table"][0]
    assert overall["épisodes surveillance"] == 2
    assert (
        overall["ARL0 surveillance (cycles)"] == 2000.0 and overall["ARL0 alerte (cycles)"] is None
    )
    assert {
        (r["dérive"], r["premiers indicateurs"]): r["exécutions"]
        for r in tables["first_indicator_table"]
    } == {
        ("thermal_drift", "input_ks"): 2,
        ("thermal_drift", "data_quality"): 1,
    }


# ---------------------------------------------------------------- end to end


@pytest.mark.slow
def test_cli_on_a_short_scenario_with_injected_drifts(tmp_path):
    document = yaml.safe_load((ROOT / "configs/scenarios/drift.yaml").read_text(encoding="utf-8"))
    document["name"] = "drift_short"
    document["calendar"]["days"] = 9
    document["splits"] = {
        "train_days": 4,
        "validation_days": 2,
        "calibration_days": 1,
        "test_days": 2,
    }
    document["faults"] = [
        {"type": "hardness_shift", "machine_id": "M2", "start_day": 6, "intensity": 2.0},
        {"type": "thermal_drift", "machine_id": "M3", "start_day": 7, "intensity": 1.0},
    ]
    scenario = tmp_path / "drift_short.yaml"
    scenario.write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")
    assert load_scenario(scenario).name == "drift_short"
    out = tmp_path / "reports" / "drift.json"
    command = ["monitor", "evaluate", "--scenario", str(scenario), "--seeds", "2", "--n-boot", "50"]
    assert cli.main([*command, "--out", str(out), "--figures", str(tmp_path / "figures")]) == 0
    report = read_report(out)
    assert report.source.value == "SIM" and report.limitations
    assert {row["dérive"] for row in report.metrics["detection_table"]} == {
        "hardness_shift",
        "thermal_drift",
    }
    assert report.metrics["false_alarm_table"][0]["machine"] == "toutes machines"
    assert len(report.metrics["runs"]) == 2
    assert (tmp_path / "figures" / "drift_timeline_drift_short.png").stat().st_size > 0


def test_missing_scenario_returns_2(tmp_path):
    assert cli.main(["monitor", "evaluate", "--scenario", str(tmp_path / "x.yaml")]) == 2
