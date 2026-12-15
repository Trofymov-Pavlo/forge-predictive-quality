"""Conformal prediction intervals for the bore deviation (card C12). Source: SIM.

``ConformalWrapper`` turns any predictor of the common interface
(``predict(frame) -> DataFrame[cycle_id, pred_bore_dev_um, ...]``) into
intervals ``[lo_um, hi_um]`` with a marginal coverage guarantee **under
exchangeability** of calibration and new parts. Production drift breaks that
assumption; ``AdaptiveConformal`` (ACI, Gibbs and Candes 2021) adapts online
from the measurements as they become available.

* ``split``    : absolute residuals on the calibration partition.
* ``mondrian`` : one residual quantile per machine (global below ``min_group_size``).
* ``cqr``      : conformalized quantile regression (Romano et al. 2019) on the
                 quantile models of C10 (``predict_quantiles``).

The coverage is a statement about the long-run share of parts, never a
probability for one part. Calibration reads the measured parts of the
calibration partition only; the test partition is never used to calibrate.
"""

import json
import math
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np
import pandas as pd

from forge.evaluation.metrics import block_bootstrap_ci
from forge.models.baselines import TARGET, _blocks, _data_sha256, _labelled, _load_inputs
from forge.models.tabular import TabularQualityModel, train_commands

METHODS = ("split", "mondrian", "cqr")
STATES = ("conforme_sur", "incertain", "non_conforme_probable")
CALIBRATION = "calibration"


# ====================================================================== core


def conformal_quantile(scores, alpha: float) -> float:
    """Finite-sample quantile: the ``ceil((n+1)(1-alpha))``-th smallest score.

    ``+inf`` when it does not exist (too few scores for this ``alpha``); the
    first score when ``alpha >= 1`` (rank clipped to 1).
    """
    ordered = np.sort(np.asarray(scores, dtype=float))
    n = ordered.size
    if n == 0:
        raise ValueError("aucun score de calibration")
    rank = math.ceil(round((n + 1) * (1.0 - alpha), 9))
    if rank > n:
        return math.inf
    return float(ordered[max(rank, 1) - 1])


def conformity_state(lo, hi, tolerance_um: float) -> np.ndarray:
    """State of the bore deviation from its interval and the tolerance band.

    ``conforme_sur``: the whole interval is inside ``[-T, T]``.
    ``non_conforme_probable``: the whole interval is outside the band.
    ``incertain``: the interval overlaps the band edge (inspect).
    Bore tolerance only; roundness and Ra are not covered by this interval.
    """
    lo, hi = np.asarray(lo, dtype=float), np.asarray(hi, dtype=float)
    inside = (lo >= -tolerance_um) & (hi <= tolerance_um)
    outside = (hi < -tolerance_um) | (lo > tolerance_um)
    return np.where(inside, STATES[0], np.where(outside, STATES[2], STATES[1]))


def _measured(frame: pd.DataFrame) -> pd.DataFrame:
    measured = frame[frame[TARGET].notna()]
    if measured.empty:
        raise ValueError("aucune pièce mesurée pour calibrer")
    return measured


def _quantile_column(level: float) -> str:
    return f"q{round(level * 100):02d}_um"


