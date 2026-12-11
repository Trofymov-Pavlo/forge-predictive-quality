"""Business baselines: quality predictors, SPC detection, current practice.

Predictors follow the common interface of ARCHITECTURE.md:
``fit(train_frame, validation_frame)``, ``predict(frame) -> DataFrame[cycle_id,
pred_bore_dev_um, p_nonconforming]``, ``save(dir)``, ``load(dir)``. Frames are
C08 feature rows; training rows carry the **measured** ``bore_dev_um`` of the
sampled parts (as in a workshop). ``truth/`` is read by ``evaluate`` only.

``p_nonconforming`` is a ranking score: the probability that a normal with the
predicted mean and the train residual sigma falls outside the bore tolerance.
It covers the bore tolerance only (roundness and Ra are not predicted by these
baselines) and is not calibrated unless shown otherwise.
"""

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

TARGET = "bore_dev_um"


def p_outside(pred, sigma: float, tolerance: float) -> np.ndarray:
    pred = np.asarray(pred, dtype=np.float64)
    return stats.norm.sf((tolerance - pred) / sigma) + stats.norm.cdf((-tolerance - pred) / sigma)


class _Predictor:
    name = "base"

    def __init__(self, tolerance_um: float = 8.0):
        self.tolerance_um = float(tolerance_um)
        self.machine_mean: dict[str, float] = {}
        self.global_mean = float("nan")
        self.sigma = float("nan")

    # -- to override
    def _fit_point(self, train: pd.DataFrame):
        pass

    def _point(self, frame: pd.DataFrame) -> np.ndarray:
        raise NotImplementedError

    def _state(self) -> dict:
        return {}

    def _set_state(self, state: dict):
        pass

    # -- common
    def _fallback(self, frame: pd.DataFrame) -> np.ndarray:
        return frame["machine_id"].map(self.machine_mean).fillna(self.global_mean).to_numpy(float)

    def fit(self, train_frame: pd.DataFrame, validation_frame: pd.DataFrame | None = None):
        train = train_frame[train_frame[TARGET].notna()]
        if train.empty:
            raise ValueError("aucune pièce mesurée dans train")
        self.global_mean = float(train[TARGET].mean())
        self.machine_mean = {
            k: float(v) for k, v in train.groupby("machine_id")[TARGET].mean().items()
        }
        self._fit_point(train)
        residual = train[TARGET].to_numpy(float) - self._predict_point(train)
        self.sigma = float(np.sqrt(np.mean(residual**2)))
        return self

    def _predict_point(self, frame: pd.DataFrame) -> np.ndarray:
        point = self._point(frame)
        return np.where(np.isnan(point), self._fallback(frame), point)

    def predict(self, frame: pd.DataFrame) -> pd.DataFrame:
        pred = self._predict_point(frame)
        return pd.DataFrame(
            {
                "cycle_id": frame["cycle_id"].to_numpy(),
                "pred_bore_dev_um": pred,
                "p_nonconforming": p_outside(pred, self.sigma, self.tolerance_um),
            }
        )

    def save(self, directory: str | Path) -> Path:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        state = {
            "name": self.name,
            "tolerance_um": self.tolerance_um,
            "machine_mean": self.machine_mean,
            "global_mean": self.global_mean,
            "sigma": self.sigma,
            **self._state(),
        }
        path = directory / f"{self.name}.json"
        path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        return path

    @classmethod
    def load(cls, directory: str | Path):
        state = json.loads((Path(directory) / f"{cls.name}.json").read_text(encoding="utf-8"))
        model = cls(state["tolerance_um"])
        model.machine_mean, model.global_mean, model.sigma = (
            state["machine_mean"],
            state["global_mean"],
            state["sigma"],
        )
        model._set_state(state)
        return model


class MeanPredictor(_Predictor):
    """Train mean of the measured deviation, per machine."""

    name = "mean"

    def _point(self, frame):
        return self._fallback(frame)


class PersistencePredictor(_Predictor):
    """Last measurement of the machine available at end_ts (train mean before any)."""

    name = "persistence"

    def _point(self, frame):
        return frame["last_meas_bore_um_1"].to_numpy(float)


