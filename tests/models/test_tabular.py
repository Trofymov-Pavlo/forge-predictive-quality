"""Tabular virtual metrology: labels, leakage guards, persistence, end-to-end report."""

import numpy as np
import pandas as pd
import pytest

from forge import cli
from forge.config import load_scenario
from forge.evaluation.leakage import label_shuffle_check
from forge.evaluation.reports import read_report, report_table
from forge.features.metadata import FEATURE_NAMES
from forge.ingest.pipeline import ingest
from forge.models.tabular import (
    LABEL,
    TabularQualityModel,
    load_train_config,
    nonconforming_label,
)
from forge.sim.export import generate

from .helpers import ROOT

QUALITY = {"bore_tolerance_um": 8.0, "roundness_max_um": 4.0, "ra_max_um": 0.8}
SMALL_GRID = {
    "ridge": {"alpha": [1.0]},
    "hgb": {
        "learning_rate": [0.1],
        "max_leaf_nodes": [7],
        "min_samples_leaf": [10],
        "max_iter": [60],
    },
    "classifier": {
        "learning_rate": [0.1],
        "max_leaf_nodes": [7],
        "min_samples_leaf": [10],
        "max_iter": [40],
    },
}


def _frame(n=600, seed=0, prefix="a"):
    """Synthetic rows: the bore deviation depends on power and on the offset."""
    rng = np.random.default_rng(seed)
    frame = pd.DataFrame(rng.normal(0, 1, (n, len(FEATURE_NAMES))), columns=list(FEATURE_NAMES))
    frame["cycle_id"] = [f"{prefix}-{i:07d}" for i in range(n)]
    frame["machine_id"] = np.where(np.arange(n) % 2, "M2", "M1")
    frame["bore_dev_um"] = (
        4.0 * frame["power_mean_w"] + 3.0 * frame["setpoint_offset_um"] + rng.normal(0, 0.5, n)
    )
    frame["roundness_um"] = rng.uniform(1.0, 3.0, n)
    frame["ra_um"] = rng.uniform(0.2, 0.6, n)
    frame["ambient_temp_c"] = np.nan  # a column with no value at all
    frame[LABEL] = nonconforming_label(frame, QUALITY)
    return frame


@pytest.fixture(scope="module")
def fitted():
    train, validation, test = _frame(), _frame(300, 1, "b"), _frame(200, 2, "c")
    model = TabularQualityModel(QUALITY, grid=SMALL_GRID).fit(train, validation)
    return model, train, validation, test


def test_label_rule_with_missing_roundness_and_ra():
    nan = np.nan
    frame = pd.DataFrame(
        {
            "bore_dev_um": [0.0, 9.0, -9.0, 0.0, 0.0, 0.0, nan, nan],
            "roundness_um": [1.0, nan, 1.0, 5.0, nan, 1.0, nan, 5.0],
            "ra_um": [0.4, nan, 0.4, nan, 0.4, nan, nan, nan],
        }
    )
    label = nonconforming_label(frame, QUALITY)
    assert label.iloc[:4].tolist() == [0.0, 1.0, 1.0, 1.0]  # one violation is enough
    assert label.iloc[4:6].tolist() == [0.0, 0.0]  # not controlled: accepted on the rest
    assert np.isnan(label.iloc[6]) and label.iloc[7] == 1.0  # no bore: unknown unless violated


def test_interface_values_and_quantiles(fitted):
    model, _, _, test = fitted
    pred = model.predict(test)
    assert list(pred.columns) == ["cycle_id", "pred_bore_dev_um", "p_nonconforming"]
    assert pred["cycle_id"].tolist() == test["cycle_id"].tolist()
    assert pred["p_nonconforming"].between(0, 1).all()
    assert np.mean(np.abs(pred["pred_bore_dev_um"] - test["bore_dev_um"])) < 1.5
    quantiles = model.predict_quantiles(test)
    assert list(quantiles.columns) == ["cycle_id", "q05_um", "q50_um", "q95_um"]
    assert (quantiles["q05_um"] <= quantiles["q50_um"]).all()
    assert (quantiles["q50_um"] <= quantiles["q95_um"]).all()


def test_only_listed_features_reach_the_model(fitted):
    model, _, _, test = fitted
    poisoned = test.assign(bore_dev_um=1e6, true_bore_dev_um=1e6, vb_mm=1e6, conforming=False)
    pd.testing.assert_frame_equal(model.predict(test), model.predict(poisoned))
    assert not {"true_bore_dev_um", "vb_mm", "bore_dev_um"} & set(model.feature_names)


def test_fit_ignores_unmeasured_rows(fitted):
    model, train, validation, test = fitted
    extra = _frame(200, 5, "d").assign(bore_dev_um=np.nan, roundness_um=np.nan, ra_um=np.nan)
    other = TabularQualityModel(QUALITY, grid=SMALL_GRID).fit(pd.concat([train, extra]), validation)
    np.testing.assert_allclose(other.predict_point(test), model.predict_point(test))


