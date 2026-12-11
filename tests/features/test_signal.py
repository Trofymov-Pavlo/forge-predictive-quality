"""Analytic checks of the generic signal features."""

import numpy as np
import pytest

from forge.features.signal import (
    SIM_VIBRATION_BANDS,
    cycle_signal_features,
    energy_kj,
    signal_features,
    sim_signal_feature_names,
)

RATE = 1000.0
T = np.arange(1024) / RATE


@pytest.mark.parametrize("amplitude,frequency", [(1.0, 50.0), (0.3, 300.0), (2.5, 125.0)])
def test_sine_rms_peak_and_dominant_frequency(amplitude, frequency):
    x = amplitude * np.sin(2 * np.pi * frequency * T)
    features = signal_features(x, RATE, SIM_VIBRATION_BANDS)
    assert features["rms"] == pytest.approx(amplitude / np.sqrt(2), rel=1e-3)
    # Samples may miss the crest (300 Hz at 1 kHz): crest factor at most √2.
    assert 1.3 <= features["crest_factor"] <= np.sqrt(2) * 1.01  # non-integer periods: ±0.1 % RMS
    assert features["kurtosis"] == pytest.approx(-1.5, abs=0.01)  # sine: excess kurtosis -1.5
    assert abs(features["dominant_hz"] - frequency) <= RATE / 256
    band = next(n for n, (lo, hi) in SIM_VIBRATION_BANDS.items() if lo <= frequency < hi)
    # Parseval: the band holding the tone carries its power A²/2.
    assert features[f"band_{band}"] == pytest.approx(amplitude**2 / 2, rel=0.05)
    others = sum(features[f"band_{n}"] for n in SIM_VIBRATION_BANDS if n != band)
    assert others < 0.01 * amplitude**2


def test_impulses_have_high_crest_factor_and_kurtosis():
    rng = np.random.default_rng(0)
    noise = rng.normal(0, 0.05, 1024)
    impulses = noise.copy()
    impulses[::128] += 2.0
    calm, shocked = signal_features(noise, RATE), signal_features(impulses, RATE)
    assert calm["crest_factor"] < 4.5 and abs(calm["kurtosis"]) < 0.5
    assert shocked["crest_factor"] > 5 and shocked["kurtosis"] > 20


def test_energy_of_constant_power():
    assert energy_kj(np.full(250, 1500.0), 250.0) == pytest.approx(1.5)  # 1.5 kW for 1 s


def test_invalid_signals_are_refused():
    for bad in ([1.0, 2.0], [[1.0, 2.0, 3.0, 4.0]], [0.0, np.nan, 1.0, 2.0, 3.0]):
        with pytest.raises(ValueError):
            signal_features(bad, RATE)


@pytest.mark.parametrize("status", ["missing", "degraded"])
def test_missing_or_degraded_signal_gives_nan_and_indicator(status):
    signals = {"vib_accel_g": (np.sin(T), RATE), "spindle_power_w": (np.full(250, 1500.0), 250.0)}
    features = cycle_signal_features(signals, status)
    assert list(features) == sim_signal_feature_names()
    assert features[f"signal_{status}"] == 1.0
    assert all(np.isnan(v) for k, v in features.items() if not k.startswith("signal_"))


def test_ok_cycle_without_a_channel_makes_nothing_up():
    features = cycle_signal_features({"spindle_power_w": (np.full(250, 1500.0), 250.0)}, "ok")
    assert features["power_energy_kj"] == pytest.approx(1.5)
    assert np.isnan(features["vib_rms_g"]) and features["signal_missing"] == 0.0