class WearTrendPredictor(_Predictor):
    """Last measurement + offset change since it + wear slope x parts since it.

    The slope (µm per part, per machine) is the least-squares drift of the
    measured deviation between successive parts of the same insert, estimated
    on train. When the insert was changed since the last measurement, the
    prediction is the train level of a new insert (per machine) + active offset
    + slope x parts since the change.
    """

    name = "wear_trend"

    def __init__(self, tolerance_um: float = 8.0):
        super().__init__(tolerance_um)
        self.slope: dict[str, float] = {}
        self.new_insert_level: dict[str, float] = {}

    def _fit_point(self, train):
        same = train[train["last_meas_same_insert"] == 1]
        residual = (
            same[TARGET] - same["last_meas_bore_um_1"] - same["offset_change_since_last_meas_um"]
        )
        x = same["last_meas_parts_ago"]
        for machine in train["machine_id"].unique():
            mask = same["machine_id"] == machine
            denominator = float((x[mask] ** 2).sum())
            self.slope[machine] = (
                float((x[mask] * residual[mask]).sum() / denominator) if denominator else 0.0
            )
        level = (
            train[TARGET]
            - train["setpoint_offset_um"]
            - train["machine_id"].map(self.slope) * train["parts_since_tool_change"]
        )
        self.new_insert_level = {
            k: float(v) for k, v in level.groupby(train["machine_id"]).mean().items()
        }

    def _point(self, frame):
        slope = frame["machine_id"].map(self.slope).fillna(0.0).to_numpy(float)
        same = frame["last_meas_same_insert"].to_numpy(float) == 1
        continued = (
            frame["last_meas_bore_um_1"].to_numpy(float)
            + frame["offset_change_since_last_meas_um"].to_numpy(float)
            + slope * frame["last_meas_parts_ago"].to_numpy(float)
        )
        fresh = (
            frame["machine_id"].map(self.new_insert_level).to_numpy(float)
            + frame["setpoint_offset_um"].to_numpy(float)
            + slope * frame["parts_since_tool_change"].to_numpy(float)
        )
        return np.where(same, continued, fresh)

    def _state(self):
        return {"slope": self.slope, "new_insert_level": self.new_insert_level}

    def _set_state(self, state):
        self.slope, self.new_insert_level = state["slope"], state["new_insert_level"]


PREDICTORS = (MeanPredictor, PersistencePredictor, WearTrendPredictor)


# ====================================================================== evaluation


def _load_inputs(sim_dir: Path):
    from forge.evaluation.splits import bounds_from_manifest, temporal_split
    from forge.features.build import build_features

    manifest = json.loads((sim_dir / "manifest.json").read_text(encoding="utf-8"))
    features, _ = build_features(sim_dir / "curated")
    features["partition"] = temporal_split(
        features["end_ts"], bounds_from_manifest(manifest)
    ).to_numpy()
    measurements = pd.read_parquet(sim_dir / "curated" / "measurements.parquet")
    events = pd.read_parquet(sim_dir / "curated" / "events.parquet")
    truth = pd.read_parquet(sim_dir / "truth" / "truth.parquet")  # evaluation only
    return manifest, features, measurements, events, truth


def _blocks(frame: pd.DataFrame, timezone: str) -> np.ndarray:
    """Machine x local shift (date + morning/afternoon): the bootstrap block."""
    local = frame["end_ts"].dt.tz_convert(timezone)
    return (
        frame["machine_id"]
        + "|"
        + local.dt.strftime("%Y-%m-%d")
        + (local.dt.hour >= 14).map({True: "|pm", False: "|am"})
    ).to_numpy()


def _safe(function):
    def wrapped(**arrays):
        try:
            return function(**arrays)
        except ValueError:
            return float("nan")

    return wrapped


def _classification(y, scores, threshold):
    """Classification metrics, or an explicit note when the labels have no positive."""
    from forge.evaluation.metrics import classification_metrics

    y = np.asarray(y, dtype=int)
    if y.sum() == 0:
        return {
            "n": int(y.size),
            "positives": 0,
            "undefined": "aucun positif : métriques indéfinies",
        }
    return classification_metrics(y, scores, threshold=threshold)


def _labelled(features, measurements, quality):
    ok = measurements[measurements["gauge_status"] == "ok"]
    frame = features.merge(
        ok[["cycle_id", TARGET, "roundness_um", "ra_um", "measured_ts"]], on="cycle_id", how="left"
    )
    frame["nonconforming_measured"] = (
        (frame[TARGET].abs() > quality["bore_tolerance_um"])
        | (frame["roundness_um"] > quality["roundness_max_um"])
        | (frame["ra_um"] > quality["ra_max_um"])
    ).where(frame[TARGET].notna())
    return frame


