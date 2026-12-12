"""Drift of the data and of the model, per machine (card C14). Source: SIM.

One ``DriftMonitor`` serves the batch evaluation and the real-time service: it is
updated message by message, ``update(cycle_features, prediction)`` when a cycle
ends and ``update_measurement(cycle_id, machine_id, bore_dev_um)`` when its
measurement becomes available, and returns the machine's ``DriftStatus``.

Indicators (see ``state.py`` for how they combine):

* PSI and KS per monitored variable, and PSI of the predictions, on a sliding
  window against the train reference of the same machine;
* multivariate drift: AUC of a classifier that tells the window from the reference;
* residual EWMA and CUSUM (the charts of C09) and the rolling coverage of a
  conformal interval (the quantile rule of C12), as measurements arrive;
* rate of cycles with a missing or degraded signal.

Thresholds are never set by hand on the evaluated drifts: the monitor first
runs in *calibration* mode over a drift-free stretch (the first half of the
validation partition), records the indicators, then ``end_calibration()`` fixes
each threshold from them and builds the residual charts from that stretch's
residuals. Fixed a priori: window sizes, strides, persistence, quantile level.
"""

import hashlib
import math
import sys
import tempfile
import time
from collections import OrderedDict, deque
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np
import pandas as pd
from pydantic import Field

from forge.config import Strict
from forge.evaluation.metrics import block_bootstrap_ci
from forge.features.metadata import FEATURE_GROUPS, SIGNAL
from forge.models.conformal import conformal_quantile
from forge.monitoring.spc import LIMIT_GRID, make_chart, phase_one
from forge.monitoring.state import (
    INDICATORS,
    DriftState,
    DriftStatus,
    decide,
)

PREDICTION = "prediction"
SEVERITY = {DriftState.OK: 0, DriftState.SURVEILLANCE: 1, DriftState.ALERT: 2}


def default_monitored() -> list[str]:
    signal = [n for n in FEATURE_GROUPS[SIGNAL] if n not in {"signal_missing", "signal_degraded"}]
    # `material_hrc_cert` is constant within a material lot: a window holds one or two lots,
    # so its PSI reaches 8 on drift-free data (development seeds). Not monitored.
    return [*signal, "coolant_temp_c", "cycle_time_s"]


class DriftConfig(Strict):
    """Fixed a priori. Only the thresholds are fitted, on drift-free calibration data."""

    monitored: list[str] = Field(default_factory=default_monitored)
    window: int = Field(default=300, gt=10)
    stride: int = Field(default=25, gt=0)
    bins: int = Field(default=10, ge=2)
    domain_window: int = Field(default=400, gt=20)
    domain_stride: int = Field(default=100, gt=0)
    reference_sample: int = Field(default=400, gt=20)
    persist: int = Field(default=2, ge=1)
    threshold_quantile: float = Field(default=0.99, gt=0.5, lt=1.0)
    # A short calibration stretch holds few independent windows: its 99 % quantile
    # is exceeded again by chance. The excess over the no-drift level is widened.
    threshold_margin: float = Field(default=1.25, ge=1.0)
    ewma_limit_min: float = Field(default=4.0, gt=0.0)
    cusum_limit_min: float = Field(default=9.0, gt=0.0)
    quality_window: int = Field(default=100, gt=1)
    quality_floor: float = Field(default=0.05, ge=0.0, le=1.0)
    coverage: float = Field(default=0.9, gt=0.0, lt=1.0)
    coverage_window: int = Field(default=50, gt=4)
    coverage_z: float = Field(default=3.5, gt=0.0)
    min_reference: int = Field(default=50, gt=2)
    min_residuals: int = Field(default=10, gt=2)
    pending_limit: int = Field(default=2000, gt=10)
    seed: int = 0


# ====================================================================== statistics


def bin_proportions(values: np.ndarray, edges: np.ndarray) -> np.ndarray:
    """Share of the finite ``values`` in each bin delimited by the interior ``edges``."""
    finite = values[np.isfinite(values)]
    counts = np.bincount(np.searchsorted(edges, finite, side="right"), minlength=len(edges) + 1)
    return counts / max(finite.size, 1)


def psi_from_proportions(expected, actual, eps: float = 1e-4) -> float:
    """Population stability index: sum (a - e) ln(a / e), proportions floored at ``eps``."""
    e = np.clip(np.asarray(expected, dtype=float), eps, None)
    a = np.clip(np.asarray(actual, dtype=float), eps, None)
    return float(np.sum((a - e) * np.log(a / e)))