def test_save_load_gives_identical_predictions(fitted, tmp_path):
    model, _, _, test = fitted
    loaded = TabularQualityModel.load(model.save(tmp_path).parent)
    pd.testing.assert_frame_equal(model.predict(test), loaded.predict(test), check_exact=True)
    pd.testing.assert_frame_equal(
        model.predict_quantiles(test), loaded.predict_quantiles(test), check_exact=True
    )


def test_shuffled_labels_do_not_beat_the_mean(fitted):
    model, train, validation, _ = fitted
    y_train, y_val = train["bore_dev_um"].to_numpy(), validation["bore_dev_um"].to_numpy()

    def minus_mae(estimator, x, y):
        return -float(np.mean(np.abs(estimator.predict(x) - y)))

    class Factory:
        def fit(self, x, y):
            frame = train.assign(bore_dev_um=y)
            self.inner = TabularQualityModel(QUALITY, grid=SMALL_GRID).fit(frame, validation)
            return self

        def predict(self, x):
            return self.inner.predict_point(x)

    result = label_shuffle_check(
        Factory,
        train,
        y_train,
        validation,
        y_val,
        minus_mae,
        baseline=-float(np.mean(np.abs(y_val - y_train.mean()))),
        tolerance=0.2,
        repeats=3,
    )
    # the real model, by contrast, is far better than the mean
    assert -np.mean(np.abs(model.predict_point(validation) - y_val)) > result["baseline"] + 2.0


def test_validation_without_nonconforming_uses_the_regression_score():
    train, validation = _frame(), _frame(200, 1, "b")
    validation = validation[validation["bore_dev_um"].abs() < 6]
    model = TabularQualityModel(QUALITY, grid=SMALL_GRID).fit(train, validation)
    assert model.score_source == "regression" and "sans non-conforme" in model.score_note


def test_time_budget_keeps_one_candidate_per_family():
    grid = {**SMALL_GRID, "ridge": {"alpha": [1.0, 10.0]}}
    model = TabularQualityModel(QUALITY, grid=grid, time_budget_s=1e-9).fit(
        _frame(), _frame(200, 1, "b")
    )
    assert set(model.regressors) == {"ridge", "hgb"} and model.skipped_candidates >= 1


def test_shipped_configuration_loads():
    config = load_train_config(ROOT / "configs/train/tabular.yaml")
    assert config.data == "data/sim/demo"


def test_cli_report_end_to_end(tmp_path):
    sim = tmp_path / "test"
    generate(load_scenario(ROOT / "configs/scenarios/test.yaml"), sim)
    ingest(sim / "raw", sim / "curated", ROOT / "configs/ingest/machines.yaml")
    config = tmp_path / "tabular.yaml"
    config.write_text(
        (ROOT / "configs/train/tabular.yaml")
        .read_text(encoding="utf-8")
        .replace("n_boot: 1000", "n_boot: 50"),
        encoding="utf-8",
    )
    out = tmp_path / "reports" / "tabular.json"
    command = ["train", "tabular", "--config", str(config), "--data", str(sim), "--out", str(out)]
    assert cli.main([*command, "--figures", str(tmp_path / "figures")]) == 0
    report = read_report(out)
    assert report.config["train"]["data"] == sim.as_posix()  # the data actually read
    metrics = report.metrics
    names = [row["modèle"] for row in metrics["table"]]
    assert {"mean", "persistence", "wear_trend", "ridge", "hgb", "tabular (retenu)"} <= set(names)
    assert [row["variables"] for row in metrics["ablation_table"]][0] == "signal seul"
    assert len(metrics["ablation_table"]) == 4 and len(metrics["optimism_table"]) == 2
    reference = metrics["ablation_table"][2]
    assert reference["Δ MAE vs contexte + mesures (µm)"] is None
    assert [row["défaut réel"] for row in metrics["errors_cause_table"]] == [
        "hors tolérance de cote",
        "circularité ou Ra seulement",
    ]
    assert metrics["timings"]["fit_seconds_all_features"] > 0
    assert "passed" in metrics["label_shuffle"] and report.limitations
    for key in ("table", "ablation_table", "optimism_table"):
        assert report_table(report, key=key).count("|") > 10
    assert (tmp_path / "models" / "tabular" / "tabular.joblib").is_file()
    assert (tmp_path / "figures" / "predictions_test.png").stat().st_size > 0


def test_cli_missing_data_returns_2(tmp_path):
    command = ["train", "tabular", "--config", str(ROOT / "configs/train/tabular.yaml")]
    command += ["--data", str(tmp_path / "absent"), "--out", str(tmp_path / "r.json")]
    assert cli.main(command) == 2