def evaluate_predictors(frame, truth, quality, timezone, n_boot=1000, seed=0):
    from forge.evaluation.metrics import (
        average_precision,
        block_bootstrap_ci,
        regression_metrics,
    )
    from forge.evaluation.thresholds import choose_threshold

    train = frame[frame["partition"] == "train"]
    validation = frame[frame["partition"] == "validation"]
    test = frame[frame["partition"] == "test"].merge(truth, on="cycle_id")
    measured_test = test[test[TARGET].notna()]
    rows, details = [], {}
    for cls in PREDICTORS:
        model = cls(quality["bore_tolerance_um"]).fit(train, validation)
        val_measured = validation[validation[TARGET].notna()]
        val_pred = model.predict(val_measured)
        threshold = choose_threshold(
            val_measured["nonconforming_measured"].astype(int).to_numpy(),
            val_pred["p_nonconforming"].to_numpy(),
        )
        pred = model.predict(test)
        y_truth = (~test["conforming"]).astype(int).to_numpy()
        score = pred["p_nonconforming"].to_numpy()
        blocks = _blocks(test, timezone)
        mae_ci = block_bootstrap_ci(
            lambda y, p: float(np.mean(np.abs(y - p))),
            {
                "y": test["true_bore_dev_um"].to_numpy(float),
                "p": pred["pred_bore_dev_um"].to_numpy(),
            },
            blocks,
            n_boot=n_boot,
            seed=seed,
        )
        if y_truth.sum():
            pr_ci = block_bootstrap_ci(
                _safe(lambda y, s: average_precision(y, s)),
                {"y": y_truth, "s": score},
                blocks,
                n_boot=n_boot,
                seed=seed,
            )
        else:
            pr_ci = {"estimate": float("nan"), "low": float("nan"), "high": float("nan")}
            pr_ci["note"] = "aucun positif"
        measured_pred = pred.set_index("cycle_id").loc[measured_test["cycle_id"]]
        details[model.name] = {
            "params": json.loads(json.dumps({**model._state(), "sigma": model.sigma})),
            "threshold_validation": threshold,
            "measured_parts": {
                "regression": regression_metrics(
                    measured_test[TARGET],
                    measured_pred["pred_bore_dev_um"],
                    measured_test["machine_id"],
                ),
                "classification": _classification(
                    measured_test["nonconforming_measured"].astype(int),
                    measured_pred["p_nonconforming"],
                    threshold=threshold,
                ),
            },
            "simulated_truth_all_parts": {
                "regression": regression_metrics(
                    test["true_bore_dev_um"], pred["pred_bore_dev_um"], test["machine_id"]
                ),
                "classification": _classification(y_truth, score, threshold),
                "mae_ci": mae_ci,
                "pr_auc_ci": pr_ci,
            },
        }
        rows.append(
            {
                "modèle": model.name,
                "MAE mesurées (µm)": details[model.name]["measured_parts"]["regression"]["mae"],
                "MAE vérité (µm)": mae_ci["estimate"],
                "IC 95 % MAE": f"[{mae_ci['low']:.2f} ; {mae_ci['high']:.2f}]",
                "PR-AUC vérité": pr_ci["estimate"],
                "IC 95 % PR-AUC": f"[{pr_ci['low']:.3f} ; {pr_ci['high']:.3f}]",
                "rappel au seuil (vérité)": details[model.name]["simulated_truth_all_parts"][
                    "classification"
                ]
                .get("at_threshold", {})
                .get("recall", float("nan")),
            }
        )
    return rows, details, int(np.unique(_blocks(test, timezone)).size)