def ks_statistic(reference_sorted: np.ndarray, window: np.ndarray) -> float:
    """Two-sample Kolmogorov-Smirnov statistic (largest gap between the empirical CDFs)."""
    window = np.sort(window[np.isfinite(window)])
    if window.size == 0 or reference_sorted.size == 0:
        return 0.0
    grid = np.concatenate([reference_sorted, window])
    cdf_reference = np.searchsorted(reference_sorted, grid, side="right") / reference_sorted.size
    cdf_window = np.searchsorted(window, grid, side="right") / window.size
    return float(np.max(np.abs(cdf_reference - cdf_window)))


def domain_auc(reference: np.ndarray, window: np.ndarray, seed: int = 0) -> float:
    """Held-out AUC of a small boosted classifier that separates ``window`` from ``reference``.

    About 0.5 when both come from the same distribution, towards 1 as they differ.
    """
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.metrics import roc_auc_score
    from sklearn.model_selection import train_test_split

    x = np.vstack([reference, window])
    y = np.r_[np.zeros(len(reference)), np.ones(len(window))]
    x_train, x_test, y_train, y_test = train_test_split(
        x, y, test_size=0.5, stratify=y, random_state=seed
    )
    model = HistGradientBoostingClassifier(
        max_iter=40, max_depth=3, learning_rate=0.1, early_stopping=False, random_state=seed
    ).fit(x_train, y_train)
    return float(roc_auc_score(y_test, model.predict_proba(x_test)[:, 1]))


# ====================================================================== per machine


class _Reference:
    """Train distribution of one machine: bins, samples and a sample for the domain test."""

    def __init__(self, matrix: np.ndarray, config: DriftConfig, seed: int):
        self.usable, self.edges, self.proportions, self.sorted_values = [], {}, {}, {}
        for j in range(matrix.shape[1]):
            finite = matrix[:, j][np.isfinite(matrix[:, j])]
            if finite.size < config.min_reference:
                continue
            levels = np.linspace(0, 1, config.bins + 1)[1:-1]
            edges = np.unique(np.quantile(finite, levels))
            if edges.size == 0:  # constant column: nothing to compare
                continue
            self.usable.append(j)
            self.edges[j] = edges
            self.proportions[j] = bin_proportions(finite, edges)
            self.sorted_values[j] = np.sort(finite)
        rng = np.random.default_rng(seed)
        size = min(config.reference_sample, len(matrix))
        self.sample = matrix[rng.choice(len(matrix), size=size, replace=False)]


