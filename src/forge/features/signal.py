"""Generic signal features: time domain, Welch spectrum, band energies, energy.

Generic on purpose: the sampling rate and the bands are parameters, so the same
functions serve SIM (250 Hz power, 1 kHz vibration), BOSCH and NASA signals.
A missing or degraded acquisition gives NaN features plus an indicator,
never a made-up value.
"""

from collections.abc import Mapping

import numpy as np
from scipy import signal as scipy_signal
from scipy import stats

# Vibration bands for SIM, Hz. "chatter" brackets the configured ~300 Hz chatter
# frequency (± insert jitter); "rotation" holds the spindle harmonics (30-33 Hz).
SIM_VIBRATION_BANDS: dict[str, tuple[float, float]] = {
    "rotation": (10.0, 100.0),
    "mid": (100.0, 250.0),
    "chatter": (250.0, 350.0),
    "high": (350.0, 500.0),
}
TIME_FEATURES = ("mean", "std", "rms", "peak", "crest_factor", "kurtosis", "skewness")
SPECTRAL_FEATURES = ("dominant_hz", "centroid_hz")


def feature_names(
    bands: Mapping[str, tuple[float, float]] | None, spectral: bool = True
) -> list[str]:
    names = list(TIME_FEATURES)
    if spectral:
        names += list(SPECTRAL_FEATURES) + [f"band_{name}" for name in (bands or {})]
    return names


def signal_features(
    values,
    sample_rate_hz: float,
    bands: Mapping[str, tuple[float, float]] | None = None,
    spectral: bool = True,
) -> dict[str, float]:
    """Features of one channel of one cycle.

    Time domain: mean, standard deviation, RMS, peak |x|, crest factor
    (peak / RMS: impulses raise it), excess kurtosis (impacts), skewness.
    Frequency domain (Welch, Hann window, segments of up to 256 samples,
    constant detrend): dominant frequency (DC excluded), spectral centroid and
    the power in each band (integral of the PSD, unit² of the channel).
    """
    x = np.asarray(values, dtype=np.float64)
    if x.ndim != 1 or x.size < 4 or not np.isfinite(x).all():
        raise ValueError("signal 1D fini d'au moins 4 échantillons requis")
    rms = float(np.sqrt(np.mean(x**2)))
    peak = float(np.max(np.abs(x)))
    std = float(np.std(x))
    result = {
        "mean": float(np.mean(x)),
        "std": std,
        "rms": rms,
        "peak": peak,
        "crest_factor": peak / rms if rms > 0 else float("nan"),
        "kurtosis": float(stats.kurtosis(x, fisher=True)) if std > 0 else float("nan"),
        "skewness": float(stats.skew(x)) if std > 0 else float("nan"),
    }
    if spectral:
        frequencies, psd = scipy_signal.welch(
            x, fs=sample_rate_hz, nperseg=min(256, x.size), detrend="constant"
        )
        step = frequencies[1] - frequencies[0]
        above_dc = frequencies > 0
        total = psd[above_dc].sum()
        result["dominant_hz"] = float(frequencies[above_dc][np.argmax(psd[above_dc])])
        result["centroid_hz"] = (
            float((frequencies[above_dc] * psd[above_dc]).sum() / total)
            if total > 0
            else float("nan")
        )
        for name, (low, high) in (bands or {}).items():
            inside = (frequencies >= low) & (frequencies < high)
            result[f"band_{name}"] = float(psd[inside].sum() * step)
    return result


def energy_kj(power_w, sample_rate_hz: float) -> float:
    """Electrical energy of the recorded window, kJ: ∫P dt ≈ Σ P · Δt."""
    power = np.asarray(power_w, dtype=np.float64)
    return float(power.sum() / sample_rate_hz / 1000.0)


# ------------------------------------------------------------------ SIM cycle

POWER_CHANNEL, VIB_CHANNEL = "spindle_power_w", "vib_accel_g"
_POWER_NAMES = {
    "mean": "power_mean_w",
    "std": "power_std_w",
    "rms": "power_rms_w",
    "peak": "power_peak_w",
}
_VIB_UNITS = {"mean": "_g", "std": "_g", "rms": "_g", "peak": "_g"}


def _vib_name(key: str) -> str:
    return f"vib_{key}{_VIB_UNITS.get(key, '')}"


def sim_signal_feature_names() -> list[str]:
    vibration = [_vib_name(key) for key in feature_names(SIM_VIBRATION_BANDS)]
    return [
        *_POWER_NAMES.values(),
        "power_energy_kj",
        *vibration,
        "signal_missing",
        "signal_degraded",
    ]


def cycle_signal_features(
    signals: Mapping[str, tuple[np.ndarray, float]], status: str
) -> dict[str, float]:
    """SIM features of one cycle from ``{channel: (values, sample_rate_hz)}`` and its status.

    ``missing`` or ``degraded`` (frozen or saturated channel) -> every signal
    feature is NaN and the matching indicator is 1. A channel absent from an
    ``ok`` cycle leaves its features NaN too: nothing is made up.
    """
    names = sim_signal_feature_names()
    result = dict.fromkeys(names[:-2], float("nan"))
    result["signal_missing"] = float(status == "missing")
    result["signal_degraded"] = float(status == "degraded")
    if status != "ok":
        return result
    if POWER_CHANNEL in signals:
        values, rate = signals[POWER_CHANNEL]
        power = signal_features(values, rate, spectral=False)
        for key, name in _POWER_NAMES.items():
            result[name] = power[key]
        result["power_energy_kj"] = energy_kj(values, rate)
    if VIB_CHANNEL in signals:
        values, rate = signals[VIB_CHANNEL]
        for key, value in signal_features(values, rate, SIM_VIBRATION_BANDS).items():
            result[_vib_name(key)] = value
    return result
