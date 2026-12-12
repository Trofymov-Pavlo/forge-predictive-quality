"""Anomaly detection: protocol guards, detectors, thresholds, end to end on synthetic files."""

import zlib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from forge import cli
from forge.anomaly import bosch, sim
from forge.anomaly.autoencoder import AutoencoderDetector, cut_windows
from forge.anomaly.detectors import METHODS, AnomalyDetector
from forge.anomaly.evaluation import evaluate_scores, thresholds_from_normals
from forge.datasets.bosch import BoschIndex

ROOT = Path(__file__).resolve().parents[2]


def _cycles(n=300, seed=0, shift=0.0):
    rng = np.random.default_rng(seed)
    return pd.DataFrame(
        {
            "cycle_id": [f"c{seed}-{i}" for i in range(n)],
            "operation": rng.choice(["OP00", "OP01"], n),
            "a": rng.normal(10 + shift, 1, n),
            "b": rng.normal(0, 1, n),
        }
    )


def _detector(method):
    return AnomalyDetector(method, ["a", "b"], "operation", columns=["a"], seed=0)


@pytest.mark.parametrize("method", METHODS)
def test_detector_ranks_outliers_and_survives_save_load(method, tmp_path):
    detector = _detector(method).fit(_cycles())
    normal, odd = _cycles(seed=1), _cycles(seed=2, shift=6.0)
    scores = detector.score(normal)["anomaly_score"], detector.score(odd)["anomaly_score"]
    assert np.median(scores[1]) > np.quantile(scores[0], 0.9)
    detector.save(tmp_path)
    loaded = AnomalyDetector.load(tmp_path)
    pd.testing.assert_frame_equal(loaded.score(odd), detector.score(odd))


def test_cycle_without_signal_gets_no_score():
    detector = _detector("mahalanobis").fit(_cycles())
    frame = _cycles(5, seed=3)
    frame.loc[2, "a"] = np.nan
    scores = detector.score(frame)["anomaly_score"]
    assert np.isnan(scores[2]) and np.isfinite(scores.drop(2)).all()


def test_fit_refuses_a_bad_process():
    frame = _cycles().assign(label="good")
    frame.loc[0, "label"] = "bad"
    with pytest.raises(ValueError, match="bad"):
        _detector("iforest").fit(frame)
    with pytest.raises(ValueError, match="bad"):
        AutoencoderDetector(lambda row: None, "operation").fit(frame)


def _index(per_group=12):
    rows = []
    for machine in ("M01", "M02", "M03"):
        for timeframe in ("Feb_2019", "Aug_2019", "Feb_2021"):
            for i in range(per_group):
                rows.append(
                    {
                        "file": f"{machine}_{timeframe}_{i:03d}",
                        "machine": machine,
                        "operation": "OP00",
                        "timeframe": timeframe,
                        "period_start": pd.to_datetime(timeframe, format="%b_%Y"),
                        "label": "bad" if i < 2 else "good",
                    }
                )
    return pd.DataFrame(rows)


def test_partitions_keep_bad_out_of_train_and_test_years_apart():
    index = _index()
    for target in (None, "M03"):
        parts = bosch.partitions(index, 0.25, 0, target)
        train, validation = index[parts == "train"], index[parts == "validation"]
        assert (train["label"] == "good").all()
        assert train["period_start"].dt.year.max() == 2019
        assert validation["period_start"].dt.year.max() == 2019
        assert set(validation["label"]) == {"good", "bad"}
    main = bosch.partitions(index, 0.25, 0)
    assert set(index[main == "test"]["timeframe"]) == {"Feb_2021"}
    transfer = bosch.partitions(index, 0.25, 0, "M03")
    assert set(index[transfer == "test"]["machine"]) == {"M03"}
    assert "M03" not in set(index[transfer.isin(["train", "validation"])]["machine"])


def test_thresholds_do_not_depend_on_the_evaluated_rows():
    normals = np.random.default_rng(0).normal(size=200)
    thresholds = thresholds_from_normals(normals)
    assert np.mean(normals > thresholds[0.05]) <= 0.05
    y = np.r_[np.zeros(90), np.ones(10)]
    for shift in (0.0, 5.0):
        scores = np.r_[np.random.default_rng(1).normal(size=90), np.full(10, shift)]
        result = evaluate_scores(y, scores, thresholds, np.arange(100), n_boot=50)
        for level, point in result["at_thresholds"].items():
            assert point["threshold"] == thresholds[float(level.rstrip("%")) / 100]