class _MachineMonitor:
    def __init__(self, machine_id: str, config: DriftConfig, reference: _Reference, prediction_at):
        self.machine_id, self.config, self.reference = machine_id, config, reference
        self.prediction_at = prediction_at  # column index of the prediction in the matrix
        self.calibrating = True
        self.buffer = deque(maxlen=max(config.window, config.domain_window))
        self.quality = deque(maxlen=config.quality_window)
        self.pending: OrderedDict = OrderedDict()
        self.cycles = 0
        self.scores: dict[str, float] = {}
        self.recorded: dict[str, list[float]] = {name: [] for name in INDICATORS}
        self.thresholds: dict[str, float] = {}
        self.calibration_residuals: list[float] = []
        self.flags = dict.fromkeys(INDICATORS, False)
        self.streak = dict.fromkeys(INDICATORS, 0)
        self.charts: dict = {}
        self.interval_half_width = math.nan
        self.covered: deque = deque(maxlen=config.coverage_window)
        self.chart_limits: dict[str, float] = {}

    # -------------------------------------------------------------- indicators

    def _observe(self, name: str, score: float, persist: int):
        self.scores[name] = float(score)
        if self.calibrating:
            self.recorded[name].append(float(score))
            return
        if score > self.thresholds[name]:
            self.streak[name] += 1
        else:
            self.streak[name] = 0
        self.flags[name] = self.streak[name] >= persist

    def _input_scores(self, window: np.ndarray):
        reference, psi, ks = self.reference, {}, {}
        for j in reference.usable:
            values = window[:, j]
            psi[j] = psi_from_proportions(
                reference.proportions[j], bin_proportions(values, reference.edges[j])
            )
            ks[j] = ks_statistic(reference.sorted_values[j], values)
        inputs = [j for j in psi if j != self.prediction_at]
        if inputs:
            self._observe("input_psi", max(psi[j] for j in inputs), self.config.persist)
            self._observe("input_ks", max(ks[j] for j in inputs), self.config.persist)
        if self.prediction_at in psi:
            self._observe("prediction_psi", psi[self.prediction_at], self.config.persist)

    def on_cycle(self, vector: np.ndarray, degraded: bool, prediction: float, cycle_id: str):
        config = self.config
        self.buffer.append(vector)
        self.quality.append(float(degraded))
        self.cycles += 1
        if len(self.quality) == config.quality_window:
            self._observe("data_quality", float(np.mean(self.quality)), 1)
        if self.cycles % config.stride == 0 and len(self.buffer) >= config.window:
            self._input_scores(np.asarray(self.buffer)[-config.window :])
        if self.cycles % config.domain_stride == 0 and len(self.buffer) >= config.domain_window:
            window = np.asarray(self.buffer)[-config.domain_window :]
            columns = self.reference.usable
            auc = domain_auc(self.reference.sample[:, columns], window[:, columns], self.cycles)
            self._observe("domain_auc", auc, config.persist)
        self.pending[cycle_id] = prediction
        while len(self.pending) > config.pending_limit:
            self.pending.popitem(last=False)

    def on_measurement(self, cycle_id: str, bore_dev_um: float):
        prediction = self.pending.pop(cycle_id, None)
        if prediction is None:
            return
        residual = bore_dev_um - prediction
        if self.calibrating:
            self.calibration_residuals.append(residual)
            return
        self.flags["residual_ewma"] = self.charts["ewma"].update(residual)["alarm"]
        self.flags["residual_cusum"] = self.charts["cusum"].update(residual)["alarm"]
        self.covered.append(abs(residual) <= self.interval_half_width)
        if len(self.covered) == self.covered.maxlen:
            target, n = self.config.coverage, self.covered.maxlen
            floor = target - self.config.coverage_z * math.sqrt(target * (1 - target) / n)
            self.flags["coverage_low"] = float(np.mean(self.covered)) < floor

    # -------------------------------------------------------------- calibration

    def end_calibration(self):
        config = self.config
        for name in ("input_psi", "input_ks", "prediction_psi", "domain_auc", "data_quality"):
            if not self.recorded[name]:
                raise ValueError(
                    f"{self.machine_id} : calibration trop courte, aucun score {name} enregistré"
                )
            level = float(np.quantile(self.recorded[name], config.threshold_quantile))
            if name == "domain_auc":  # no drift = 0.5: widen the excess over chance
                level = 0.5 + config.threshold_margin * (level - 0.5)
            elif name == "data_quality":
                level = max(level, config.quality_floor)
            else:  # PSI and KS: no drift = 0
                level *= config.threshold_margin
            self.thresholds[name] = level
        residuals = np.asarray(self.calibration_residuals, dtype=float)
        if residuals.size < config.min_residuals:
            raise ValueError(
                f"{self.machine_id} : {residuals.size} résidus de calibration "
                f"(minimum {config.min_residuals})"
            )
        phase = phase_one(residuals)
        for kind in ("ewma", "cusum"):
            floor = config.ewma_limit_min if kind == "ewma" else config.cusum_limit_min
            for limit in (v for v in LIMIT_GRID[kind] if v >= floor):
                _, alarms = make_chart(kind, phase, limit).run(residuals, reset_on_alarm=False)
                if not alarms.any():
                    break
            self.chart_limits[kind] = float(limit)
            self.charts[kind] = make_chart(kind, phase, limit)
        self.interval_half_width = conformal_quantile(np.abs(residuals), 1.0 - config.coverage)
        self.calibrating = False
        self.flags = dict.fromkeys(INDICATORS, False)
        self.streak = dict.fromkeys(INDICATORS, 0)
        self.covered.clear()

    def status(self) -> DriftStatus:
        state, reasons, kind = decide(self.flags)
        return DriftStatus(self.machine_id, state, reasons, kind, dict(self.scores))


# ====================================================================== monitor