class ConformalWrapper:
    """Prediction intervals around a fitted predictor, calibrated on measured parts."""

    def __init__(
        self,
        predictor,
        method: str = "split",
        coverage: float = 0.9,
        tolerance_um: float = 8.0,
        min_group_size: int = 30,
    ):
        if method not in METHODS:
            raise ValueError(f"méthode {method!r} inconnue ; choix : {METHODS}")
        if not 0.0 < coverage < 1.0:
            raise ValueError("couverture dans ]0, 1[ requise")
        self.predictor = predictor
        self.method = method
        self.coverage = float(coverage)
        self.alpha = 1.0 - self.coverage
        self.tolerance_um = float(tolerance_um)
        self.min_group_size = int(min_group_size)
        self.calibrated = False

    # ------------------------------------------------------------------ calibration

    def _bounds(self, frame: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        """Base interval before the conformal correction."""
        if self.method != "cqr":
            point = self.predictor.predict(frame)["pred_bore_dev_um"].to_numpy(float)
            return point, point
        levels = (self.alpha / 2.0, 1.0 - self.alpha / 2.0)
        available = [float(q) for q in getattr(self.predictor, "quantiles", ())]
        missing = [q for q in levels if not any(abs(q - a) < 1e-9 for a in available)]
        if missing:
            raise ValueError(
                f"cqr : le prédicteur n'a pas les quantiles {missing} ; disponibles : {available}"
            )
        quantiles = self.predictor.predict_quantiles(frame)
        return (
            quantiles[_quantile_column(levels[0])].to_numpy(float),
            quantiles[_quantile_column(levels[1])].to_numpy(float),
        )

    def _scores(self, frame: pd.DataFrame) -> np.ndarray:
        lo, hi = self._bounds(frame)
        y = frame[TARGET].to_numpy(float)
        if self.method == "cqr":
            return np.maximum(lo - y, y - hi)
        return np.abs(y - lo)

    def calibrate(self, frame: pd.DataFrame):
        """Fit the residual quantiles on the measured rows of ``frame``.

        Refuses a frame labelled with another partition than ``calibration``
        (the ``partition`` column of the evaluation frames): calibrating on
        train, validation or test would void the guarantee or leak the test.
        """
        if "partition" in frame.columns:
            other = sorted(set(frame["partition"].dropna()) - {CALIBRATION})
            if other:
                raise ValueError(
                    f"calibration sur la partition calibration seulement ; reçu {other}"
                )
        measured = _measured(frame)
        scores = self._scores(measured)
        self.scores = np.sort(scores)
        self.quantile = conformal_quantile(scores, self.alpha)
        if not math.isfinite(self.quantile):
            raise ValueError(
                f"{len(scores)} pièces mesurées : trop peu pour une couverture de {self.coverage}"
            )
        self.group_quantiles: dict[str, float] = {}
        self.group_sizes: dict[str, int] = {}
        if self.method == "mondrian":
            for machine, group in measured.groupby("machine_id"):
                self.group_sizes[str(machine)] = len(group)
                if len(group) >= self.min_group_size:
                    quantile = conformal_quantile(
                        scores[(measured["machine_id"] == machine).to_numpy()], self.alpha
                    )
                    if math.isfinite(quantile):
                        self.group_quantiles[str(machine)] = quantile
        self.calibrated = True
        return self

    def quantile_for(self, machines: pd.Series) -> np.ndarray:
        """Conformal correction of each row (its machine's, else the global one)."""
        if self.method != "mondrian":
            return np.full(len(machines), self.quantile)
        return machines.astype(str).map(self.group_quantiles).fillna(self.quantile).to_numpy(float)

    # ------------------------------------------------------------------ prediction

    def predict_interval(
        self, frame: pd.DataFrame, *, prediction: pd.DataFrame | None = None
    ) -> pd.DataFrame:
        """``DataFrame[cycle_id, lo_um, hi_um, state]``; never reads a measured value."""
        if not self.calibrated:
            raise RuntimeError("calibrate() d'abord")
        if prediction is not None and self.method != "cqr":
            if not np.array_equal(prediction["cycle_id"], frame["cycle_id"]):
                raise ValueError("prédictions et cycles désalignés")
            lo = hi = prediction["pred_bore_dev_um"].to_numpy(float)
        else:
            lo, hi = self._bounds(frame)
        q = self.quantile_for(frame["machine_id"])
        lo, hi = lo - q, hi + q
        crossed = lo > hi  # a negative correction larger than the half-width
        middle = (lo + hi) / 2.0
        lo, hi = np.where(crossed, middle, lo), np.where(crossed, middle, hi)
        return pd.DataFrame(
            {
                "cycle_id": frame["cycle_id"].to_numpy(),
                "lo_um": lo,
                "hi_um": hi,
                "state": conformity_state(lo, hi, self.tolerance_um),
            }
        )

    # ------------------------------------------------------------------ persistence

    def save(self, directory: str | Path) -> Path:
        """Calibration state as JSON; the predictor is saved by its own ``save``."""
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "conformal.json"
        state = {
            "method": self.method,
            "coverage": self.coverage,
            "tolerance_um": self.tolerance_um,
            "min_group_size": self.min_group_size,
            "scores": self.scores.tolist(),
            "quantile": self.quantile,
            "group_quantiles": self.group_quantiles,
            "group_sizes": self.group_sizes,
        }
        path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        return path

    @classmethod
    def load(cls, directory: str | Path, predictor) -> "ConformalWrapper":
        state = json.loads((Path(directory) / "conformal.json").read_text(encoding="utf-8"))
        wrapper = cls(
            predictor,
            state["method"],
            state["coverage"],
            state["tolerance_um"],
            state["min_group_size"],
        )
        wrapper.scores = np.asarray(state["scores"], dtype=float)
        wrapper.quantile = state["quantile"]
        wrapper.group_quantiles = state["group_quantiles"]
        wrapper.group_sizes = state["group_sizes"]
        wrapper.calibrated = True
        return wrapper


class AdaptiveConformal:
    """Adaptive conformal inference: the miscoverage level follows the observed errors.

    ``alpha_t <- alpha_t + gamma * (alpha - err_t)`` where ``err_t`` is 1 if the
    measurement fell outside the interval that was issued for it. One state per
    ``key`` (a machine). The interval is the point prediction plus or minus the
    ``1 - alpha_t`` conformal quantile of the calibration absolute residuals; it
    is infinite when ``alpha_t <= 0``. Measurements arrive late, so the update
    uses the interval issued at decision time, not the current one. The
    long-run guarantee of the paper assumes immediate feedback.
    """

    def __init__(self, scores, alpha: float = 0.1, gamma: float = 0.01):
        if gamma <= 0:
            raise ValueError("gamma > 0 requis")
        self.scores = np.sort(np.asarray(scores, dtype=float))
        self.alpha = float(alpha)
        self.gamma = float(gamma)
        self.alpha_t: dict = {}

    def current_alpha(self, key=None) -> float:
        return self.alpha_t.get(key, self.alpha)

    def interval(self, point, key=None) -> tuple[float, float]:
        quantile = conformal_quantile(self.scores, self.current_alpha(key))
        return float(point) - quantile, float(point) + quantile

    def update(self, y_true: float, interval: tuple[float, float], key=None) -> float:
        error = float(not (interval[0] <= y_true <= interval[1]))
        self.alpha_t[key] = self.current_alpha(key) + self.gamma * (self.alpha - error)
        return self.alpha_t[key]


def replay_adaptive(
    frame: pd.DataFrame, point: np.ndarray, scores, alpha: float, gamma: float
) -> tuple[np.ndarray, np.ndarray, AdaptiveConformal]:
    """Replay ``frame`` in availability order through ``AdaptiveConformal``.

    One event per cycle at ``end_ts`` (issue the interval, with the state of its
    machine) and one per measured part at ``measured_ts`` (feed back the
    measurement against the interval issued for it). At equal timestamps the
    measurement goes first, as in C08. Measurements arriving after the last
    cycle are never used.
    """
    aci = AdaptiveConformal(scores, alpha, gamma)
    machines = frame["machine_id"].to_numpy()
    y = frame[TARGET].to_numpy(float)
    events = [(ts, 1, i) for i, ts in enumerate(frame["end_ts"])]
    events += [
        (ts, 0, i)
        for i, ts in enumerate(frame["measured_ts"])
        if pd.notna(ts) and not np.isnan(y[i])
    ]
    events.sort(key=lambda event: (event[0], event[1], event[2]))
    lo, hi = np.full(len(frame), np.nan), np.full(len(frame), np.nan)
    for _, kind, i in events:
        if kind == 1:
            lo[i], hi[i] = aci.interval(point[i], machines[i])
        elif np.isnan(lo[i]):
            raise ValueError("mesure disponible avant la fin de son propre cycle")
        else:
            aci.update(y[i], (lo[i], hi[i]), machines[i])
    return lo, hi, aci


# ====================================================================== evaluation


def _drift_flags(frame: pd.DataFrame, manifest: Mapping) -> np.ndarray:
    """True for parts made on a machine after its first process drift (bore-affecting)."""
    starts = {}
    for drift in manifest.get("drifts", []):
        if drift["type"].startswith("sensor_"):
            continue  # signal faults do not move the bore
        start = pd.Timestamp(drift["start_utc"])
        starts[drift["machine_id"]] = min(starts.get(drift["machine_id"], start), start)
    if not starts:
        return np.zeros(len(frame), dtype=bool)
    begin = frame["machine_id"].map(starts)
    return (frame["end_ts"] >= begin).fillna(False).to_numpy(bool)


class _Eval:
    """The test partition and the metrics every interval method is scored with."""

    def __init__(self, test: pd.DataFrame, truth: pd.DataFrame, manifest, timezone, n_boot, seed):
        self.frame = test.reset_index(drop=True)
        merged = self.frame[["cycle_id"]].merge(truth, on="cycle_id", how="left", validate="1:1")
        self.y_true = merged["true_bore_dev_um"].to_numpy(float)
        self.measured = self.frame[TARGET].notna().to_numpy()
        self.y = self.frame[TARGET].to_numpy(float)
        self.machine = self.frame["machine_id"].to_numpy()
        self.after = _drift_flags(self.frame, manifest)
        self.blocks = _blocks(self.frame, timezone)
        self.n_boot, self.seed = n_boot, seed
        self.tolerance = manifest["config"]["quality"]["bore_tolerance_um"]

    def covered(self, lo, hi) -> tuple[np.ndarray, np.ndarray]:
        measured = (lo <= self.y) & (self.y <= hi)
        truth = (lo <= self.y_true) & (self.y_true <= hi)
        return measured, truth

    def summary(self, lo, hi, select=None) -> dict:
        """Coverage (measured parts, with block-bootstrap interval; simulated truth) and width."""
        select = np.ones(len(lo), dtype=bool) if select is None else select
        on_measured = select & self.measured
        covered_measured, covered_truth = self.covered(lo, hi)
        width = (hi - lo)[select]
        finite = np.isfinite(width)
        result = {
            "parts": int(select.sum()),
            "measured_parts": int(on_measured.sum()),
            "coverage_measured": float(covered_measured[on_measured].mean())
            if on_measured.any()
            else None,
            "coverage_truth": float(covered_truth[select].mean()) if select.any() else None,
            "mean_width_um": float(width[finite].mean()) if finite.any() else None,
            "infinite_intervals": int((~finite).sum()),
        }
        blocks = self.blocks[on_measured]
        if on_measured.any() and np.unique(blocks).size >= 2:
            ci = block_bootstrap_ci(
                lambda c: float(np.mean(c)),
                {"c": covered_measured[on_measured].astype(float)},
                blocks,
                n_boot=self.n_boot,
                seed=self.seed,
            )
            result["coverage_ci"] = {k: ci[k] for k in ("low", "high", "blocks")}
        return result


def _interval_text(summary: Mapping) -> str:
    ci = summary.get("coverage_ci")
    return f"[{ci['low']:.3f} ; {ci['high']:.3f}]" if ci else "—"


def _rolling(covered: np.ndarray, select: np.ndarray, window: int) -> np.ndarray:
    return (
        pd.Series(covered[select].astype(float))
        .rolling(window, min_periods=window)
        .mean()
        .to_numpy()
    )


def evaluate(
    base_report_path: str | Path,
    model_dir: str | Path | None = None,
    coverage: float = 0.9,
    gamma: float = 0.01,
    gamma_sensitivity: Sequence[float] = (0.005, 0.02, 0.05),
    n_boot: int = 1000,
    min_group_size: int = 30,
    rolling_window: int = 50,
):
    """Calibrate on the calibration partition, report on the test partition, once.

    ``base_report_path`` is the C10 report: it names the data directory and
    fixes the data fingerprint, which must match the data on disk. Returns
    ``(report, context)``; ``context`` carries what the figures need.
    """
    from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit
    from forge.evaluation.reports import read_report

    base_path = Path(base_report_path)
    base = read_report(base_path)
    sim_dir = Path(base.config["train"]["data"])
    model_dir = Path(model_dir or base_path.parent.parent / "models" / base_path.stem)
    manifest, features, measurements, events, truth = _load_inputs(sim_dir)
    fingerprint = _data_sha256(sim_dir, manifest)
    if fingerprint != base.data_sha256:
        raise ValueError(
            f"{sim_dir} ne correspond pas au rapport de base (empreinte {fingerprint[:12]} "
            f"au lieu de {base.data_sha256[:12]}) : régénérer le rapport tabulaire"
        )
    quality = manifest["config"]["quality"]
    timezone = manifest["config"]["calendar"]["timezone"]
    model = TabularQualityModel.load(model_dir)
    frame = _labelled(features, measurements, quality)
    calibration = frame[frame["partition"] == CALIBRATION]
    test = frame[frame["partition"] == "test"].reset_index(drop=True)
    context = _Eval(test, truth, manifest, timezone, n_boot, base.seed or 0)
    tolerance = quality["bore_tolerance_um"]

    started = time.perf_counter()
    intervals, wrappers, notes = {}, {}, []
    for method in METHODS:
        wrapper = ConformalWrapper(model, method, coverage, tolerance, min_group_size)
        try:
            wrapper.calibrate(calibration)
        except ValueError as error:
            notes.append(f"{method} : {error}")
            continue
        wrappers[method] = wrapper
        intervals[method] = wrapper.predict_interval(test)
    if "split" not in wrappers:
        raise ValueError("calibration impossible : " + " ; ".join(notes))
    split = wrappers["split"]
    point = model.predict(test)["pred_bore_dev_um"].to_numpy(float)
    alpha = 1.0 - coverage

    adaptive = {}
    for g in (gamma, *gamma_sensitivity):
        if g not in adaptive:
            lo, hi, aci = replay_adaptive(test, point, split.scores, alpha, g)
            adaptive[g] = (lo, hi, aci)
    lo, hi, aci = adaptive[gamma]
    intervals[f"aci (γ={gamma:g})"] = pd.DataFrame(
        {
            "cycle_id": test["cycle_id"],
            "lo_um": lo,
            "hi_um": hi,
            "state": conformity_state(lo, hi, tolerance),
        }
    )

    table, by_machine, by_drift, states = [], [], [], []
    details = {}
    for name, result in intervals.items():
        lo, hi = result["lo_um"].to_numpy(float), result["hi_um"].to_numpy(float)
        overall = context.summary(lo, hi)
        details[name] = {"overall": overall}
        table.append(
            {
                "méthode": name,
                "pièces mesurées": overall["measured_parts"],
                "couverture mesurées": overall["coverage_measured"],
                "IC 95 % couverture": _interval_text(overall),
                "couverture vérité": overall["coverage_truth"],
                "largeur moyenne (µm)": overall["mean_width_um"],
                "intervalles infinis": overall["infinite_intervals"],
            }
        )
        for machine in sorted(np.unique(context.machine)):
            part = context.summary(lo, hi, context.machine == machine)
            by_machine.append(
                {
                    "méthode": name,
                    "machine": machine,
                    "pièces mesurées": part["measured_parts"],
                    "couverture mesurées": part["coverage_measured"],
                    "IC 95 % couverture": _interval_text(part),
                    "largeur moyenne (µm)": part["mean_width_um"],
                }
            )
        for label, select in (("avant dérive", ~context.after), ("après dérive", context.after)):
            if not select.any():
                continue
            part = context.summary(lo, hi, select)
            by_drift.append(
                {
                    "méthode": name,
                    "groupe": label,
                    "pièces mesurées": part["measured_parts"],
                    "couverture mesurées": part["coverage_measured"],
                    "IC 95 % couverture": _interval_text(part),
                    "couverture vérité": part["coverage_truth"],
                    "largeur moyenne (µm)": part["mean_width_um"],
                }
            )
        out_of_band = np.abs(context.y_true) > tolerance
        for state in STATES:
            select = (result["state"] == state).to_numpy()
            states.append(
                {
                    "méthode": name,
                    "état": state,
                    "pièces": int(select.sum()),
                    "part des pièces": float(select.mean()),
                    "hors tolérance de cote (vérité)": float(out_of_band[select].mean())
                    if select.any()
                    else None,
                }
            )

    machine_drift = []
    for name, result in intervals.items():
        lo, hi = result["lo_um"].to_numpy(float), result["hi_um"].to_numpy(float)
        for machine in sorted(np.unique(context.machine)):
            for label, flag in (("avant dérive", False), ("après dérive", True)):
                select = (context.machine == machine) & (context.after == flag)
                if not (select & context.measured).any():
                    continue
                part = context.summary(lo, hi, select)
                machine_drift.append(
                    {
                        "méthode": name,
                        "machine": machine,
                        "groupe": label,
                        "pièces mesurées": part["measured_parts"],
                        "couverture mesurées": part["coverage_measured"],
                        "IC 95 % couverture": _interval_text(part),
                        "largeur moyenne (µm)": part["mean_width_um"],
                    }
                )

    sensitivity = []
    for g in (gamma, *gamma_sensitivity):
        lo, hi, _ = adaptive[g]
        for label, select in (("tout le test", None), ("après dérive", context.after)):
            if select is not None and not select.any():
                continue
            part = context.summary(lo, hi, select)
            sensitivity.append(
                {
                    "γ": g,
                    "rôle": "a priori (résultat)" if g == gamma else "sensibilité",
                    "groupe": label,
                    "couverture mesurées": part["coverage_measured"],
                    "largeur moyenne (µm)": part["mean_width_um"],
                    "intervalles infinis": part["infinite_intervals"],
                }
            )

    aci_name = f"aci (γ={gamma:g})"
    delta = None
    if context.measured.any() and np.unique(context.blocks[context.measured]).size >= 2:
        c_aci, _ = context.covered(
            intervals[aci_name]["lo_um"].to_numpy(float),
            intervals[aci_name]["hi_um"].to_numpy(float),
        )
        c_split, _ = context.covered(
            intervals["split"]["lo_um"].to_numpy(float), intervals["split"]["hi_um"].to_numpy(float)
        )
        delta = block_bootstrap_ci(
            lambda a, b: float(np.mean(a - b)),
            {
                "a": c_aci[context.measured].astype(float),
                "b": c_split[context.measured].astype(float),
            },
            context.blocks[context.measured],
            n_boot=n_boot,
            seed=context.seed,
        )

    elapsed = time.perf_counter() - started
    calibration_info = {
        method: {
            "measured_parts": int(len(wrapper.scores)),
            "quantile_um": wrapper.quantile,
            "group_quantiles_um": wrapper.group_quantiles,
            "group_sizes": wrapper.group_sizes,
            "min_group_size": min_group_size,
        }
        for method, wrapper in wrappers.items()
    }
    report = ReportEnvelope(
        source=Source.SIM,
        data_sha256=base.data_sha256,
        seed=base.seed,
        git_commit=current_git_commit(),
        versions=collect_versions(),
        config={
            "scenario": manifest["scenario"],
            "quality": quality,
            "base_report": base_path.name,
            "base_git_commit": base.git_commit,
            "coverage": coverage,
            "gamma": gamma,
            "gamma_sensitivity": list(gamma_sensitivity),
            "gamma_note": "γ fixé a priori, jamais ajusté sur le test ; la sensibilité est descriptive",
            "n_boot": n_boot,
            "bootstrap_blocks": "machine x poste (jour local, matin/après-midi)",
            "drift_flag": "après le début de la première dérive de procédé de la machine (manifeste)",
        },
        partitions=dict(manifest["splits"]),
        metrics={
            "table": table,
            "drift_table": by_drift,
            "machine_table": by_machine,
            "machine_drift_table": machine_drift,
            "states_table": states,
            "gamma_table": sensitivity,
            "aci_minus_split_coverage_ci": delta,
            "calibration": calibration_info,
            "notes": notes,
            "test_blocks": int(np.unique(context.blocks).size),
            "details": details,
            "elapsed_seconds": elapsed,
        },
        limitations=[
            "Évaluation sur vérité simulée (SIM) ; la couverture visée est celle de la cote mesurée "
            "(bruit de jauge compris), la couverture « vérité » est indicative.",
            "La couverture est marginale (part de pièces sur le long terme), pas une probabilité "
            "par pièce ; elle suppose l'échangeabilité, que la dérive détruit.",
            f"Calibration sur {calibration_info['split']['measured_parts']} pièces mesurées "
            "de la partition calibration : couverture de chaque intervalle variable d'un tirage "
            "de calibration à l'autre.",
            f"Intervalles bootstrap sur {int(np.unique(context.blocks).size)} blocs machine x poste : "
            "indicatifs ; la dérive de procédé ne couvre qu'une partie du test.",
            "ACI : mesures reçues avec retard (mise à jour avec l'intervalle émis à l'époque) ; "
            "la garantie à long terme de l'article suppose un retour immédiat.",
            "Les états ne portent que sur la tolérance de cote, pas sur la circularité ni le Ra.",
        ],
    )
    context.rolling = {}
    series = {
        name: result for name, result in intervals.items() if name in {"split", "cqr", aci_name}
    }
    for name, result in series.items():
        covered, _ = context.covered(
            result["lo_um"].to_numpy(float), result["hi_um"].to_numpy(float)
        )
        context.rolling[name] = covered
    context.aci_name, context.window = aci_name, rolling_window
    context.manifest = manifest
    context.coverage = coverage
    return report, context, wrappers, model


# ====================================================================== figure


def plot_rolling_coverage(context: _Eval, path: str | Path):
    """Coverage over a sliding window of measured parts, per machine, with drift starts."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    colors = {"split": "#257de0", "cqr": "#f47230", context.aci_name: "#00b894"}
    ink, muted = "#191919", "#666666"
    machines = sorted(np.unique(context.machine))
    figure, axes = plt.subplots(
        len(machines), 1, figsize=(9, 2.3 * len(machines) + 0.9), sharex=True
    )
    axes = np.atleast_1d(axes)
    starts = {}
    for drift in context.manifest.get("drifts", []):
        starts.setdefault(drift["machine_id"], []).append(drift)
    window = (context.frame["end_ts"].min(), context.frame["end_ts"].max())
    for axis, machine in zip(axes, machines, strict=True):
        select = (context.machine == machine) & context.measured
        times = context.frame["end_ts"][select]
        for name, covered in context.rolling.items():
            axis.plot(
                times,
                _rolling(covered, select, context.window),
                lw=1.3,
                color=colors[name],
                label=name,
            )
        axis.axhline(context.coverage, color=muted, lw=0.8, ls="--")
        earlier = []
        for drift in starts.get(machine, []):
            start = pd.Timestamp(drift["start_utc"])
            if start < window[0]:
                earlier.append(drift["type"])
                continue
            axis.axvline(start, color=ink, lw=0.8, ls=":")
            axis.annotate(
                drift["type"],
                (start, 0.52),
                fontsize=7,
                color=muted,
                rotation=90,
                va="bottom",
                ha="right",
            )
        if earlier:
            axis.text(
                0.01,
                0.06,
                "dérive déjà en cours au début du test : " + ", ".join(earlier),
                transform=axis.transAxes,
                fontsize=7,
                color=muted,
            )
        axis.set_xlim(*window)
        axis.set_ylim(0.5, 1.02)
        axis.set_ylabel(f"{machine}\ncouverture", fontsize=8, color=muted)
        axis.grid(axis="y", color="#e6e6e6", lw=0.6)
        axis.tick_params(labelsize=8, colors=muted)
        for side in ("top", "right"):
            axis.spines[side].set_visible(False)
    handles, labels = axes[0].get_legend_handles_labels()
    figure.legend(
        handles,
        labels,
        loc="upper right",
        bbox_to_anchor=(1, 0.955),
        ncols=3,
        frameon=False,
        fontsize=9,
    )
    figure.suptitle(
        f"Source SIM · couverture glissante ({context.window} pièces mesurées) sur le test ; "
        f"tirets : cible {context.coverage:.0%}, pointillés : début de dérive",
        x=0.01,
        ha="left",
        fontsize=9,
        color=ink,
    )
    figure.tight_layout(rect=(0, 0, 1, 0.91))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=110)
    plt.close(figure)
    return path


# ====================================================================== CLI


def _cli_conformal(args) -> int:
    from forge.evaluation.reports import write_report

    started = time.perf_counter()
    try:
        sensitivity = [float(g) for g in args.gamma_sensitivity.split(",") if g]
        report, context, wrappers, _ = evaluate(
            args.base,
            args.model_dir,
            args.coverage,
            args.gamma,
            sensitivity,
            args.n_boot,
            args.min_group_size,
        )
    except (OSError, ValueError) as error:
        print(f"forge train conformal : {error}", file=sys.stderr)
        return 2
    out = Path(args.out)
    write_report(report, out)
    for method, wrapper in wrappers.items():
        wrapper.save(out.parent.parent / "models" / out.stem / method)
    if args.figures:
        plot_rolling_coverage(
            context, Path(args.figures) / f"coverage_{report.config['scenario']}.png"
        )
    print(f"{out} ({time.perf_counter() - started:.1f} s)")
    return 0


def register(subparsers):
    run = train_commands(subparsers).add_parser(
        "conformal", help="intervalles de prédiction conformes (SIM)"
    )
    run.add_argument("--base", required=True, help="rapport tabulaire C10 (JSON)")
    run.add_argument("--out", required=True, help="rapport JSON (ReportEnvelope)")
    run.add_argument("--model-dir", help="modèle tabulaire (défaut : ../models/<rapport de base>)")
    run.add_argument("--coverage", type=float, default=0.9, help="couverture cible")
    run.add_argument("--gamma", type=float, default=0.01, help="pas d'ACI, fixé a priori")
    run.add_argument("--gamma-sensitivity", default="0.005,0.02,0.05")
    run.add_argument("--n-boot", type=int, default=1000)
    run.add_argument("--min-group-size", type=int, default=30)
    run.add_argument("--figures", help="dossier de la figure PNG (matplotlib, extra dev)")
    run.set_defaults(func=_cli_conformal)