def test_windows_cover_the_end_and_drop_the_mean():
    signal = np.arange(300 * 3, dtype=np.float32).reshape(300, 3)
    windows = cut_windows(signal, 128)
    assert windows.shape == (3, 3, 128)
    np.testing.assert_allclose(windows.mean(axis=2), 0, atol=1e-3)
    assert cut_windows(signal[:50], 128).shape == (1, 3, 128)


# ---------------------------------------------------------------- end to end, BOSCH


def _synthetic(index):
    """Noise; a `bad` file carries a 300 Hz tone, plus impacts."""

    def load(row):
        rng = np.random.default_rng(zlib.crc32(row["file"].encode()))
        signal = rng.normal(0, 100, (6000, 3)) + [0, 0, 1000]
        if row["label"] == "bad":
            signal += 400 * np.sin(2 * np.pi * 300 * np.arange(6000) / 2000)[:, None]
            signal[::500] += 2000
        return signal.astype(np.float32)

    return load


def _config(**changes):
    autoencoder = {"window": 512, "width": 4, "epochs": 2, "windows_per_file": 4}
    return bosch.BoschConfig(n_boot=50, max_samples=[64], autoencoder=autoencoder, **changes)


def test_bosch_protocol_end_to_end(tmp_path):
    index = _index(32).assign(sha256=lambda f: f["file"])
    report, detectors, scored = bosch.evaluate(_config(), load=_synthetic(index), index=index)
    assert report.source.value == "BOSCH"
    bad_test = int(
        (
            (scored["protocol"] == "main")
            & (scored["partition"] == "test")
            & (scored["label"] == "bad")
        ).sum()
    )
    assert report.metrics["statement"].startswith(f"{bad_test} anomalies de test")
    retained = report.metrics["main"]["choices"]["method"]
    assert report.metrics["main"]["methods"][retained]["test"]["pr_auc"]["estimate"] > 0.9
    assert {row["méthode"].split()[0] for row in report.metrics["table"]} == {
        "rms_spc", "iforest", "mahalanobis", "autoencoder"
    }  # fmt: skip
    autoencoder = detectors["autoencoder"]
    autoencoder.save(tmp_path)
    loaded = AutoencoderDetector.load(tmp_path, _synthetic(index))
    frame = bosch.bosch_features(index.head(4), _synthetic(index))
    pd.testing.assert_frame_equal(loaded.score(frame), autoencoder.score(frame))
    bosch.plot(scored, tmp_path)
    assert (tmp_path / "bosch_pr.png").stat().st_size > 0


# ---------------------------------------------------------------- SIM


def test_sim_detector_is_fitted_without_the_truth(tmp_path):
    from forge.config import load_scenario
    from forge.ingest.config import DEFAULT_MAPPING
    from forge.ingest.pipeline import ingest
    from forge.sim.export import generate

    document = yaml.safe_load((ROOT / "configs/scenarios/test.yaml").read_text(encoding="utf-8"))
    document["control"]["sample_every_n"] = 1  # enough measured parts on a tiny scenario
    scenario = tmp_path / "test.yaml"
    scenario.write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")
    data = tmp_path / "sim"
    generate(load_scenario(scenario), data)
    ingest(data / "raw", data / "curated", DEFAULT_MAPPING)
    frame, truth, _, _ = sim.load_frame(data)
    config = sim.SimConfig(data=str(data), n_boot=50)
    _, chosen, thresholds, _ = sim.fit(frame, config)
    assert chosen in METHODS and set(thresholds) == set(METHODS)
    assert "fault" not in frame and "true_bore_dev_um" not in frame
    report, detector = sim.evaluate(config)
    assert report.source.value == "SIM" and report.metrics["chosen"] == chosen
    detector.save(tmp_path / "model")
    loaded = AnomalyDetector.load(tmp_path / "model")
    pd.testing.assert_frame_equal(loaded.score(frame), detector.score(frame))


def test_cli_refuses_an_unknown_source(tmp_path):
    config = tmp_path / "c.yaml"
    config.write_text("source: AUTRE\n", encoding="utf-8")
    assert cli.main(["train", "anomaly", "--config", str(config)]) == 2


# ---------------------------------------------------------------- real data


@pytest.mark.external
def test_real_partitions_match_the_protocol():
    index = BoschIndex.load(ROOT / "data/external/bosch_cnc")
    parts = bosch.partitions(index, 0.25, 0)
    assert (index[parts == "train"]["label"] == "good").all()
    test = index[parts == "test"]
    assert int((test["label"] == "bad").sum()) == 17
    assert sorted(test["period_start"].dt.year.unique()) == [2020, 2021]
    assert int((index[parts == "validation"]["label"] == "bad").sum()) == 53
    record = index[parts == "train"].head(1)
    features = bosch.bosch_features(record)
    assert np.isfinite(features[bosch.FEATURES].to_numpy(float)).all()