class DriftMonitor:
    """Per-machine drift state, updated message by message (batch = replay of the stream)."""

    def __init__(self, config: DriftConfig | None = None):
        self.config = config or DriftConfig()
        self.machines: dict[str, _MachineMonitor] = {}
        self.names = [*self.config.monitored, PREDICTION]

    def _vector(self, cycle_features: Mapping, prediction: float) -> np.ndarray:
        values = [float(cycle_features.get(name, math.nan)) for name in self.config.monitored]
        return np.asarray([*values, float(prediction)], dtype=float)

    def fit(self, features: pd.DataFrame, predictions) -> "DriftMonitor":
        """Reference distributions from the train rows (all cycles) and their predictions."""
        matrix = features.reindex(columns=self.config.monitored).to_numpy(float)
        matrix = np.column_stack([matrix, np.asarray(predictions, dtype=float)])
        self.machines = {}
        for position, machine in enumerate(sorted(features["machine_id"].unique())):
            rows = (features["machine_id"] == machine).to_numpy()
            if rows.sum() < self.config.min_reference:
                raise ValueError(f"{machine} : {rows.sum()} cycles de référence, trop peu")
            reference = _Reference(matrix[rows], self.config, self.config.seed + position)
            self.machines[machine] = _MachineMonitor(
                machine, self.config, reference, len(self.config.monitored)
            )
        return self

    def _machine(self, machine_id: str) -> _MachineMonitor:
        try:
            return self.machines[machine_id]
        except KeyError:
            raise KeyError(f"machine {machine_id!r} absente de la référence") from None

    def update(self, cycle_features: Mapping, prediction: float) -> DriftStatus:
        """A cycle ended: ``cycle_features`` is its C08 row, ``prediction`` its predicted bore."""
        machine = self._machine(cycle_features["machine_id"])
        machine.on_cycle(
            self._vector(cycle_features, prediction),
            cycle_features.get("signal_status", "ok") != "ok",
            float(prediction),
            cycle_features["cycle_id"],
        )
        return machine.status()

    def update_measurement(self, cycle_id: str, machine_id: str, bore_dev_um: float) -> DriftStatus:
        """The measurement of ``cycle_id`` became available (its ``measured_ts``)."""
        machine = self._machine(machine_id)
        machine.on_measurement(cycle_id, float(bore_dev_um))
        return machine.status()

    def end_calibration(self):
        """Fix thresholds and residual charts from what was recorded since ``fit``."""
        for machine in self.machines.values():
            machine.end_calibration()

    @property
    def calibrating(self) -> bool:
        return any(m.calibrating for m in self.machines.values())

    def status(self, machine_id: str) -> DriftStatus:
        return self._machine(machine_id).status()

    def thresholds(self) -> dict[str, dict]:
        return {
            machine: {
                **m.thresholds,
                "ewma_limit": m.chart_limits.get("ewma"),
                "cusum_limit": m.chart_limits.get("cusum"),
                "interval_half_width_um": m.interval_half_width,
            }
            for machine, m in self.machines.items()
        }


# ====================================================================== stream and trace

MEASUREMENT, CYCLE = 0, 1  # at equal timestamps a measurement is applied first (C08 rule)


def run_stream(
    monitor: DriftMonitor,
    frame: pd.DataFrame,
    predictions,
    calibration_end: pd.Timestamp,
) -> pd.DataFrame:
    """Replay cycles and measurements in availability order; trace the state after each event.

    ``frame``: C08 rows with ``bore_dev_um`` and ``measured_ts`` for measured parts.
    Events before ``calibration_end`` run in calibration mode; ``end_calibration`` is
    called once, before the first later event. Returns ``DataFrame[ts, machine_id,
    state, reasons, kind]`` for the events from then on.
    """
    predictions = np.asarray(predictions, dtype=float)
    records = frame.to_dict("records")
    events = [(row["end_ts"], CYCLE, i) for i, row in enumerate(records)]
    events += [
        (row["measured_ts"], MEASUREMENT, i)
        for i, row in enumerate(records)
        if pd.notna(row.get("measured_ts")) and pd.notna(row.get("bore_dev_um"))
    ]
    events.sort(key=lambda event: (event[0], event[1], event[2]))
    trace = []
    for ts, kind, i in events:
        if monitor.calibrating and ts >= calibration_end:
            monitor.end_calibration()
        row = records[i]
        if kind == CYCLE:
            status = monitor.update(row, predictions[i])
        else:
            status = monitor.update_measurement(
                row["cycle_id"], row["machine_id"], row["bore_dev_um"]
            )
        if not monitor.calibrating:
            trace.append(
                (ts, row["machine_id"], status.state.value, "+".join(status.reasons), status.kind)
            )
    return pd.DataFrame(trace, columns=["ts", "machine_id", "state", "reasons", "kind"])


# ====================================================================== scoring


SIGNAL_FAULTS = {"sensor_frozen", "sensor_dropout", "sensor_spikes"}


def _episodes(level: np.ndarray) -> int:
    """Number of maximal runs of True (a run that is already on at the start counts)."""
    level = np.asarray(level, dtype=bool)
    return int(level[:1].sum() + np.sum(level[1:] & ~level[:-1]))


