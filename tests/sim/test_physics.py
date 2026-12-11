"""Physical behaviour: pure equations, then the same effects in simulated runs."""

import math

import numpy as np
import pandas as pd
import pytest
from scipy.stats import binomtest

from forge.sim import physics
from forge.sim.line import MIN_MEASUREMENT_DELAY_MIN, LineSimulator, run

from .helpers import scenario_with


def _frames(result):
    cycles = pd.DataFrame([o.cycle for o in result.outputs])
    truth = pd.DataFrame([o.truth for o in result.outputs])
    return cycles.merge(truth, on="cycle_id")


@pytest.fixture(scope="module")
def long_run():
    """Two full shifts on two machines: enough parts for several insert changes."""
    scenario = scenario_with(
        "test",
        **{
            "calendar.shifts": [
                {"name": "matin", "start": "06:00", "end": "14:00"},
                {"name": "apres-midi", "start": "14:00", "end": "22:00"},
            ],
            "calendar.pauses": [{"start": "10:00", "end": "10:20"}],
            "calendar.days": 4,
        },
    )
    return scenario, run(scenario)


# ------------------------------------------------------------------ pure equations


def test_wear_increment_positive_and_accelerating():
    lim = 0.3
    early = physics.wear_increment_mm(0.05, 100, 0.00075, 1.0, lim)
    late = physics.wear_increment_mm(0.29, 100, 0.00075, 1.0, lim)
    assert 0 < early < late
    assert late < 2 * early  # acceleration capped: finite, about x1.5
    assert physics.wear_increment_mm(0.0, 0, 0.00075, 1.0, lim) > early  # break-in


def test_harder_material_wears_faster():
    assert physics.wear_rate_factor(62, 60, 0.05) == pytest.approx(1.05**2)
    assert physics.wear_rate_factor(58, 60, 0.05) < 1


def test_bore_decreases_with_wear_at_constant_offset():
    common = dict(
        setpoint_offset_um=0.0,
        insert_offset_um=0.0,
        bore_um_per_mm=-20.0,
        thermal_um=0.0,
        hrc=60.0,
        hrc_mean=60.0,
        chipped=False,
        noise_um=0.0,
    )
    values = [physics.bore_dev_um(vb_mm=vb, **common) for vb in (0.0, 0.1, 0.2, 0.3)]
    assert values == sorted(values, reverse=True)
    assert values[-1] == pytest.approx(-6.0)


def test_thermal_rises_while_running_and_decays_while_stopped():
    warm = physics.thermal_update_um(0.0, 5.0, 30 * 60, 30.0)
    assert warm == pytest.approx(5.0 * (1 - math.exp(-1)))
    cooled = physics.thermal_update_um(warm, 0.0, 60 * 60, 60.0)
    assert 0 < cooled < warm


def test_chatter_needs_wear_times_hardness():
    assert physics.chatter_severity(0.20, 60.0, 0.25, 62.5) == 0.0
    assert physics.chatter_severity(0.45, 60.0, 0.25, 62.5) > 0.0
    assert physics.chatter_severity(0.15, 66.0, 0.25, 62.5) == 0.0  # fresh insert, hard lot
    assert physics.chatter_severity(0.26, 66.0, 0.25, 62.5) > 0.0


def _peak_hz(values: np.ndarray, rate_hz: float) -> float:
    spectrum = np.abs(np.fft.rfft(values - values.mean()))
    frequencies = np.fft.rfftfreq(values.size, 1 / rate_hz)
    band = frequencies > 100  # above spindle rotation harmonics
    return float(frequencies[band][np.argmax(spectrum[band])])


def test_vibration_spectrum_peaks_at_chatter_frequency():
    noise = np.random.default_rng(0).standard_normal(512)
    trace = physics.vibration_signal(0.3, 0.3, 2000, 1000, 1.0, 300.0, 0.0, False, False, noise)
    assert abs(_peak_hz(trace, 1000) - 300.0) <= 3.0


def test_quantize_saturates_and_round_trips():
    counts = physics.quantize(np.array([0.0, 1.0, 1e9, -1e9]), 16.0)
    assert counts.dtype == np.int16
    assert counts[2] == physics.ADC_MAX and counts[3] == -physics.ADC_MAX
    back = physics.dequantize(counts, 16.0)
    assert back.dtype == np.float32
    assert abs(back[1] - 1.0) <= 16.0 / physics.ADC_MAX


# ------------------------------------------------------------------ simulated runs


def test_vb_grows_between_insert_changes(long_run):
    _, result = long_run
    frame = _frames(result)
    assert frame["tool_id"].nunique() >= 4  # several insert changes
    for _, group in frame.groupby("tool_id"):
        assert (group["vb_mm"].diff().dropna() > 0).all()