def evaluate_current_practice(frame, truth, events, timezone, n_boot=1000, seed=0):
    from forge.evaluation.metrics import block_bootstrap_ci

    test = frame[frame["partition"] == "test"].merge(truth, on="cycle_id")
    nonconforming = ~test["conforming"].to_numpy(bool)
    detected = nonconforming & (test["nonconforming_measured"] == True).to_numpy(bool)  # noqa: E712
    false_reject = ~nonconforming & (test["nonconforming_measured"] == True).to_numpy(bool)  # noqa: E712
    start, end = test["end_ts"].min(), test["end_ts"].max()
    window = events[(events["ts"] >= start) & (events["ts"] <= end)]
    blocks = _blocks(test, timezone)
    delivered_ci = block_bootstrap_ci(
        lambda d: float(np.mean(d)),
        {"d": (nonconforming & ~detected).astype(float)},
        blocks,
        n_boot=n_boot,
        seed=seed,
    )
    return {
        "parts": int(len(test)),
        "nonconforming_produced": int(nonconforming.sum()),
        "nonconforming_detected_by_sampling": int(detected.sum()),
        "nonconforming_delivered": int((nonconforming & ~detected).sum()),
        "conforming_rejected_by_gauge": int(false_reject.sum()),
        "measured_parts": int(test[TARGET].notna().sum()),
        "delivered_rate_ci": delivered_ci,
        "insert_changes": int((window["event_type"] == "tool_change").sum()),
        "offset_corrections": int((window["event_type"] == "offset_correction").sum()),
    }


def _spc_series(measurements, features):
    ok = measurements[measurements["gauge_status"] == "ok"].merge(
        features[["cycle_id", "machine_id", "partition"]], on="cycle_id"
    )
    return ok.sort_values(["machine_id", "measured_ts", "measurement_id"])


def _alarm_rate(series, kind, phases, limit):
    from forge.monitoring.spc import make_chart

    alarms = total = 0
    for machine, group in series.groupby("machine_id"):
        _, flags = make_chart(kind, phases[machine], limit).run(group[TARGET])
        alarms, total = alarms + int(flags.sum()), total + len(flags)
    return alarms / total if total else float("nan")


def evaluate_spc(frame, measurements, manifest, target_alarm_rate=0.01):
    """Limits on train (phase I), limit multiplier on validation, detection after validation."""
    from forge.monitoring.spc import LIMIT_GRID, LIMIT_PARAMETER, make_chart, phase_one

    series = _spc_series(measurements, frame)
    train = series[series["partition"] == "train"]
    phases, skipped = {}, {}
    for machine, group in train.groupby("machine_id"):
        try:
            phases[machine] = phase_one(group[TARGET])
        except ValueError as error:  # too few train measurements: no chart, said so
            skipped[machine] = str(error)
    series = series[series["machine_id"].isin(list(phases))]
    validation = series[series["partition"] == "validation"]
    monitored = series[series["partition"].isin(["calibration", "test"])]
    drifts = [d for d in manifest.get("drifts", [])]
    starts = {(d["machine_id"], d["type"]): pd.Timestamp(d["start_utc"]) for d in drifts}
    bore_faults = [
        d for d in drifts if d["type"] != "sensor_frozen" and d["type"] != "sensor_dropout"
    ]
    fault_start = {d["machine_id"]: pd.Timestamp(d["start_utc"]) for d in bore_faults}
    cycles = frame[["machine_id", "end_ts"]]
    result = {
        "phase_one": {m: vars(p) for m, p in phases.items()},
        "machines_without_chart": skipped,
        "target_validation_alarm_rate": target_alarm_rate,
        "charts": {},
    }
    for kind in LIMIT_PARAMETER:
        limit = next(
            (
                v
                for v in LIMIT_GRID[kind]
                if _alarm_rate(validation, kind, phases, v) <= target_alarm_rate
            ),
            LIMIT_GRID[kind][-1],
        )
        alarms_out, measurements_out, delays = 0, 0, []
        for machine, group in monitored.groupby("machine_id"):
            _, flags = make_chart(kind, phases[machine], limit).run(group[TARGET])
            in_fault = group["measured_ts"] >= fault_start.get(
                machine, pd.Timestamp.max.tz_localize("UTC")
            )
            alarms_out += int(flags[~in_fault.to_numpy()].sum())
            measurements_out += int((~in_fault).sum())
            for fault in bore_faults:
                if fault["machine_id"] != machine:
                    continue
                start = starts[(machine, fault["type"])]
                after = (group["measured_ts"] >= start).to_numpy()
                hits = group["measured_ts"][after & flags]
                entry = {
                    "machine_id": machine,
                    "fault": fault["type"],
                    "start_utc": start.isoformat(),
                }
                if hits.empty:
                    entry.update(detected=False)
                else:
                    alarm = hits.iloc[0]
                    produced = cycles[
                        (cycles["machine_id"] == machine)
                        & (cycles["end_ts"] >= start)
                        & (cycles["end_ts"] <= alarm)
                    ]
                    entry.update(
                        detected=True,
                        alarm_utc=alarm.isoformat(),
                        delay_min=(alarm - start).total_seconds() / 60,
                        delay_parts=int(len(produced)),
                    )
                delays.append(entry)
        result["charts"][kind] = {
            "limit_parameter": LIMIT_PARAMETER[kind],
            "limit": float(limit),
            "validation_alarm_rate": _alarm_rate(validation, kind, phases, limit),
            "monitored_false_alarm_rate": alarms_out / measurements_out
            if measurements_out
            else float("nan"),
            "monitored_measurements_outside_faults": measurements_out,
            "detections": delays,
        }
    return result