def score_run(trace: pd.DataFrame, cycles: pd.DataFrame, manifest: Mapping, live_start) -> dict:
    """Detection of each injected fault and false alarms outside any fault, for one run.

    ``live_start``: first instant with a drift-free evaluation (after calibration).
    A fault is looked for from its start to the next fault of the same machine.
    Delays are counted in minutes and in parts produced by the machine.
    """
    live_start = pd.Timestamp(live_start)
    levels = {state.value: SEVERITY[state] for state in DriftState}
    detections, exposures = [], []
    for machine, events in trace.groupby("machine_id"):
        events = events.sort_values("ts").reset_index(drop=True)
        severity = events["state"].map(levels).to_numpy()
        ends = cycles.loc[cycles["machine_id"] == machine, "end_ts"]
        faults = sorted(
            (d for d in manifest.get("drifts", []) if d["machine_id"] == machine),
            key=lambda d: pd.Timestamp(d["start_utc"]),
        )
        quiet_events = events["ts"] >= live_start
        quiet_cycles = ends >= live_start
        if faults:
            first = pd.Timestamp(faults[0]["start_utc"])
            quiet_events &= events["ts"] < first
            quiet_cycles &= ends < first
        quiet_events = quiet_events.to_numpy()
        exposures.append(
            {
                "machine_id": machine,
                "exposure_cycles": int(quiet_cycles.sum()),
                "episodes_surveillance": _episodes(severity[quiet_events] >= 1),
                "episodes_alert": _episodes(severity[quiet_events] >= 2),
            }
        )
        for position, fault in enumerate(faults):
            start = pd.Timestamp(fault["start_utc"])
            inside = events["ts"] >= start
            if position + 1 < len(faults):
                inside &= events["ts"] < pd.Timestamp(faults[position + 1]["start_utc"])
            inside = inside.to_numpy()
            before = np.flatnonzero((events["ts"] < start).to_numpy())
            record = {
                "machine_id": machine,
                "type": fault["type"],
                "start_utc": start.isoformat(),
                "signal_fault": fault["type"] in SIGNAL_FAULTS,
            }
            for label, level in (("surveillance", 1), ("alert", 2)):
                record[f"preexisting_{label}"] = bool(before.size and severity[before[-1]] >= level)
                hits = np.flatnonzero(inside & (severity >= level))
                record[f"detected_{label}"] = bool(hits.size)
                record[f"onset_{label}"] = bool(hits.size) and not record[f"preexisting_{label}"]
                if not record[f"onset_{label}"]:
                    continue  # already in that state at the fault start: no delay to measure
                stamp = events["ts"].iloc[hits[0]]
                record[f"delay_{label}_min"] = max((stamp - start).total_seconds() / 60.0, 0.0)
                record[f"delay_{label}_parts"] = int(((ends >= start) & (ends <= stamp)).sum())
                record[f"first_reasons_{label}"] = events["reasons"].iloc[hits[0]]
            detections.append(record)
    return {"detections": detections, "exposures": exposures}


def _median_or_nan(d) -> float:
    d = np.asarray(d, dtype=float)
    d = d[np.isfinite(d)]
    return float(np.median(d)) if d.size else math.nan


def _ci(statistic, arrays, blocks, n_boot, seed):
    blocks = np.asarray(blocks)
    if np.unique(blocks).size < 2:
        return {"estimate": float(statistic(**arrays)), "low": math.nan, "high": math.nan}
    result = block_bootstrap_ci(statistic, arrays, blocks, n_boot=n_boot, seed=seed)
    return {k: result[k] for k in ("estimate", "low", "high")}


def summarise(rows: pd.DataFrame, exposures: pd.DataFrame, n_boot: int, seed: int) -> dict:
    """Tables with seed-level block-bootstrap intervals (blocks = runs)."""
    detection = []
    for fault_type, group in rows.groupby("type"):
        row = {"dérive": fault_type, "exécutions": int(len(group))}
        for label, name in (("surveillance", "surveillance"), ("alert", "alerte")):
            clean = group[~group[f"preexisting_{label}"].astype(bool)]
            row[f"déjà en état {name} au début (exclues)"] = int(len(group) - len(clean))
            row[f"exécutions retenues {name}"] = int(len(clean))
            if clean.empty:
                continue
            found = clean[f"detected_{label}"].to_numpy(float)
            minutes = clean.get(f"delay_{label}_min", pd.Series(np.nan, index=clean.index))
            parts = clean.get(f"delay_{label}_parts", pd.Series(np.nan, index=clean.index))
            args = (clean["seed"], n_boot, seed)
            rate = _ci(lambda d: float(np.mean(d)), {"d": found}, *args)
            delay_min = _ci(_median_or_nan, {"d": minutes.to_numpy(float)}, *args)
            delay_parts = _ci(_median_or_nan, {"d": parts.to_numpy(float)}, *args)
            row[f"détection {name}"] = rate["estimate"]
            row[f"IC 95 % détection {name}"] = f"[{rate['low']:.2f} ; {rate['high']:.2f}]"
            row[f"délai médian {name} (min)"] = delay_min["estimate"]
            row[f"IC 95 % délai {name} (min)"] = (
                f"[{delay_min['low']:.0f} ; {delay_min['high']:.0f}]"
            )
            row[f"délai médian {name} (pièces)"] = delay_parts["estimate"]
        detection.append(row)
    false_alarms = []
    for scope, group in [("toutes machines", exposures), *exposures.groupby("machine_id")]:
        cycles = group["exposure_cycles"].to_numpy(float)
        row = {
            "machine": scope,
            "exécutions": int(group["seed"].nunique()),
            "cycles sans dérive": int(cycles.sum()),
        }
        for label, name in (("surveillance", "surveillance"), ("alert", "alerte")):
            episodes = group[f"episodes_{label}"].to_numpy(float)
            rate = _ci(
                lambda e, c: float(np.sum(e) / max(np.sum(c), 1.0) * 1000.0),
                {"e": episodes, "c": cycles},
                group["seed"],
                n_boot,
                seed,
            )
            row[f"épisodes {name}"] = int(episodes.sum())
            row[f"épisodes / 1000 cycles ({name})"] = rate["estimate"]
            row[f"IC 95 % ({name})"] = f"[{rate['low']:.2f} ; {rate['high']:.2f}]"
            row[f"ARL0 {name} (cycles)"] = (
                float(cycles.sum() / episodes.sum()) if episodes.sum() else None
            )
        false_alarms.append(row)
    first = (
        rows[rows["onset_surveillance"].astype(bool)]
        .groupby(["type", "first_reasons_surveillance"])
        .size()
        .reset_index(name="exécutions")
        .rename(columns={"type": "dérive", "first_reasons_surveillance": "premiers indicateurs"})
    )
    return {
        "detection_table": detection,
        "false_alarm_table": false_alarms,
        "first_indicator_table": first.to_dict("records"),
    }


