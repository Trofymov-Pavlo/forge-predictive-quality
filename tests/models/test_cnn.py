"""CNN on the real SIM input path and small deterministic synthetic batches."""

import numpy as np
import pandas as pd
import pytest
import torch
import yaml

from forge import cli
from forge.config import load_scenario
from forge.evaluation.reports import read_report
from forge.features.metadata import CONTEXT, FEATURE_GROUPS
from forge.features.signal import POWER_CHANNEL, VIB_CHANNEL
from forge.ingest.pipeline import ingest
from forge.models.cnn import PREDICTIONS, CNNConfig, CNNQualityModel
from forge.sim.export import generate

from .helpers import ROOT
from .test_tabular import QUALITY, SMALL_GRID


@pytest.fixture(autouse=True)
def single_cpu_thread():
    previous = torch.get_num_threads()
    torch.set_num_threads(1)
    yield
    torch.set_num_threads(previous)


def _cycles(seed, count=24):
    rng = np.random.default_rng(seed)
    point = rng.normal(0.0, 6.0, count)
    frame = pd.DataFrame(0.0, index=range(count), columns=FEATURE_GROUPS[CONTEXT])
    frame["cycle_id"] = [f"{seed}-{i}" for i in range(count)]
    frame["signals"] = [
        {
            POWER_CHANNEL: (rng.normal(100 + p, 1, 250), 250),
            VIB_CHANNEL: (rng.normal(0, 1, 512), 1000),
        }
        for p in point
    ]
    frame["signal_status"] = "ok"
    frame["bore_dev_um"] = point
    frame["roundness_um"] = 2.0
    frame["ra_um"] = 0.5
    frame.loc[0, "ambient_temp_c"] = np.nan
    return frame


def test_reproducibility_serialization_and_batch_parity(tmp_path):
    train, validation, test = (_cycles(seed) for seed in range(3))
    config = CNNConfig(epochs=3, channels=4, batch_size=8, seed=7)
    model = CNNQualityModel(QUALITY, config).fit(train, validation)
    replicate = CNNQualityModel(QUALITY, config).fit(train, validation)
    expected = model.predict(test)
    pd.testing.assert_frame_equal(replicate.predict(test), expected, check_exact=True)
    assert replicate.history == model.history
    model.save(tmp_path)
    restored = CNNQualityModel.load(tmp_path)
    pd.testing.assert_frame_equal(restored.predict(test), expected, check_exact=True)

    streamed = pd.concat(restored.predict(test.iloc[[i]]) for i in range(len(test)))
    pd.testing.assert_frame_equal(streamed, expected, atol=1e-5, rtol=0.0)
    assert expected.columns.tolist() == ["cycle_id", *PREDICTIONS]
    assert expected["p_nonconforming"].between(0, 1).all()
    assert model.predict(test.iloc[:0]).empty


def test_normalization_and_predictor_ignore_unmeasured_and_leaked_inputs():
    train, validation, test = (_cycles(seed) for seed in range(3))
    config = CNNConfig(epochs=2, channels=4)
    model = CNNQualityModel(QUALITY, config).fit(train, validation)
    unmeasured = _cycles(3).assign(bore_dev_um=np.nan, ambient_temp_c=1e6)
    augmented = CNNQualityModel(QUALITY, config).fit(pd.concat([train, unmeasured]), validation)
    assert augmented.signal_stats == model.signal_stats
    assert augmented.context_stats == model.context_stats
    assert augmented.history == model.history

    altered_validation = validation.assign(ambient_temp_c=1e6)
    other_validation = CNNQualityModel(QUALITY, config).fit(train, altered_validation)
    assert other_validation.context_stats == model.context_stats
    contaminated = test.assign(
        true_bore_dev_um=1e6, vb_mm=1e6, bore_dev_um=1e6, last_meas_bore_um_1=1e6
    )
    pd.testing.assert_frame_equal(
        model.predict(contaminated), model.predict(test), check_exact=True
    )


@pytest.mark.parametrize("signal_only", [False, True])
def test_bad_acquisitions_are_masked_and_partial_cycles_are_valid(signal_only):
    train, validation, test = (_cycles(seed) for seed in range(3))
    model = CNNQualityModel(QUALITY, CNNConfig(epochs=2, channels=4, signal_only=signal_only)).fit(
        train, validation
    )
    degraded = test.assign(signal_status="degraded")
    missing = test.assign(signal_status="missing", signals=[{} for _ in range(len(test))])
    no_vibration = test.assign(signals=[{POWER_CHANNEL: d[POWER_CHANNEL]} for d in test["signals"]])
    assert np.isfinite(model.predict(no_vibration)[list(PREDICTIONS)]).all().all()
    pd.testing.assert_frame_equal(model.predict(degraded), model.predict(missing), check_exact=True)
    if signal_only:
        pd.testing.assert_frame_equal(
            model.predict(test[["cycle_id", "signal_status", "signals"]]),
            model.predict(test),
            check_exact=True,
        )
    else:
        invalid = test.assign(signals=[{POWER_CHANNEL: (np.zeros(125), 125)}] * len(test))
        with pytest.raises(ValueError, match=r"spindle_power_w.*250 échantillons finis à 250 Hz"):
            model.predict(invalid)


def test_train_cli_on_small_sim_scenario(tmp_path):
    sim = tmp_path / "test"
    generate(load_scenario(ROOT / "configs/scenarios/test.yaml"), sim)
    ingest(sim / "raw", sim / "curated")
    ref = tmp_path / "reference.yaml"
    ref.write_text(yaml.safe_dump({"data": str(sim), "grid": SMALL_GRID}))
    config = tmp_path / "cnn.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "data": str(sim),
                "tabular_config": str(ref),
                "model": {"epochs": 2, "channels": 4},
                "seeds": [11, 12],
                "n_boot": 10,
                "latency_cycles": 4,
            }
        )
    )
    output = tmp_path / "reports" / "cnn.json"
    assert cli.main(["train", "cnn", "--config", str(config), "--out", str(output)]) == 0
    report = read_report(output)
    assert report.source == "SIM"
    assert report.seed == 11
    assert len(report.config["data_hashes"]["signals"]) == 64
    assert {"wear_trend", "tabular (retenu)", "CNN + contexte", "CNN signaux seuls"} <= {
        row["modèle"] for row in report.metrics["table"]
    }
    assert len(report.metrics["seed_table"]) == 4
    assert report.metrics["latency"]["cycles"] == 4
    model = CNNQualityModel.load(tmp_path / "models" / "cnn")
    assert model.config.seed == 11
    assert model.label_counts["train"]["n"] > 0
