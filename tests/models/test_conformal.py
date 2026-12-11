"""Conformal intervals: quantile rule, guarantees, ACI, states, end-to-end report."""

import math

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from forge import cli
from forge.config import load_scenario
from forge.evaluation.reports import read_report, report_table
from forge.ingest.pipeline import ingest
from forge.models.conformal import (
    AdaptiveConformal,
    ConformalWrapper,
    conformal_quantile,
    conformity_state,
    replay_adaptive,
)
from forge.sim.export import generate

from .helpers import ROOT


class FakePredictor:
    """Point prediction = column ``x``; quantiles ± 1.645 x column ``sigma`` around it."""

    quantiles = (0.05, 0.5, 0.95)

    def predict(self, frame):
        return pd.DataFrame({"cycle_id": frame["cycle_id"], "pred_bore_dev_um": frame["x"]})

    def predict_quantiles(self, frame):
        spread = 1.645 * frame["sigma"]
        return pd.DataFrame(
            {
                "cycle_id": frame["cycle_id"],
                "q05_um": frame["x"] - spread,
                "q50_um": frame["x"],
                "q95_um": frame["x"] + spread,
            }
        )


def _frame(n, sigmas=(1.0,), seed=0, prefix="c"):
    rng = np.random.default_rng(seed)
    machines = np.array([f"M{i + 1}" for i in range(len(sigmas))])[np.arange(n) % len(sigmas)]
    sigma = np.array(sigmas)[np.arange(n) % len(sigmas)]
    x = rng.normal(0, 2, n)
    return pd.DataFrame(
        {
            "cycle_id": [f"{prefix}-{i:06d}" for i in range(n)],
            "machine_id": machines,
            "x": x,
            "sigma": sigma,
            "bore_dev_um": x + rng.normal(0, 1, n) * sigma,
        }
    )


def test_conformal_quantile_rank_rule():
    scores = np.arange(1.0, 10.0)  # n = 9
    assert conformal_quantile(scores, 0.1) == 9.0  # ceil(10 x 0.9) = 9
    assert conformal_quantile(scores, 0.2) == 8.0  # ceil(10 x 0.8) = 8
    assert conformal_quantile(scores[::-1], 0.5) == 5.0  # order does not matter
    assert conformal_quantile(scores[:4], 0.1) == math.inf  # ceil(5 x 0.9) = 5 > 4
    assert conformal_quantile(scores, 1.5) == 1.0  # rank clipped to the first score
    with pytest.raises(ValueError):
        conformal_quantile([], 0.1)


def test_split_coverage_is_nominal_on_exchangeable_data():
    # n = 99 calibration scores: the guarantee is exactly 90/100, one test point per trial.
    rng = np.random.default_rng(1)
    trials, n = 20000, 99
    calibration = np.sort(np.abs(rng.normal(size=(trials, n))), axis=1)
    test = np.abs(rng.normal(size=trials))
    assert conformal_quantile(calibration[0], 0.1) == calibration[0, 89]
    covered = int((test <= calibration[:, 89]).sum())
    assert stats.binomtest(covered, trials, 0.9).pvalue > 0.001


def test_states_from_interval_and_tolerance():
    lo = np.array([-3.0, -9.0, 7.0, 9.0, -20.0, -np.inf])
    hi = np.array([3.0, -7.0, 9.0, 12.0, -9.0, np.inf])
    assert conformity_state(lo, hi, 8.0).tolist() == [
        "conforme_sur",
        "incertain",  # straddles -8
        "incertain",  # straddles +8
        "non_conforme_probable",  # entirely above +8
        "non_conforme_probable",  # entirely below -8
        "incertain",  # unbounded
    ]


@pytest.mark.parametrize("method", ["split", "mondrian", "cqr"])
def test_intervals_have_the_requested_coverage_and_columns(method):
    calibration = _frame(900, (1.0, 3.0), seed=1)
    new = _frame(4000, (1.0, 3.0), seed=2, prefix="n")
    wrapper = ConformalWrapper(FakePredictor(), method, coverage=0.9).calibrate(calibration)
    result = wrapper.predict_interval(new)
    assert list(result.columns) == ["cycle_id", "lo_um", "hi_um", "state"]
    assert result["cycle_id"].tolist() == new["cycle_id"].tolist()
    covered = (result["lo_um"] <= new["bore_dev_um"]) & (new["bore_dev_um"] <= result["hi_um"])
    assert abs(covered.mean() - 0.9) < 0.03
    if method != "split":  # machine-aware methods hold on each machine
        for machine in ("M1", "M2"):
            assert abs(covered[new["machine_id"] == machine].mean() - 0.9) < 0.05
    else:  # one residual quantile for two noise levels: the noisy machine is under-covered
        assert covered[new["machine_id"] == "M2"].mean() < 0.85