# ====================================================================== evaluation


def monitor_grid() -> dict:
    """Small fixed grid for the predictor behind the monitor (C10 model, trained on train)."""
    return {
        "ridge": {"alpha": [1.0, 10.0]},
        "hgb": {
            "learning_rate": [0.1],
            "max_leaf_nodes": [7],
            "min_samples_leaf": [20, 50],
            "max_iter": [150],
        },
        "classifier": {
            "learning_rate": [0.1],
            "max_leaf_nodes": [7],
            "min_samples_leaf": [20],
            "max_iter": [60],
        },
    }


def prepare_seed(scenario, seed: int):
    """Simulate, ingest and build the C08 features of one run: ``(frame, manifest, fingerprint)``."""
    from forge.ingest.config import DEFAULT_MAPPING
    from forge.ingest.pipeline import ingest
    from forge.models.baselines import _data_sha256, _labelled, _load_inputs
    from forge.sim.export import generate

    with tempfile.TemporaryDirectory(prefix=f"forge-drift-{seed}-") as workdir:
        sim = Path(workdir) / "sim"
        generate(scenario, sim, seed=seed)
        ingest(sim / "raw", sim / "curated", DEFAULT_MAPPING)
        manifest, features, measurements, _, _ = _load_inputs(sim)
        fingerprint = _data_sha256(sim, manifest)
    frame = _labelled(features, measurements, manifest["config"]["quality"])
    return frame, manifest, fingerprint


def run_prepared(frame, manifest, fingerprint, seed: int, config: DriftConfig) -> dict:
    """Fit the predictor and the monitor, calibrate on the first half of validation, replay."""
    from forge.evaluation.splits import bounds_from_manifest
    from forge.models.tabular import TabularQualityModel

    train = frame[frame["partition"] == "train"]
    validation = frame[frame["partition"] == "validation"]
    model = TabularQualityModel(manifest["config"]["quality"], grid=monitor_grid(), seed=seed).fit(
        train, validation
    )
    predictions = model.predict(frame)["pred_bore_dev_um"].to_numpy(float)
    bounds = bounds_from_manifest(manifest)
    middle = validation["end_ts"].median()  # first half of validation: calibration of the monitor
    monitor = DriftMonitor(config).fit(
        train, predictions[(frame["partition"] == "train").to_numpy()]
    )
    frame = frame.assign(prediction_um=predictions)
    stream = frame[frame["end_ts"] >= bounds["validation"][0]].sort_values(["end_ts", "cycle_id"])
    started = time.perf_counter()
    trace = run_stream(monitor, stream, stream["prediction_um"].to_numpy(), middle)
    return {
        "seed": seed,
        "trace": trace,
        "cycles": stream[["machine_id", "end_ts"]],
        "manifest": manifest,
        "live_start": middle,
        "thresholds": monitor.thresholds(),
        "fingerprint": fingerprint,
        "monitor_seconds": time.perf_counter() - started,
        "events": len(trace),
        "monitor": monitor,
    }


def run_seed(scenario, seed: int, config: DriftConfig) -> dict:
    """One full run: simulate, ingest, features, predictor, calibrate the monitor, replay."""
    frame, manifest, fingerprint = prepare_seed(scenario, seed)
    run = run_prepared(frame, manifest, fingerprint, seed, config)
    run.pop("monitor")  # not needed past the run, and not picklable across processes
    return run


