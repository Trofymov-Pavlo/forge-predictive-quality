"""Statistical process control on measured deviations: Shewhart, EWMA, CUSUM.

Phase I (``phase_one``) estimates the centre and the short-term sigma on the
train partition only (moving range / d2, robust to slow drifts). Phase II
charts are updated one value at a time (``update``), so the same objects serve
the batch evaluation, the drift monitor (C14) and the SPC policy (C16).
After an alarm the operator is assumed to act: EWMA and CUSUM restart from the
centre (``reset``), as in the usual practice.
"""

from dataclasses import asdict, dataclass, field

import numpy as np

D2_MOVING_RANGE = 1.128  # E[|X_t - X_{t-1}|] / sigma for normal data, n = 2


@dataclass(frozen=True)
class PhaseOne:
    mean: float
    sigma: float
    n: int


def phase_one(values) -> PhaseOne:
    """Centre and sigma from in-control (train) values: mean and MR-bar / d2."""
    x = np.asarray(values, dtype=np.float64)
    x = x[np.isfinite(x)]
    if x.size < 3:
        raise ValueError("phase I : au moins 3 valeurs requises")
    sigma = float(np.mean(np.abs(np.diff(x))) / D2_MOVING_RANGE)
    if sigma <= 0:
        raise ValueError("phase I : dispersion nulle")
    return PhaseOne(float(np.mean(x)), sigma, int(x.size))


@dataclass
class _Chart:
    mean: float
    sigma: float

    def update(self, value: float) -> dict:
        raise NotImplementedError

    def reset(self):
        pass

    def params(self) -> dict:
        return {k: v for k, v in asdict(self).items() if not k.startswith("_")}

    def run(self, values, reset_on_alarm: bool = True) -> tuple[np.ndarray, np.ndarray]:
        """Statistic and alarm flag for each value, in order."""
        statistics, alarms = [], []
        for value in values:
            out = self.update(float(value))
            statistics.append(out["statistic"])
            alarms.append(out["alarm"])
            if out["alarm"] and reset_on_alarm:
                self.reset()
        return np.asarray(statistics), np.asarray(alarms, dtype=bool)


@dataclass
class Shewhart(_Chart):
    """Individuals chart: alarm when |x - mean| > k sigma."""

    k: float = 3.0

    def update(self, value: float) -> dict:
        z = (value - self.mean) / self.sigma
        return {"statistic": z, "alarm": bool(abs(z) > self.k)}


@dataclass
class EWMAChart(_Chart):
    """z_t = lam x_t + (1 - lam) z_{t-1}, z_0 = mean; exact time-varying limits.

    Limits: mean ± L sigma sqrt(lam / (2 - lam) (1 - (1 - lam)^(2 t))).
    The statistic returned is the standardised (z_t - mean) / half-width * L.
    """

    lam: float = 0.2
    L: float = 3.0
    _z: float = field(default=float("nan"), repr=False)
    _t: int = field(default=0, repr=False)

    def __post_init__(self):
        if not 0 < self.lam <= 1:
            raise ValueError("lam doit être dans ]0, 1]")
        self.reset()

    def reset(self):
        self._z, self._t = self.mean, 0

    def update(self, value: float) -> dict:
        self._t += 1
        self._z = self.lam * value + (1 - self.lam) * self._z
        width = self.sigma * np.sqrt(
            self.lam / (2 - self.lam) * (1 - (1 - self.lam) ** (2 * self._t))
        )
        return {
            "statistic": float(self._z),
            "lower": self.mean - self.L * width,
            "upper": self.mean + self.L * width,
            "alarm": bool(abs(self._z - self.mean) > self.L * width),
        }


@dataclass
class CUSUMChart(_Chart):
    """Tabular CUSUM: C+ = max(0, x - (mean + k sigma) + C+), C- symmetric; alarm above h sigma."""

    k: float = 0.5
    h: float = 5.0
    _high: float = field(default=0.0, repr=False)
    _low: float = field(default=0.0, repr=False)

    def reset(self):
        self._high = self._low = 0.0

    def update(self, value: float) -> dict:
        self._high = max(0.0, value - (self.mean + self.k * self.sigma) + self._high)
        self._low = max(0.0, (self.mean - self.k * self.sigma) - value + self._low)
        limit = self.h * self.sigma
        return {
            "statistic": max(self._high, self._low),
            "high": self._high,
            "low": self._low,
            "alarm": bool(self._high > limit or self._low > limit),
        }


CHARTS = {"shewhart": Shewhart, "ewma": EWMAChart, "cusum": CUSUMChart}
# Limit multiplier tuned on validation (the other parameter keeps its textbook value).
LIMIT_PARAMETER = {"shewhart": "k", "ewma": "L", "cusum": "h"}
LIMIT_GRID = {
    "shewhart": tuple(np.round(np.arange(2.0, 8.01, 0.25), 2)),
    "ewma": tuple(np.round(np.arange(2.0, 8.01, 0.25), 2)),
    "cusum": tuple(np.round(np.arange(2.0, 20.01, 0.5), 2)),
}


def make_chart(kind: str, phase: PhaseOne, limit: float) -> _Chart:
    return CHARTS[kind](mean=phase.mean, sigma=phase.sigma, **{LIMIT_PARAMETER[kind]: limit})