def test_mondrian_falls_back_to_the_global_quantile_for_small_groups():
    calibration = pd.concat(
        [_frame(300, (1.0,), 1), _frame(10, (1.0,), 2, "z").assign(machine_id="M9")]
    )
    wrapper = ConformalWrapper(FakePredictor(), "mondrian", min_group_size=30).calibrate(
        calibration
    )
    assert "M9" not in wrapper.group_quantiles and wrapper.group_sizes["M9"] == 10
    new = _frame(5).assign(machine_id="M9")
    width = wrapper.predict_interval(new).eval("hi_um - lo_um")
    assert np.allclose(width, 2 * wrapper.quantile)


def test_cqr_needs_the_quantiles_of_the_requested_coverage():
    wrapper = ConformalWrapper(FakePredictor(), "cqr", coverage=0.8)
    with pytest.raises(ValueError, match="quantiles"):
        wrapper.calibrate(_frame(200))


def test_calibration_never_uses_another_partition_nor_labels_of_new_parts():
    calibration = _frame(300, seed=1)
    with pytest.raises(ValueError, match="calibration"):
        ConformalWrapper(FakePredictor()).calibrate(calibration.assign(partition="test"))
    with pytest.raises(ValueError, match="trop peu"):
        ConformalWrapper(FakePredictor()).calibrate(calibration.head(5))
    wrapper = ConformalWrapper(FakePredictor()).calibrate(
        calibration.assign(partition="calibration")
    )
    new = _frame(50, seed=3, prefix="n")
    poisoned = new.assign(bore_dev_um=1e6)  # measured values of new parts are never read
    pd.testing.assert_frame_equal(wrapper.predict_interval(new), wrapper.predict_interval(poisoned))


def test_unmeasured_rows_do_not_calibrate():
    calibration = _frame(300, seed=1)
    extra = _frame(100, seed=4, prefix="u").assign(bore_dev_um=np.nan)
    a = ConformalWrapper(FakePredictor()).calibrate(calibration)
    b = ConformalWrapper(FakePredictor()).calibrate(pd.concat([calibration, extra]))
    assert a.quantile == b.quantile


@pytest.mark.parametrize("method", ["split", "mondrian", "cqr"])
def test_save_load_gives_identical_intervals(method, tmp_path):
    wrapper = ConformalWrapper(FakePredictor(), method).calibrate(_frame(400, (1.0, 2.0), 1))
    loaded = ConformalWrapper.load(wrapper.save(tmp_path).parent, FakePredictor())
    new = _frame(100, (1.0, 2.0), 2, "n")
    pd.testing.assert_frame_equal(
        wrapper.predict_interval(new), loaded.predict_interval(new), check_exact=True
    )


def _naive_aci(scores, alpha, gamma, y):
    """Reference implementation of ACI with immediate feedback, point prediction 0."""
    ordered, a, errors = np.sort(scores), alpha, []
    for value in y:
        rank = math.ceil(round((len(ordered) + 1) * (1 - a), 9))
        q = math.inf if rank > len(ordered) else ordered[max(rank, 1) - 1]
        error = float(abs(value) > q)
        errors.append(error)
        a = a + gamma * (alpha - error)
    return np.array(errors), a


def test_aci_matches_the_reference_and_keeps_the_long_run_error_rate_under_a_shift():
    rng = np.random.default_rng(5)
    scores = np.abs(rng.normal(size=500))
    horizon, gamma, alpha = 3000, 0.01, 0.1
    y = np.r_[rng.normal(size=1000), 3.0 * rng.normal(size=horizon - 1000)]  # noise triples
    expected, expected_alpha = _naive_aci(scores, alpha, gamma, y)

    aci, errors = AdaptiveConformal(scores, alpha, gamma), []
    for value in y:
        interval = aci.interval(0.0)
        errors.append(float(not interval[0] <= value <= interval[1]))
        aci.update(value, interval)
    assert np.array_equal(errors, expected) and aci.current_alpha() == expected_alpha
    # Gibbs and Candes: |mean error - alpha| <= (max(alpha_1, 1 - alpha_1) + gamma) / (gamma T)
    assert abs(np.mean(errors) - alpha) <= (0.9 + gamma) / (gamma * horizon)
    static = np.abs(y[1000:]) <= conformal_quantile(scores, alpha)
    assert static.mean() < 0.5  # the static interval loses its coverage after the shift
    assert 1 - np.mean(errors[1000:]) > 0.8  # ACI keeps most of it