def test_bore_falls_with_wear_at_constant_offset(long_run):
    _, result = long_run
    frame = _frames(result)
    # Remove the known terms except wear, then regress on VB within constant settings.
    frame["residual"] = (
        frame["true_bore_dev_um"] - frame["setpoint_offset_um"] - frame["thermal_um"]
    )
    frame["residual"] -= frame["insert_offset_um"]
    clean = frame[frame["fault"] == "none"]
    slope = np.polyfit(clean["vb_mm"], clean["residual"], 1)[0]
    assert slope == pytest.approx(-20.0, abs=3.0)


def test_thermal_positive_after_start_and_decays_during_pause(long_run):
    scenario, result = long_run
    frame = _frames(result).sort_values("start_ts")
    zone = scenario.calendar.timezone
    for _, group in frame.groupby("machine_id"):
        local = group["start_ts"].dt.tz_convert(zone)
        for _, day in group.groupby(local.dt.date):
            local_day = day["start_ts"].dt.tz_convert(zone)
            morning = day[local_day.dt.hour < 10]
            assert morning["thermal_um"].iloc[0] < 0.2  # cold start
            assert morning["thermal_um"].is_monotonic_increasing
            assert morning["thermal_um"].iloc[-1] > 3.0
            before = day[local_day.dt.time < pd.Timestamp("10:00").time()]["thermal_um"].iloc[-1]
            after = day[local_day.dt.time >= pd.Timestamp("10:20").time()]["thermal_um"].iloc[0]
            assert after < before


def test_forced_chatter_shows_in_recorded_spectrum():
    scenario = scenario_with(
        "test",
        faults=[{"type": "chatter", "machine_id": "M1", "start_day": 0, "intensity": 1.0}],
    )
    result = run(scenario)
    outputs = [
        o for o in result.outputs if o.machine_id == "M1" and o.cycle["signal_status"] == "ok"
    ]
    assert outputs
    peaks = [_peak_hz(o.signals["vib_accel_g"], 1000.0) for o in outputs[:30]]
    assert np.median(np.abs(np.array(peaks) - scenario.physics.chatter.frequency_hz)) < 15
    assert all("chatter" in o.truth["fault"] for o in outputs)


def test_measured_fraction_is_one_in_n_and_after_delay(long_run):
    scenario, result = long_run
    measurements = [m for o in result.outputs for m in o.measurements] + result.late_measurements
    cycles = len(result.outputs)
    n = scenario.control.sample_every_n
    test = binomtest(len(measurements), cycles, 1 / n)
    low, high = test.proportion_ci(confidence_level=0.999)
    assert low <= 1 / n <= high
    end = {o.cycle["cycle_id"]: o.cycle["end_ts"] for o in result.outputs}
    minimum = pd.Timedelta(minutes=MIN_MEASUREMENT_DELAY_MIN)
    assert all(m["measured_ts"] >= end[m["cycle_id"]] + minimum for m in measurements)


def test_measurements_delivered_only_once_available(long_run):
    _, result = long_run
    for output in result.outputs:
        for measurement in output.measurements:
            assert measurement["measured_ts"] <= output.cycle["end_ts"]
        for event in output.events:
            assert event["ts"] <= output.cycle["end_ts"]


def test_hardness_shift_raises_true_hardness_seen_in_certificate():
    base = run(scenario_with("test"))
    shifted = run(
        scenario_with(
            "test",
            faults=[
                {"type": "hardness_shift", "machine_id": "M2", "start_day": 0, "intensity": 3.0}
            ],
        )
    )

    def cert(result, machine):
        return np.mean(
            [o.cycle["material_hrc_cert"] for o in result.outputs if o.machine_id == machine]
        )

    assert cert(shifted, "M2") - cert(base, "M2") == pytest.approx(3.0, abs=0.05)
    assert cert(shifted, "M1") == cert(base, "M1")


def test_sensor_dropout_gives_missing_status_and_no_signal():
    scenario = scenario_with(
        "test",
        faults=[
            {
                "type": "sensor_dropout",
                "machine_id": "M1",
                "start_day": 1,
                "end_day": 2,
                "intensity": 1.0,
            }
        ],
    )
    simulator = LineSimulator(scenario)
    result = run(scenario)
    for output in result.outputs:
        day = simulator.local_day_index(int(output.cycle["start_ts"].value // 1_000_000))
        if output.machine_id == "M1" and day == 1:
            assert output.cycle["signal_status"] == "missing" and output.signals == {}
        elif output.cycle["signal_status"] == "ok":
            assert set(output.signals) == {"spindle_power_w", "vib_accel_g"}