def _job(arguments):
    scenario_path, seed, config_json = arguments
    from forge.config import load_scenario

    return run_seed(
        load_scenario(scenario_path), seed, DriftConfig.model_validate_json(config_json)
    )


def evaluate(
    scenario_path: str | Path,
    seeds: Sequence[int],
    config: DriftConfig | None = None,
    jobs: int = 1,
    n_boot: int = 1000,
):
    """Run the monitor on ``seeds`` of a scenario with known drifts; returns ``(report, runs)``."""
    from forge.config import load_scenario
    from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit

    config = config or DriftConfig()
    scenario = load_scenario(scenario_path)
    arguments = [(str(scenario_path), seed, config.model_dump_json()) for seed in seeds]
    started = time.perf_counter()
    if jobs > 1:
        from concurrent.futures import ProcessPoolExecutor

        with ProcessPoolExecutor(max_workers=jobs) as pool:
            runs = list(pool.map(_job, arguments))
    else:
        runs = [_job(item) for item in arguments]
    detections, exposures, per_seed = [], [], []
    for run in runs:
        scored = score_run(run["trace"], run["cycles"], run["manifest"], run["live_start"])
        for record in scored["detections"]:
            detections.append({"seed": run["seed"], **record})
        for record in scored["exposures"]:
            exposures.append({"seed": run["seed"], **record})
        per_seed.append(
            {
                "seed": run["seed"],
                "events": run["events"],
                "monitor_seconds": run["monitor_seconds"],
                "thresholds": run["thresholds"],
            }
        )
    rows, exposure_frame = pd.DataFrame(detections), pd.DataFrame(exposures)
    tables = summarise(rows, exposure_frame, n_boot, seeds[0])
    digest = hashlib.sha256("".join(run["fingerprint"] for run in runs).encode()).hexdigest()
    manifest = runs[0]["manifest"]
    report = ReportEnvelope(
        source=Source.SIM,
        data_sha256=digest,
        seed=int(seeds[0]),
        git_commit=current_git_commit(),
        versions=collect_versions(),
        config={
            "scenario": scenario.name,
            "scenario_seed": scenario.seed,
            "seeds": list(map(int, seeds)),
            "monitor": config.model_dump(),
            "calibration": "première moitié de la validation (sans dérive) de chaque exécution",
            "false_alarm_exposure": "de la seconde moitié de la validation au début de la "
            "première dérive de la machine",
            "bootstrap_blocks": "exécution (graine)",
            "n_boot": n_boot,
        },
        partitions=dict(manifest["splits"]),
        metrics={
            "table": tables["detection_table"],
            **tables,
            "runs": per_seed,
            "detections": detections,
            "exposures": exposures,
            "drifts": manifest["drifts"],
            "elapsed_seconds": time.perf_counter() - started,
        },
        limitations=[
            "Évaluation sur le simulateur (SIM) : les dérives sont injectées, leurs débuts connus.",
            f"{len(seeds)} exécutions : intervalles bootstrap par exécution, indicatifs ; "
            "chaque dérive n'apparaît qu'une fois par exécution.",
            "Seuils fixés sur la première moitié de la validation de chaque exécution, jamais sur "
            "les dérives évaluées ; tailles de fenêtres et persistance fixées a priori.",
            "Fausses alertes mesurées sur peu de cycles hors dérive : l'ARL0 est une borne "
            "inférieure quand aucune fausse alerte n'est observée.",
            "Le délai en minutes compte aussi les heures sans production (nuits, dimanches).",
            "Les alertes EWMA/CUSUM restent enclenchées tant que les résidus n'ont pas "
            "retrouvé leur niveau (aucun acquittement opérateur, aucune remise à zéro) : "
            "beaucoup d'exécutions sont déjà en alerte au début d'une dérive ; elles sont "
            "écartées des délais, qui ne décrivent donc qu'un sous-ensemble des exécutions.",
            "La remise à zéro après alarme (convention de C09, alarme gardée une fenêtre de "
            "couverture) a été essayée sur les deux graines de développement : le temps en "
            "alerte augmentait, les cartes se redéclenchant ; variante écartée.",
            "Dans `drift`, l'usure accélérée de M1 commence quand le capteur figé de M1 se "
            "termine : le moniteur est déjà en alerte, elle n'est pas évaluable ici.",
            "Les résidus du modèle se dégradent avant toute dérive injectée (écart-type de "
            "validation et calibration au-dessus de celui de train) : ces alertes de "
            "modèle comptent comme fausses alertes, faute de dérive de procédé connue.",
            "Seuils, fenêtres et la liste des variables (sans `material_hrc_cert`, constante par "
            "lot) fixés sur des flux synthétiques et deux graines de développement "
            "(graine du scénario + 1000), jamais sur les graines évaluées.",
            "Un capteur figé est un défaut d'acquisition : il peut lever `data_quality` sans "
            "dérive de procédé.",
        ],
    )
    return report, runs