def test_replay_uses_a_measurement_only_after_it_arrives():
    ts = pd.Timestamp("2026-03-02T05:00:00Z")
    minutes = pd.to_timedelta
    frame = pd.DataFrame(
        {
            "machine_id": "M1",
            "end_ts": [ts, ts + minutes(1, "min"), ts + minutes(30, "min")],
            "measured_ts": [ts + minutes(10, "min"), pd.NaT, pd.NaT],
            "bore_dev_um": [100.0, np.nan, np.nan],  # the first part misses its interval
        }
    )
    scores = np.arange(1.0, 10.0)
    lo, hi, aci = replay_adaptive(frame, np.zeros(3), scores, alpha=0.1, gamma=0.05)
    assert (lo[0], hi[0]) == (-9.0, 9.0) and (lo[1], hi[1]) == (-9.0, 9.0)  # not yet arrived
    assert lo[2] == -math.inf and hi[2] == math.inf  # alpha_t = 0.055 after the miss
    assert aci.current_alpha("M1") == pytest.approx(0.1 + 0.05 * (0.1 - 1.0))
    early = frame.assign(measured_ts=[ts - minutes(1, "min"), pd.NaT, pd.NaT])
    with pytest.raises(ValueError, match="avant la fin"):
        replay_adaptive(early, np.zeros(3), scores, 0.1, 0.05)


@pytest.fixture(scope="module")
def small_pipeline(tmp_path_factory):
    root = tmp_path_factory.mktemp("conformal")
    sim = root / "test"
    generate(load_scenario(ROOT / "configs/scenarios/test.yaml"), sim)
    ingest(sim / "raw", sim / "curated", ROOT / "configs/ingest/machines.yaml")
    config = root / "tabular.yaml"
    config.write_text(
        (ROOT / "configs/train/tabular.yaml")
        .read_text(encoding="utf-8")
        .replace("n_boot: 1000", "n_boot: 30")
        .replace("[0.05, 0.5, 0.95]", "[0.1, 0.5, 0.9]"),
        encoding="utf-8",
    )
    base = root / "reports" / "tabular_test.json"
    command = ["train", "tabular", "--config", str(config), "--data", str(sim), "--out", str(base)]
    assert cli.main(command) == 0
    return root, sim, base


def _conformal(root, base, name="conformal_test", *extra):
    out = root / "reports" / f"{name}.json"
    command = ["train", "conformal", "--base", str(base), "--out", str(out), "--n-boot", "30"]
    return cli.main([*command, "--coverage", "0.8", *extra]), out


def test_report_end_to_end(small_pipeline):
    root, _, base = small_pipeline
    code, out = _conformal(root, base, "conformal_test", "--figures", str(root / "figures"))
    assert code == 0
    report = read_report(out)
    metrics = report.metrics
    assert report.source.value == "SIM" and report.limitations
    assert report.data_sha256 == read_report(base).data_sha256
    methods = [row["méthode"] for row in metrics["table"]]
    assert methods == ["split", "mondrian", "cqr", "aci (γ=0.01)"]
    for row in metrics["table"]:
        assert 0.0 <= row["couverture mesurées"] <= 1.0 and row["largeur moyenne (µm)"] > 0
    assert {row["groupe"] for row in metrics["drift_table"]} == {"avant dérive"}  # no drift here
    assert {row["groupe"] for row in metrics["machine_drift_table"]} == {"avant dérive"}
    assert {row["état"] for row in metrics["states_table"]} == {
        "conforme_sur",
        "incertain",
        "non_conforme_probable",
    }
    assert {row["rôle"] for row in metrics["gamma_table"]} == {"a priori (résultat)", "sensibilité"}
    assert "| méthode |" in report_table(report)
    assert (root / "models" / "conformal_test" / "split" / "conformal.json").is_file()
    assert (root / "figures" / "coverage_test.png").stat().st_size > 0


def test_calibration_quantile_ignores_test_labels(small_pipeline):
    from forge.models.baselines import _labelled, _load_inputs

    _, sim, _ = small_pipeline
    manifest, features, measurements, *_ = _load_inputs(sim)
    frame = _labelled(features, measurements, manifest["config"]["quality"])
    frame = frame.assign(x=0.0, sigma=1.0)
    assert (frame["partition"] == "test").any() and (frame["partition"] == "calibration").any()
    moved = frame.assign(
        bore_dev_um=np.where(frame["partition"] == "test", 1e3, frame["bore_dev_um"])
    )
    quantiles = []
    for data in (frame, moved):
        wrapper = ConformalWrapper(FakePredictor(), "split", 0.8)
        quantiles.append(wrapper.calibrate(data[data["partition"] == "calibration"]).quantile)
    assert quantiles[0] == quantiles[1]


def test_stale_base_report_is_refused(small_pipeline, tmp_path):
    root, sim, base = small_pipeline
    stale = tmp_path / "reports" / "tabular_test.json"
    stale.parent.mkdir()
    document = read_report(base).model_copy(update={"data_sha256": "0" * 64})
    document.write(stale)
    out = tmp_path / "reports" / "conformal.json"
    command = ["train", "conformal", "--base", str(stale), "--out", str(out)]
    assert cli.main([*command, "--model-dir", str(root / "models" / "tabular_test")]) == 2
    assert not out.exists()