def _data_sha256(sim_dir: Path, manifest: dict) -> str:
    import hashlib

    from forge.contracts import fingerprint

    digest = hashlib.sha256(manifest["config_sha256"].encode())
    for name in ("cycles", "measurements", "events"):
        digest.update(
            fingerprint(pd.read_parquet(sim_dir / "curated" / f"{name}.parquet"), name).encode()
        )
    return digest.hexdigest()


def evaluate(sim_dir: str | Path, n_boot: int = 1000, seed: int = 0):
    from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit

    sim_dir = Path(sim_dir)
    manifest, features, measurements, events, truth = _load_inputs(sim_dir)
    quality = manifest["config"]["quality"]
    timezone = manifest["config"]["calendar"]["timezone"]
    frame = _labelled(features, measurements, quality)
    rows, details, n_blocks = evaluate_predictors(frame, truth, quality, timezone, n_boot, seed)
    practice = evaluate_current_practice(frame, truth, events, timezone, n_boot, seed)
    spc = evaluate_spc(frame, measurements, manifest)
    return ReportEnvelope(
        source=Source.SIM,
        data_sha256=_data_sha256(sim_dir, manifest),
        seed=seed,
        git_commit=current_git_commit(),
        versions=collect_versions(),
        config={
            "scenario": manifest["scenario"],
            "quality": quality,
            "n_boot": n_boot,
            "bootstrap_blocks": "machine x poste (jour local, matin/après-midi)",
            "threshold_costs": {
                "false_negative": 10.0,
                "false_positive": 1.0,
                "note": "hypothétiques",
            },
        },
        partitions={name: manifest["splits"][name] for name in manifest["splits"]},
        metrics={
            "table": rows,
            "predictors": details,
            "test_blocks": n_blocks,
            "current_practice_test": practice,
            "spc": spc,
        },
        limitations=[
            "Évaluation sur vérité simulée (SIM) : la vérité de chaque pièce n'existe pas en atelier.",
            "p_nonconforming couvre la tolérance de cote seulement ; ce n'est pas une probabilité calibrée.",
            f"Intervalles bootstrap sur {n_blocks} blocs machine x poste : peu de blocs, intervalles indicatifs.",
            "SPC : multiplicateur de limite choisi sur validation pour un taux d'alarme cible ; "
            "délais mesurés après la validation (calibration et test), fautes connues du manifeste ; "
            "le délai en minutes compte aussi les heures sans production (nuits, dimanches).",
            "La pente d'usure est estimée sur train par machine, pas en ligne par plaquette.",
        ],
    )


# ====================================================================== CLI


def _cli_evaluate(args) -> int:
    from forge.evaluation.reports import write_report

    started = time.perf_counter()
    try:
        report = evaluate(args.data, n_boot=args.n_boot, seed=args.seed)
    except FileNotFoundError as error:
        print(f"{args.data}: {error}", file=sys.stderr)
        return 2
    write_report(report, args.out)
    print(f"{args.out} ({time.perf_counter() - started:.1f} s)")
    return 0


def register(subparsers):
    parser = subparsers.add_parser(
        "baselines", help="baselines métier : prédicteurs, SPC, pratique actuelle"
    )
    commands = parser.add_subparsers(dest="baselines_command", metavar="<action>", required=True)
    run = commands.add_parser("evaluate", help="rapport des baselines sur un scénario simulé")
    run.add_argument(
        "--data", required=True, help="dossier du scénario (manifest.json, curated/, truth/)"
    )
    run.add_argument("--out", required=True, help="rapport JSON (ReportEnvelope)")
    run.add_argument("--n-boot", type=int, default=1000)
    run.add_argument("--seed", type=int, default=0)
    run.set_defaults(func=_cli_evaluate)