# ====================================================================== figure


def plot_timeline(runs: Sequence[dict], path: str | Path):
    """State of each run over time, per machine, against the true start of each fault."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    colors = {"ok": "#e6e6e6", "surveillance": "#f47230", "alerte": "#ec4647"}
    ink, muted = "#191919", "#666666"
    manifest = runs[0]["manifest"]
    machines = sorted(runs[0]["trace"]["machine_id"].unique())
    figure, axes = plt.subplots(
        len(machines), 1, figsize=(10, 2.2 * len(machines) + 1.0), sharex=True
    )
    axes = np.atleast_1d(axes)
    for axis, machine in zip(axes, machines, strict=True):
        for row, run in enumerate(runs):
            events = run["trace"][run["trace"]["machine_id"] == machine].sort_values("ts")
            starts = mdates.date2num(events["ts"].dt.tz_convert("UTC").dt.tz_localize(None))
            widths = np.diff(starts, append=starts[-1])
            for state in ("ok", "surveillance", "alerte"):
                mask = (events["state"] == state).to_numpy()
                axis.broken_barh(
                    list(zip(starts[mask], widths[mask], strict=True)),
                    (row - 0.4, 0.8),
                    facecolors=colors[state],
                )
        for drift in manifest["drifts"]:
            if drift["machine_id"] != machine:
                continue
            start = mdates.date2num(pd.Timestamp(drift["start_utc"]).tz_localize(None))
            axis.axvline(start, color=ink, lw=1.0, ls=":")
            axis.annotate(
                drift["type"],
                (start, len(runs) - 0.5),
                fontsize=7,
                color=muted,
                rotation=90,
                va="top",
                ha="right",
            )
        axis.set_ylim(-0.6, len(runs) - 0.4)
        axis.set_yticks([])
        axis.set_ylabel(f"{machine}\n{len(runs)} exécutions", fontsize=8, color=muted)
        for side in ("top", "right", "left"):
            axis.spines[side].set_visible(False)
        axis.tick_params(labelsize=8, colors=muted)
    axes[-1].xaxis_date()
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%d/%m"))
    from matplotlib.patches import Patch

    figure.legend(
        [Patch(color=colors[s]) for s in colors],
        list(colors),
        loc="upper right",
        ncols=3,
        frameon=False,
        fontsize=9,
        bbox_to_anchor=(1, 0.955),
    )
    figure.suptitle(
        "Source SIM · état de la surveillance par exécution ; pointillés : début réel de la dérive",
        x=0.01,
        ha="left",
        fontsize=9,
        color=ink,
    )
    figure.tight_layout(rect=(0, 0, 1, 0.92))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=110)
    plt.close(figure)
    return path


# ====================================================================== CLI


def _cli_evaluate(args) -> int:
    from forge.config import ConfigError
    from forge.evaluation.reports import write_report

    started = time.perf_counter()
    try:
        from forge.config import load_scenario

        scenario = load_scenario(args.scenario)
        first = scenario.seed + args.first_seed_offset
        seeds = list(range(first, first + args.seeds))
        report, runs = evaluate(args.scenario, seeds, jobs=args.jobs, n_boot=args.n_boot)
    except (ConfigError, OSError, ValueError) as error:
        print(f"forge monitor evaluate : {error}", file=sys.stderr)
        return 2
    out = Path(args.out)
    write_report(report, out)
    if args.figures:
        plot_timeline(runs, Path(args.figures) / f"drift_timeline_{report.config['scenario']}.png")
    print(f"{out} ({time.perf_counter() - started:.1f} s)")
    return 0


def register(subparsers):
    parser = subparsers.add_parser("monitor", help="surveillance de la dérive (SIM)")
    commands = parser.add_subparsers(dest="monitor_command", metavar="<action>", required=True)
    run = commands.add_parser(
        "evaluate", help="délais de détection et fausses alertes sur N graines"
    )
    run.add_argument("--scenario", required=True, help="scénario YAML avec dérives injectées")
    run.add_argument(
        "--seeds", type=int, default=10, help="nombre de graines (>= 10 pour le rapport)"
    )
    run.add_argument(
        "--first-seed-offset",
        type=int,
        default=0,
        help="décalage de la première graine par rapport à celle du scénario",
    )
    run.add_argument("--out", default="artifacts/reports/drift_demo.json")
    run.add_argument("--jobs", type=int, default=1, help="exécutions en parallèle")
    run.add_argument("--n-boot", type=int, default=1000)
    run.add_argument("--figures", help="dossier de la figure PNG (matplotlib, extra dev)")
    run.set_defaults(func=_cli_evaluate)
