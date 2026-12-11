"""Baseline predictors, train-only SPC limits, end-to-end report on a small scenario."""

import numpy as np
import pandas as pd
import pytest

from forge import cli
from forge.config import load_scenario
from forge.evaluation.reports import read_report, report_table
from forge.ingest.pipeline import ingest
from forge.models.baselines import (
    MeanPredictor,
    PersistencePredictor,
    WearTrendPredictor,
    evaluate_spc,
    p_outside,
)
from forge.sim.export import generate

from .helpers import ROOT


def _frame(n=400, slope=-0.02, seed=0):
    """Synthetic feature rows: bore = offset + level + slope * parts on the insert + noise."""
    rng = np.random.default_rng(seed)
    parts = np.arange(n) % 100 + 1
    offset = np.where(parts > 50, -1.0, 0.0)
    bore = offset + 2.0 + slope * parts + rng.normal(0, 0.1, n)
    measured = (np.arange(n) % 10) == 0
    last = pd.Series(np.where(measured, bore, np.nan)).shift(1).ffill().to_numpy()
    last_offset = pd.Series(np.where(measured, offset, np.nan)).shift(1).ffill().to_numpy()
    ago = (
        np.arange(n)
        - pd.Series(np.where(measured, np.arange(n), np.nan)).shift(1).ffill().to_numpy()
    )
    last_parts = pd.Series(np.where(measured, parts, np.nan)).shift(1).ffill().to_numpy()
    return pd.DataFrame(
        {
            "cycle_id": [f"M1-{i:07d}" for i in range(n)],
            "machine_id": "M1",
            "bore_dev_um": np.where(measured, bore, np.nan),
            "true_bore": bore,
            "last_meas_bore_um_1": last,
            "last_meas_parts_ago": ago,
            "last_meas_same_insert": (last_parts < parts).astype(float),
            "offset_change_since_last_meas_um": offset - last_offset,
            "setpoint_offset_um": offset,
            "parts_since_tool_change": parts.astype(float),
        }
    )


def test_predictors_interface_and_values(tmp_path):
    frame = _frame()
    train = frame.drop(columns="true_bore")
    for cls in (MeanPredictor, PersistencePredictor, WearTrendPredictor):
        model = cls(tolerance_um=8.0).fit(train, train)
        pred = model.predict(train)
        assert list(pred.columns) == ["cycle_id", "pred_bore_dev_um", "p_nonconforming"]
        assert (
            pred["pred_bore_dev_um"].notna().all() and pred["p_nonconforming"].between(0, 1).all()
        )
        loaded = cls.load(model.save(tmp_path).parent)
        assert np.allclose(loaded.predict(train)["pred_bore_dev_um"], pred["pred_bore_dev_um"])
    measured = train[train["bore_dev_um"].notna()]
    assert MeanPredictor().fit(train).predict(train)["pred_bore_dev_um"].iloc[0] == pytest.approx(
        measured["bore_dev_um"].mean()
    )
    persistence = PersistencePredictor().fit(train).predict(train)["pred_bore_dev_um"]
    assert persistence.iloc[0] == pytest.approx(
        measured["bore_dev_um"].mean()
    )  # no measurement yet
    assert persistence.iloc[15] == pytest.approx(train["bore_dev_um"].iloc[10])


def test_wear_trend_recovers_the_slope_and_beats_persistence():
    frame = _frame()
    train = frame.drop(columns="true_bore")
    trend = WearTrendPredictor().fit(train)
    assert trend.slope["M1"] == pytest.approx(-0.02, abs=0.003)
    errors = {
        cls.name: np.mean(
            np.abs(cls().fit(train).predict(train)["pred_bore_dev_um"] - frame["true_bore"])
        )
        for cls in (PersistencePredictor, WearTrendPredictor)
    }
    assert errors["wear_trend"] < errors["persistence"]


def test_p_outside_is_symmetric_and_monotone():
    p = p_outside([0.0, 4.0, 8.0, -8.0, 12.0], 2.0, 8.0)
    assert p[0] < p[1] < p[2] < p[4] and p[2] == pytest.approx(p[3])
    assert p[2] == pytest.approx(0.5, abs=1e-4)


def test_spc_limits_use_train_only():
    rng = np.random.default_rng(1)
    n = 600
    partition = np.repeat(["train", "validation", "calibration", "test"], n // 4)
    measured_ts = pd.Timestamp("2026-03-02T05:00Z") + pd.to_timedelta(np.arange(n), unit="min")
    measurements = pd.DataFrame(
        {
            "measurement_id": [f"G{i}" for i in range(n)],
            "cycle_id": [f"M1-{i:07d}" for i in range(n)],
            "measured_ts": measured_ts,
            "bore_dev_um": rng.normal(0, 1, n),
            "gauge_status": "ok",
        }
    )
    frame = pd.DataFrame(
        {
            "cycle_id": measurements["cycle_id"],
            "machine_id": "M1",
            "partition": partition,
            "end_ts": measured_ts,
        }
    )
    manifest = {"drifts": []}
    before = evaluate_spc(frame, measurements, manifest)["phase_one"]
    shifted = measurements.copy()
    shifted.loc[partition != "train", "bore_dev_um"] += 50.0  # only non-train data change
    after = evaluate_spc(frame, shifted, manifest)
    assert after["phase_one"] == before
    assert after["charts"]["shewhart"]["monitored_false_alarm_rate"] > 0.9


@pytest.fixture(scope="module")
def small_report(tmp_path_factory):
    sim = tmp_path_factory.mktemp("sim") / "test"
    generate(load_scenario(ROOT / "configs/scenarios/test.yaml"), sim)
    ingest(sim / "raw", sim / "curated", ROOT / "configs/ingest/machines.yaml")
    out = sim / "baselines.json"
    assert (
        cli.main(["baselines", "evaluate", "--data", str(sim), "--out", str(out), "--n-boot", "50"])
        == 0
    )
    return read_report(out)


def test_report_is_complete_with_intervals(small_report):
    metrics = small_report.metrics
    assert small_report.source.value == "SIM" and small_report.limitations
    assert [row["modèle"] for row in metrics["table"]] == ["mean", "persistence", "wear_trend"]
    for name, details in metrics["predictors"].items():
        ci = details["simulated_truth_all_parts"]["mae_ci"]
        assert ci["low"] <= ci["estimate"] <= ci["high"], name
        assert 0 <= details["threshold_validation"] <= 1.0 + 1e-12
    assert set(metrics["spc"]["charts"]) == {"shewhart", "ewma", "cusum"}
    assert metrics["current_practice_test"]["parts"] > 0
    table = report_table(small_report)
    assert "| modèle |" in table and "wear_trend" in table


def test_missing_scenario_directory(tmp_path):
    assert (
        cli.main(
            [
                "baselines",
                "evaluate",
                "--data",
                str(tmp_path / "x"),
                "--out",
                str(tmp_path / "r.json"),
            ]
        )
        == 2
    )
