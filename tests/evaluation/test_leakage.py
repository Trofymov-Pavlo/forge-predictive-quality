"""Leakage guards catch deliberately leaky builders and pipelines."""

import numpy as np
import pandas as pd
import pytest
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, mean_absolute_error, roc_auc_score
from sklearn.neighbors import KNeighborsRegressor

from forge.evaluation.leakage import (
    LeakageError,
    assert_asof_invariant,
    label_shuffle_check,
    optimism_report,
)

from .synthetic import contract_data

CUTOFF = pd.Timestamp("2026-03-02T09:10:00Z")  # mid-shift: a measurement is in flight


def honest_builder(data):
    """Last measured bore of the machine available at end_ts, events so far, own signal RMS."""
    cycles = data["cycles"].sort_values("end_ts")
    measured = data["measurements"].merge(data["cycles"][["cycle_id", "machine_id"]], on="cycle_id")
    features = pd.merge_asof(
        cycles,
        measured[["machine_id", "measured_ts", "bore_dev_um"]].sort_values("measured_ts"),
        left_on="end_ts",
        right_on="measured_ts",
        by="machine_id",
        direction="backward",
    )
    events = data["events"].sort_values("ts")
    features["events_so_far"] = np.searchsorted(
        events["ts"].to_numpy(), features["end_ts"].to_numpy(), side="right"
    )
    rms = (
        data["signals"]
        .set_index("cycle_id")["values"]
        .map(lambda v: float(np.sqrt(np.mean(np.square(v)))))
    )
    features["vib_rms"] = features["cycle_id"].map(rms)
    return features[["cycle_id", "bore_dev_um", "events_so_far", "vib_rms"]]


def own_measurement_builder(data):
    """Leak: joins each cycle to its own measurement, available only 20 minutes later."""
    features = data["cycles"].merge(
        data["measurements"][["cycle_id", "bore_dev_um"]], on="cycle_id", how="left"
    )
    return features[["cycle_id", "bore_dev_um"]]


def centered_window_builder(data):
    """Leak: a centred rolling mean looks at the next cycles."""
    cycles = data["cycles"].sort_values("end_ts")
    cycles["coolant_smooth"] = cycles.groupby("machine_id")["coolant_temp_c"].transform(
        lambda s: s.rolling(5, center=True, min_periods=1).mean()
    )
    return cycles[["cycle_id", "coolant_smooth"]]


def global_scaling_builder(data):
    """Leak: standardisation fitted on the whole dataset, future included."""
    cycles = data["cycles"].copy()
    column = cycles["coolant_temp_c"]
    cycles["coolant_z"] = (column - column.mean()) / column.std()
    return cycles[["cycle_id", "coolant_z"]]


def test_honest_builder_passes():
    result = assert_asof_invariant(honest_builder, contract_data(), CUTOFF)
    assert result["past_cycles"] > 0
    assert result["perturbed_rows"]["measurements"] > 0 and result["perturbed_rows"]["signals"] > 0


@pytest.mark.parametrize(
    "builder", [own_measurement_builder, centered_window_builder, global_scaling_builder]
)
def test_leaky_builders_are_detected(builder):
    with pytest.raises(LeakageError, match="fuite as-of"):
        assert_asof_invariant(builder, contract_data(), CUTOFF)


def test_empty_check_refused():
    with pytest.raises(ValueError, match="test vide"):
        assert_asof_invariant(honest_builder, contract_data(), pd.Timestamp("2030-01-01T00:00Z"))


def _classification(seed=0, n=1200):
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, 4))
    y = (X[:, 0] + 0.5 * X[:, 1] + rng.normal(0, 0.8, n) > 1.5).astype(int)
    return X[: n // 2], y[: n // 2], X[n // 2 :], y[n // 2 :]


def _pr_auc(model, X, y):
    return average_precision_score(y, model.predict_proba(X)[:, 1])


def _roc_auc(model, X, y):
    return roc_auc_score(y, model.predict_proba(X)[:, 1])


def test_shuffled_labels_stay_at_baseline_for_a_sound_pipeline():
    X_train, y_train, X_eval, y_eval = _classification()
    real = LogisticRegression().fit(X_train, y_train)
    assert _pr_auc(real, X_eval, y_eval) > 3 * y_eval.mean()  # the signal is real
    result = label_shuffle_check(
        LogisticRegression,
        X_train,
        y_train,
        X_eval,
        y_eval,
        _roc_auc,
        baseline=0.5,
        tolerance=0.15,
        repeats=20,
    )
    assert result["shuffled_score_mean"] < 0.65
    assert len(result["shuffled_scores"]) == 20


def test_shuffled_labels_expose_a_pipeline_that_sees_eval_labels():
    X_train, y_train, X_eval, y_eval = _classification()

    class Cheater:
        """Predicts from the evaluation labels it should never see."""

        def fit(self, X, y):
            return self

        def predict_proba(self, X):
            return np.c_[1 - y_eval, y_eval].astype(float)

    with pytest.raises(LeakageError, match="étiquettes permutées"):
        label_shuffle_check(
            Cheater,
            X_train,
            y_train,
            X_eval,
            y_eval,
            _roc_auc,
            baseline=0.5,
            tolerance=0.15,
        )


def test_random_split_is_optimistic_on_drifting_data():
    rng = np.random.default_rng(0)
    n = 800
    t = np.arange(n, dtype=float)
    times = pd.Series(pd.Timestamp("2026-03-02T05:00Z") + pd.to_timedelta(t, unit="min"))
    y = np.sin(t / 60.0) * 5 + t / 100 + rng.normal(0, 0.3, n)  # drift over time
    X = pd.DataFrame({"t": t})
    report = optimism_report(
        lambda: KNeighborsRegressor(5),
        X,
        y,
        times,
        lambda m, X, y: -mean_absolute_error(y, m.predict(X)),
    )
    assert report["optimism"] > 1.0  # random split hides the drift
    assert report["random_score"] > report["temporal_score"]
