import numpy as np
import pytest
from scipy.io import savemat

from forge.datasets import nasa_milling as nasa
from forge.models import wear

N_CASES, PER_CASE = 4, 5


def write_fixture(path, corrupt=False, missing_vb=True):
    rng = np.random.default_rng(0)
    n = N_CASES * PER_CASE
    data = np.empty(n, dtype=[(key, object) for key in (*nasa.FIELDS.values(), *nasa.CHANNELS)])
    for i in range(n):
        case, run = i // PER_CASE + 1, i % PER_CASE + 1
        wear_mm = 0.05 * run
        data["case"][i], data["run"][i] = case, run
        data["VB"][i] = np.array([]) if missing_vb and run == 2 else wear_mm
        data["time"][i], data["DOC"][i], data["feed"][i], data["material"][i] = run * 2, 1.5, 0.5, 1
        for channel in nasa.CHANNELS:
            data[channel][i] = np.clip(rng.normal(0, 1 + wear_mm * 5, 400), -9, 9)
    if corrupt:
        data["smcAC"][3] = np.full(400, 1e30)
    savemat(path / "mill.mat", {"mill": data})
    (path / "Readme.pdf").write_bytes(b"fixture")
    return path


def config(path):
    return wear.WearConfig.model_validate(
        {
            "data": str(path),
            "seed": 0,
            "ridge_alpha": 10.0,
            "gbm": {"n_estimators": 10, "max_depth": 2, "learning_rate": 0.1, "subsample": 0.8},
            "cnn": {"epochs": 5, "lr": 0.01, "channels": 4, "downsample": 10, "weight_decay": 0.0},
            "bootstrap": {"n_boot": 20, "seed": 0},
        }
    )


def test_missing_vb_never_imputed_and_corrupt_run_listed(tmp_path):
    write_fixture(tmp_path, corrupt=True)
    measured, features, signals, excluded = wear.load_dataset(tmp_path)
    assert len(measured) == N_CASES * (PER_CASE - 1) - 1  # run 2 unmeasured, one run excluded
    assert measured.vb_mm.notna().all() and np.isfinite(features.to_numpy()).all()
    assert [(e["case"], e["run"]) for e in excluded] == [(1, 4)]
    assert signals.shape[0] == len(measured)


def test_leave_one_case_out_never_mixes_cases(tmp_path, monkeypatch):
    write_fixture(tmp_path)
    seen = []
    original = wear.fit_predict_cnn

    def spy(settings, seed, train_signals, train_extra, y, test_signals, test_extra):
        seen.append((len(y), len(test_signals)))
        return original(settings, seed, train_signals, train_extra, y, test_signals, test_extra)

    monkeypatch.setattr(wear, "fit_predict_cnn", spy)
    measured, features, signals, _ = wear.load_dataset(tmp_path)
    y, cases, predictions = wear.leave_one_case_out(config(tmp_path), measured, features, signals)
    assert len(seen) == N_CASES and all(a + b == len(y) for a, b in seen)
    assert all(np.isfinite(p).all() for p in predictions.values())
    # train mean of the other cases only
    first = cases == 1
    assert predictions["mean"][first][0] == pytest.approx(y[~first].mean())


def test_report_is_nasa_and_complete(tmp_path):
    write_fixture(tmp_path)
    report = wear.evaluate(config(tmp_path))
    assert report.source.value == "NASA" and report.partitions["scheme"] == "leave-one-case-out"
    assert {row["model"] for row in report.metrics["table"]} == set(wear.MODELS)
    assert len(report.metrics["by_case"]) == N_CASES
    assert report.metrics["excluded_runs"] == []
