"""Virtual metrology on tabular features with scikit-learn (card C10). Source: SIM.

For every cycle, before any measurement: bore deviation (regression) and a
non-conformity score (classification), from the C08 feature rows.

``TabularQualityModel`` follows the common interface of ARCHITECTURE.md. All
fitting (imputation and scaling included) uses the measured parts of ``train``;
hyper-parameters, the regressor family and the score source are chosen on the
measured parts of ``validation``. ``truth/`` is read by ``evaluate`` only.

``p_nonconforming`` is a ranking score, not a calibrated probability. It comes
either from the gradient-boosting classifier (all three quality criteria) or
from the regression (bore tolerance only), whichever ranks validation better.

``save``/``load`` use joblib (pickle): load only artifacts you produced.
"""

import itertools
import json
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from pydantic import Field, ValidationError, field_validator
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from forge.config import Strict
from forge.evaluation.metrics import (
    average_precision,
    block_bootstrap_ci,
    regression_metrics,
)
from forge.evaluation.thresholds import choose_threshold
from forge.features.metadata import CONTEXT, FEATURE_GROUPS, LAGGED, SIGNAL
from forge.models.baselines import (
    PREDICTORS,
    TARGET,
    _blocks,
    _classification,
    _data_sha256,
    _labelled,
    _load_inputs,
    _safe,
    p_outside,
)

ALL_GROUPS = (SIGNAL, CONTEXT, LAGGED)
ABLATION = {
    "signal seul": (SIGNAL,),
    "contexte seul": (CONTEXT,),
    "contexte + mesures retardées": (CONTEXT, LAGGED),
    "signal + contexte + mesures retardées": ALL_GROUPS,
}
LABEL = "nonconforming_measured"
CLASSIFIER, REGRESSION = "classifier", "regression"


def nonconforming_label(frame: pd.DataFrame, quality: Mapping) -> pd.Series:
    """1.0 non-conforming, 0.0 conforming, NaN unknown, from the **measured** columns.

    A part is non-conforming as soon as one measured criterion is violated.
    Otherwise it is conforming if its bore was measured: roundness or Ra absent
    means "not controlled on this part" (the control plan measures Ra on one
    controlled part in five), and the part is accepted on what was controlled,
    as in a workshop. Without a bore value and without any violation the label is
    unknown. Consequence: some parts out on Ra only are labelled conforming.
    """
    violated = (
        (frame[TARGET].abs() > quality["bore_tolerance_um"])
        | (frame["roundness_um"] > quality["roundness_max_um"])
        | (frame["ra_um"] > quality["ra_max_um"])
    )
    label = pd.Series(np.nan, index=frame.index, name=LABEL)
    label[frame[TARGET].notna()] = 0.0
    label[violated] = 1.0
    return label


def default_grid() -> dict:
    return {
        "ridge": {"alpha": [0.1, 1.0, 10.0, 100.0]},
        "hgb": {
            "learning_rate": [0.03, 0.1],
            "max_leaf_nodes": [7, 15],
            "min_samples_leaf": [20, 50],
            "max_iter": [150, 400],
        },
        "classifier": {
            "learning_rate": [0.03, 0.1],
            "max_leaf_nodes": [7, 15],
            "min_samples_leaf": [20],
            "max_iter": [100],
        },
    }


def _combinations(space: Mapping[str, Sequence]) -> list[dict]:
    names = list(space)
    return [dict(zip(names, v, strict=True)) for v in itertools.product(*space.values())]


def _ridge(params):
    return make_pipeline(
        SimpleImputer(strategy="median", add_indicator=True, keep_empty_features=True),
        StandardScaler(),
        Ridge(**params),
    )


def _hgb(params, seed, **extra):
    # early_stopping off: it would draw a random internal split from train.
    return HistGradientBoostingRegressor(early_stopping=False, random_state=seed, **params, **extra)


def _hgb_classifier(params, seed):
    return HistGradientBoostingClassifier(early_stopping=False, random_state=seed, **params)


class TabularQualityModel:
    """Ridge and gradient boosting; the better one on validation is the predictor."""

    name = "tabular"

    def __init__(
        self,
        quality: Mapping,
        groups: Sequence[str] = ALL_GROUPS,
        grid: Mapping | None = None,
        seed: int = 0,
        time_budget_s: float = 120.0,
        quantiles: Sequence[float] = (0.05, 0.5, 0.95),
    ):
        unknown = set(groups) - set(FEATURE_GROUPS)
        if unknown:
            raise ValueError(f"groupes de variables inconnus : {sorted(unknown)}")
        self.quality = dict(quality)
        self.groups = tuple(groups)
        self.grid = dict(grid or default_grid())
        self.seed = int(seed)
        self.time_budget_s = float(time_budget_s)
        self.quantiles = tuple(quantiles)
        self.machines: list[str] = []
        self.dropped_columns: list[str] = []
        self.feature_names: list[str] = []

    # ------------------------------------------------------------------ inputs

    def design(self, frame: pd.DataFrame) -> pd.DataFrame:
        """Model inputs: the C08 features of ``groups``, selected by name, nothing else.

        The machine identity (one column per machine seen at fit) goes with the
        context group. Columns without any value in train are left out.
        """
        names = [n for g in self.groups for n in FEATURE_GROUPS[g]]
        x = frame[names].astype("float64")
        if CONTEXT in self.groups:
            for machine in self.machines:
                x[f"machine_{machine}"] = (frame["machine_id"] == machine).astype("float64")
        return x.drop(columns=self.dropped_columns)

    # ------------------------------------------------------------------ fit

    def fit(self, train_frame: pd.DataFrame, validation_frame: pd.DataFrame):
        started = time.perf_counter()
        train = train_frame[train_frame[TARGET].notna()]
        validation = validation_frame[validation_frame[TARGET].notna()]
        if train.empty or validation.empty:
            raise ValueError("pièces mesurées requises dans train et dans validation")
        self.machines = sorted(train["machine_id"].unique())
        # A column without any value (sensor absent from train) cannot be binned: drop it.
        # Judged on the rows the classifier sees, a subset of the regression rows.
        labelled = train[nonconforming_label(train, self.quality).notna()]
        self.dropped_columns = []
        x_all = self.design(labelled if len(labelled) else train)
        self.dropped_columns = [c for c in x_all.columns if x_all[c].isna().all()]
        x_train, x_val = self.design(train), self.design(validation)
        self.feature_names = list(x_train.columns)
        y_train = train[TARGET].to_numpy(float)
        y_val = validation[TARGET].to_numpy(float)
        self.candidates, self.skipped_candidates = [], 0

        self.regressors, self.params, self.sigma, best_mae = {}, {}, {}, {}
        for family, factory in (("ridge", _ridge), ("hgb", lambda p: _hgb(p, self.seed))):
            for params in _combinations(self.grid[family]):
                if family in best_mae and self._over_budget(started):
                    self.skipped_candidates += 1
                    continue
                begin = time.perf_counter()
                model = factory(params).fit(x_train, y_train)
                mae = float(np.mean(np.abs(model.predict(x_val) - y_val)))
                self._record(family, params, "validation_mae_um", mae, begin)
                if mae < best_mae.get(family, np.inf):
                    best_mae[family], self.regressors[family] = mae, model
                    self.params[family] = params
            residual = y_train - self.regressors[family].predict(x_train)
            self.sigma[family] = float(np.sqrt(np.mean(residual**2)))
        self.regressor_name = min(best_mae, key=best_mae.get)
        self.validation_mae = best_mae

        self._fit_classifier(train, validation, started)

        self.quantile_models = {
            q: _hgb(self.params["hgb"], self.seed, loss="quantile", quantile=q).fit(
                x_train, y_train
            )
            for q in self.quantiles
        }
        self.fit_seconds = time.perf_counter() - started
        return self

    def _over_budget(self, started: float) -> bool:
        return time.perf_counter() - started > self.time_budget_s

    def _record(self, family, params, metric, value, begin):
        self.candidates.append(
            {
                "family": family,
                "params": params,
                metric: value,
                "fit_seconds": time.perf_counter() - begin,
            }
        )

    def _fit_classifier(self, train, validation, started):
        """Classifier grid scored by validation PR-AUC, against the regression score."""
        self.classifier, self.params[CLASSIFIER] = None, None
        self.score_source, self.validation_pr_auc = REGRESSION, {}
        labelled_train = train.assign(label=nonconforming_label(train, self.quality))
        labelled_train = labelled_train[labelled_train["label"].notna()]
        labelled_val = validation.assign(label=nonconforming_label(validation, self.quality))
        labelled_val = labelled_val[labelled_val["label"].notna()]
        y_val = labelled_val["label"].to_numpy(int)
        if y_val.sum() == 0:
            self.score_note = (
                "validation sans non-conforme : classifieur non sélectionnable, "
                "score issu de la régression"
            )
            return
        self.validation_pr_auc[REGRESSION] = average_precision(
            y_val, self.scores(labelled_val, REGRESSION)
        )
        y_train = labelled_train["label"].to_numpy(int)
        if len(np.unique(y_train)) < 2:
            self.score_note = "train à une seule classe : score issu de la régression"
            return
        x_train, x_val = self.design(labelled_train), self.design(labelled_val)
        best = -np.inf
        for params in _combinations(self.grid[CLASSIFIER]):
            if self.classifier is not None and self._over_budget(started):
                self.skipped_candidates += 1
                continue
            begin = time.perf_counter()
            model = _hgb_classifier(params, self.seed).fit(x_train, y_train)
            value = average_precision(y_val, model.predict_proba(x_val)[:, 1])
            self._record(CLASSIFIER, params, "validation_pr_auc", value, begin)
            if value > best:
                best, self.classifier, self.params[CLASSIFIER] = value, model, params
        self.validation_pr_auc[CLASSIFIER] = best
        if best > self.validation_pr_auc[REGRESSION]:
            self.score_source = CLASSIFIER
        self.score_note = (
            f"source du score choisie sur validation ({int(y_val.sum())} non-conformes)"
        )

    # ------------------------------------------------------------------ predict

    def predict_point(self, frame: pd.DataFrame, family: str | None = None) -> np.ndarray:
        return self.regressors[family or self.regressor_name].predict(self.design(frame))

    def scores(self, frame: pd.DataFrame, source: str | None = None) -> np.ndarray:
        """Non-conformity score from the classifier or from the retained regression."""
        if (source or self.score_source) == CLASSIFIER:
            return self.classifier.predict_proba(self.design(frame))[:, 1]
        return p_outside(
            self.predict_point(frame),
            self.sigma[self.regressor_name],
            self.quality["bore_tolerance_um"],
        )

    def predict(self, frame: pd.DataFrame) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "cycle_id": frame["cycle_id"].to_numpy(),
                "pred_bore_dev_um": self.predict_point(frame),
                "p_nonconforming": self.scores(frame),
            }
        )

    def predict_quantiles(self, frame: pd.DataFrame) -> pd.DataFrame:
        """Gradient-boosting quantiles of the bore deviation (used by C12).

        Sorted row by row: separately fitted quantiles may cross.
        """
        x = self.design(frame)
        values = np.sort(
            np.column_stack([self.quantile_models[q].predict(x) for q in self.quantiles]), axis=1
        )
        columns = [f"q{round(q * 100):02d}_um" for q in self.quantiles]
        result = pd.DataFrame(values, columns=columns)
        result.insert(0, "cycle_id", frame["cycle_id"].to_numpy())
        return result

    # ------------------------------------------------------------------ persistence

    def save(self, directory: str | Path) -> Path:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.name}.joblib"
        joblib.dump(dict(self.__dict__), path)
        return path

    @classmethod
    def load(cls, directory: str | Path):
        model = cls.__new__(cls)
        model.__dict__.update(joblib.load(Path(directory) / f"{cls.name}.joblib"))
        return model


# ====================================================================== configuration


class TrainConfig(Strict):
    data: str
    seed: int = 0
    n_boot: int = Field(default=1000, gt=0)
    time_budget_s: float = Field(default=120.0, gt=0)
    quantiles: list[float] = [0.05, 0.5, 0.95]
    grid: dict[str, dict[str, list[float | int]]]
    optimism_seeds: int = Field(default=5, gt=0)
    label_shuffle_tolerance_um: float = Field(default=0.25, ge=0)

    @field_validator("grid")
    @classmethod
    def _families(cls, value):
        missing = {"ridge", "hgb", CLASSIFIER} - set(value)
        if missing:
            raise ValueError(f"familles absentes de la grille : {sorted(missing)}")
        return value


def load_train_config(path: str | Path) -> TrainConfig:
    import yaml

    return TrainConfig.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


# ====================================================================== evaluation


def _mae(y, p) -> float:
    return float(np.mean(np.abs(y - p)))


def _mae_delta(y, a, b) -> float:
    return _mae(y, a) - _mae(y, b)


def _ap_delta(y, a, b) -> float:
    return average_precision(y, a) - average_precision(y, b)


def _interval(ci: Mapping, digits: int = 2) -> str:
    return f"[{ci['low']:.{digits}f} ; {ci['high']:.{digits}f}]"


class _Test:
    """The test partition, evaluated the same way for every candidate."""

    def __init__(self, frame, truth, timezone, n_boot, seed):
        self.frame = frame[frame["partition"] == "test"].reset_index(drop=True)
        merged = self.frame[["cycle_id"]].merge(truth, on="cycle_id", how="left", validate="1:1")
        self.y_true = merged["true_bore_dev_um"].to_numpy(float)
        self.y_nonconforming = (~merged["conforming"].astype(bool)).to_numpy().astype(int)
        self.vb = merged["vb_mm"].to_numpy(float)
        self.measured = self.frame[TARGET].notna().to_numpy()
        self.blocks = _blocks(self.frame, timezone)
        self.n_boot, self.seed = n_boot, seed

    def ci(self, statistic, **arrays):
        return block_bootstrap_ci(
            statistic, arrays, self.blocks, n_boot=self.n_boot, seed=self.seed
        )

    def evaluate(self, point: np.ndarray, score: np.ndarray, threshold: float) -> dict:
        frame = self.frame
        known = self.measured & frame[LABEL].notna().to_numpy()
        if self.y_nonconforming.sum():
            pr_ci = self.ci(
                _safe(lambda y, s: average_precision(y, s)), y=self.y_nonconforming, s=score
            )
        else:
            pr_ci = {"estimate": float("nan"), "low": float("nan"), "high": float("nan")}
        return {
            "threshold_validation": float(threshold),
            "measured_parts": {
                "regression": regression_metrics(
                    frame.loc[self.measured, TARGET],
                    point[self.measured],
                    frame.loc[self.measured, "machine_id"],
                ),
                "classification": _classification(
                    frame.loc[known, LABEL].to_numpy(int), score[known], threshold
                ),
            },
            "simulated_truth_all_parts": {
                "regression": regression_metrics(self.y_true, point, frame["machine_id"]),
                "classification": _classification(self.y_nonconforming, score, threshold),
                "mae_ci": self.ci(_mae, y=self.y_true, p=point),
                "pr_auc_ci": pr_ci,
            },
        }

    def row(self, name: str, result: dict) -> dict:
        truth = result["simulated_truth_all_parts"]
        return {
            "modèle": name,
            "MAE mesurées (µm)": result["measured_parts"]["regression"]["mae"],
            "MAE vérité (µm)": truth["mae_ci"]["estimate"],
            "IC 95 % MAE": _interval(truth["mae_ci"]),
            "PR-AUC vérité": truth["pr_auc_ci"]["estimate"],
            "IC 95 % PR-AUC": _interval(truth["pr_auc_ci"], 3),
            "rappel au seuil (vérité)": truth["classification"]
            .get("at_threshold", {})
            .get("recall", float("nan")),
            "taux d'alerte (vérité)": truth["classification"]
            .get("at_threshold", {})
            .get("alert_rate", float("nan")),
        }


def _threshold(validation: pd.DataFrame, scores: np.ndarray) -> float:
    """Alert threshold on validation labels, hypothetical costs 10 (missed) / 1 (false)."""
    known = validation[LABEL].notna().to_numpy()
    return choose_threshold(validation.loc[known, LABEL].astype(int).tolist(), scores[known])


def _compare(frame, test, config, quality):
    """C09 baselines and tabular models on the same partitions and the same labels."""
    train = frame[frame["partition"] == "train"]
    validation = frame[frame["partition"] == "validation"]
    validation = validation[validation[TARGET].notna()]
    model = _new_model(config, quality, ALL_GROUPS).fit(train, validation)
    candidates = {}
    for cls in PREDICTORS:
        baseline = cls(quality["bore_tolerance_um"]).fit(train, validation)
        candidates[cls.name] = (
            lambda f, b=baseline: b.predict(f)["pred_bore_dev_um"].to_numpy(),
            lambda f, b=baseline: b.predict(f)["p_nonconforming"].to_numpy(),
        )
    for family in ("ridge", "hgb"):
        candidates[family] = (
            lambda f, k=family: model.predict_point(f, k),
            lambda f, k=family: p_outside(
                model.predict_point(f, k), model.sigma[k], quality["bore_tolerance_um"]
            ),
        )
    candidates["tabular (retenu)"] = (model.predict_point, model.scores)
    if model.classifier is not None:
        candidates["classifieur HGB seul"] = (None, lambda f: model.scores(f, CLASSIFIER))

    rows, details, points = [], {}, {}
    for name, (point_of, score_of) in candidates.items():
        threshold = _threshold(validation, score_of(validation))
        point = point_of(test.frame) if point_of else model.predict_point(test.frame)
        details[name] = test.evaluate(point, score_of(test.frame), threshold)
        points[name] = point
        row = test.row(name, details[name])
        if point_of is None:  # classifier: no regression of its own
            row.update({"MAE mesurées (µm)": None, "MAE vérité (µm)": None, "IC 95 % MAE": None})
        rows.append(row)
    for row in rows:
        name = row["modèle"]
        if name == "wear_trend" or row["MAE vérité (µm)"] is None:
            row["Δ MAE vs wear_trend (µm)"], row["IC 95 % Δ"] = None, None
            continue
        delta = test.ci(_mae_delta, y=test.y_true, a=points[name], b=points["wear_trend"])
        details[name]["mae_delta_vs_wear_trend_ci"] = delta
        row["Δ MAE vs wear_trend (µm)"] = delta["estimate"]
        row["IC 95 % Δ"] = _interval(delta)
    return model, rows, details


def _new_model(config: TrainConfig, quality, groups) -> TabularQualityModel:
    return TabularQualityModel(
        quality,
        groups=groups,
        grid=config.grid,
        seed=config.seed,
        time_budget_s=config.time_budget_s,
        quantiles=config.quantiles,
    )


def _ablation(frame, test, config, quality, full_model):
    train = frame[frame["partition"] == "train"]
    validation = frame[frame["partition"] == "validation"]
    validation = validation[validation[TARGET].notna()]
    fitted = {}
    for name, groups in ABLATION.items():
        model = (
            full_model
            if groups == ALL_GROUPS
            else _new_model(config, quality, groups).fit(train, validation)
        )
        threshold = _threshold(validation, model.scores(validation))
        point, score = model.predict_point(test.frame), model.scores(test.frame)
        fitted[name] = (model, point, score, test.evaluate(point, score, threshold))
    reference_name = "contexte + mesures retardées"
    _, reference_point, reference_score, _ = fitted[reference_name]
    rows, details = [], {}
    for name, (model, point, score, result) in fitted.items():
        base = test.row(name, result)
        delta = pr_delta = None
        if name != reference_name:
            delta = test.ci(_mae_delta, y=test.y_true, a=point, b=reference_point)
            if test.y_nonconforming.sum():
                pr_delta = test.ci(
                    _safe(_ap_delta), y=test.y_nonconforming, a=score, b=reference_score
                )
        rows.append(
            {
                "variables": name,
                "colonnes": len(model.feature_names),
                "régresseur retenu": model.regressor_name,
                "MAE validation (µm)": model.validation_mae[model.regressor_name],
                "MAE mesurées (µm)": base["MAE mesurées (µm)"],
                "MAE vérité (µm)": base["MAE vérité (µm)"],
                "IC 95 % MAE": base["IC 95 % MAE"],
                "Δ MAE vs contexte + mesures (µm)": delta and delta["estimate"],
                "IC 95 % Δ MAE": delta and _interval(delta),
                "PR-AUC vérité": base["PR-AUC vérité"],
                "Δ PR-AUC vs contexte + mesures": pr_delta and pr_delta["estimate"],
                "IC 95 % Δ PR-AUC": pr_delta and _interval(pr_delta, 3),
            }
        )
        details[name] = {
            **result,
            "mae_delta_vs_context_lagged_ci": delta,
            "pr_auc_delta_vs_context_lagged_ci": pr_delta,
        }
    return rows, details


def _optimism(frame, config, model):
    """Random versus temporal split, on measured parts before test (analysis only)."""
    from forge.evaluation.leakage import optimism_report

    pool = frame[(frame["partition"] != "test") & frame[TARGET].notna()]
    pool = pool.sort_values("end_ts").reset_index(drop=True)
    x, y = model.design(pool), pool[TARGET].to_numpy(float)
    rows, details = [], {}
    factories = {
        "ridge": lambda: _ridge(model.params["ridge"]),
        "hgb": lambda: _hgb(model.params["hgb"], model.seed),
    }
    for name, factory in factories.items():
        runs = [
            optimism_report(
                factory,
                x,
                y,
                pool["end_ts"],
                lambda m, xe, ye: -_mae(ye, m.predict(xe)),
                seed=config.seed + i,
            )
            for i in range(config.optimism_seeds)
        ]
        temporal = -runs[0]["temporal_score"]
        random = [-r["random_score"] for r in runs]
        rows.append(
            {
                "modèle": name,
                "MAE split temporel (µm)": temporal,
                "MAE split aléatoire (µm)": float(np.mean(random)),
                "optimisme (µm)": temporal - float(np.mean(random)),
            }
        )
        details[name] = {"random_mae_by_seed": random, "pool_rows": int(len(pool))}
    return rows, details


def _label_shuffle(frame, config, model):
    from forge.evaluation.leakage import LeakageError, label_shuffle_check

    train = frame[(frame["partition"] == "train") & frame[TARGET].notna()]
    validation = frame[(frame["partition"] == "validation") & frame[TARGET].notna()]
    y_train = train[TARGET].to_numpy(float)
    y_val = validation[TARGET].to_numpy(float)
    try:
        result = label_shuffle_check(
            lambda: _hgb(model.params["hgb"], model.seed),
            model.design(train),
            y_train,
            model.design(validation),
            y_val,
            lambda m, x, y: -_mae(y, m.predict(x)),
            baseline=-_mae(y_val, y_train.mean()),
            tolerance=config.label_shuffle_tolerance_um,
            seed=config.seed,
        )
    except LeakageError as error:
        return {"passed": False, "message": str(error)}
    return {"passed": True, **result}


def _group_errors(test_like: pd.DataFrame, keys: pd.Series, order: Sequence) -> list[dict]:
    rows = []
    for key in order:
        mask = (keys == key).to_numpy()
        if not mask.any():
            continue
        metrics = regression_metrics(
            test_like.loc[mask, "true_bore_dev_um"], test_like.loc[mask, "prediction"]
        )
        rows.append(
            {
                "groupe": str(key),
                "pièces": metrics["n"],
                "MAE (µm)": metrics["mae"],
                "biais (µm)": metrics["bias"],
            }
        )
    return rows


def _error_analysis(frame, truth, manifest, model):
    """Where the retained model fails. ``truth`` columns only slice the errors."""
    after_validation = frame[frame["partition"].isin(["calibration", "test"])]
    data = after_validation.merge(truth, on="cycle_id", validate="1:1").reset_index(drop=True)
    data["prediction"] = model.predict_point(data)
    test = data[data["partition"] == "test"].reset_index(drop=True)
    wear = pd.cut(
        test["vb_mm"],
        [-np.inf, 0.1, 0.2, np.inf],
        labels=["VB ≤ 0,1 mm", "0,1 < VB ≤ 0,2 mm", "VB > 0,2 mm"],
    )
    insert = pd.cut(
        test["parts_since_tool_change"],
        [-np.inf, 25, 150, np.inf],
        labels=["1 à 25 pièces", "26 à 150 pièces", "plus de 150 pièces"],
    )
    drift_rows = []
    for drift in manifest.get("drifts", []):
        start = pd.Timestamp(drift["start_utc"])
        machine = data[data["machine_id"] == drift["machine_id"]]
        keys = pd.Series(
            np.where(machine["end_ts"] >= start, "après", "avant"), index=machine.index
        )
        for row in _group_errors(machine, keys, ["avant", "après"]):
            drift_rows.append({"dérive": drift["type"], "machine": drift["machine_id"], **row})
    return {
        "by_machine": _group_errors(test, test["machine_id"], sorted(test["machine_id"].unique())),
        "by_wear_phase": _group_errors(test, wear, wear.cat.categories),
        "by_parts_since_tool_change": _group_errors(test, insert, insert.cat.categories),
        "by_drift_calibration_and_test": drift_rows,
        "note": "VB et la cote vraie viennent de truth/ : découpage des erreurs, jamais une entrée.",
    }


def _recall_by_cause(frame, truth, quality, model, threshold) -> list[dict]:
    """Test non-conforming parts flagged at the validation threshold, by true criterion."""
    data = frame[frame["partition"] == "test"].merge(truth, on="cycle_id", validate="1:1")
    flagged = model.scores(data) >= threshold
    bad = ~data["conforming"].to_numpy(bool)
    bore = data["true_bore_dev_um"].abs().to_numpy() > quality["bore_tolerance_um"]
    rows = []
    for name, mask in (
        ("hors tolérance de cote", bad & bore),
        ("circularité ou Ra seulement", bad & ~bore),
    ):
        count = int(mask.sum())
        rows.append(
            {
                "défaut réel": name,
                "non conformes": count,
                "signalés": int(flagged[mask].sum()),
                "rappel": float(flagged[mask].mean()) if count else None,
            }
        )
    return rows


def _importance(frame, model, top: int = 12) -> list[dict]:
    validation = frame[(frame["partition"] == "validation") & frame[TARGET].notna()]
    x = model.design(validation)
    result = permutation_importance(
        model.regressors[model.regressor_name],
        x,
        validation[TARGET].to_numpy(float),
        scoring="neg_mean_absolute_error",
        n_repeats=10,
        random_state=model.seed,
    )
    order = np.argsort(-result.importances_mean)[:top]
    return [
        {
            "variable": x.columns[i],
            "hausse de MAE (µm)": float(result.importances_mean[i]),
            "écart-type (µm)": float(result.importances_std[i]),
        }
        for i in order
    ]


def evaluate(config: TrainConfig, data_dir: str | Path | None = None):
    """Fit on train, choose on validation, report test once. Returns (report, model, frame)."""
    from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit

    sim_dir = Path(data_dir or config.data)
    manifest, features, measurements, events, truth = _load_inputs(sim_dir)
    quality = manifest["config"]["quality"]
    timezone = manifest["config"]["calendar"]["timezone"]
    frame = _labelled(features, measurements, quality)
    frame[LABEL] = nonconforming_label(frame, quality)  # C10 rule, for baselines too
    test = _Test(frame, truth, timezone, config.n_boot, config.seed)

    started = time.perf_counter()
    model, rows, details = _compare(frame, test, config, quality)
    ablation_rows, ablation_details = _ablation(frame, test, config, quality, model)
    optimism_rows, optimism_details = _optimism(frame, config, model)
    shuffle = _label_shuffle(frame, config, model)
    errors = _error_analysis(frame, truth, manifest, model)
    causes = _recall_by_cause(
        frame, truth, quality, model, details["tabular (retenu)"]["threshold_validation"]
    )
    importance = _importance(frame, model)
    begin = time.perf_counter()
    model.predict(frame)
    predict_ms = 1000 * (time.perf_counter() - begin) / len(frame)

    measured = frame[frame[TARGET].notna()]
    labels = {
        name: {
            "measured_parts": int(len(group)),
            "nonconforming": int((group[LABEL] == 1).sum()),
            "without_ra": int(group["ra_um"].isna().sum()),
            "without_roundness": int(group["roundness_um"].isna().sum()),
        }
        for name, group in measured.groupby("partition")
    }
    report = ReportEnvelope(
        source=Source.SIM,
        data_sha256=_data_sha256(sim_dir, manifest),
        seed=config.seed,
        git_commit=current_git_commit(),
        versions=collect_versions(),
        config={
            "scenario": manifest["scenario"],
            "quality": quality,
            "train": {**config.model_dump(), "data": sim_dir.as_posix()},
            "bootstrap_blocks": "machine x poste (jour local, matin/après-midi)",
            "threshold_costs": {
                "false_negative": 10.0,
                "false_positive": 1.0,
                "note": "hypothétiques",
            },
        },
        partitions=dict(manifest["splits"]),
        metrics={
            "table": rows,
            "ablation_table": ablation_rows,
            "optimism_table": optimism_rows,
            "importance_table": importance,
            "errors_cause_table": causes,
            "errors_machine_table": errors["by_machine"],
            "errors_wear_table": errors["by_wear_phase"],
            "errors_insert_table": errors["by_parts_since_tool_change"],
            "errors_drift_table": errors["by_drift_calibration_and_test"],
            "retained": {
                "regressor": model.regressor_name,
                "score_source": model.score_source,
                "score_note": model.score_note,
                "params": model.params,
                "validation_mae_um": model.validation_mae,
                "validation_pr_auc": model.validation_pr_auc,
                "feature_count": len(model.feature_names),
                "dropped_empty_columns": model.dropped_columns,
            },
            "candidates": model.candidates,
            "skipped_candidates": model.skipped_candidates,
            "labels": labels,
            "models": details,
            "ablation": ablation_details,
            "optimism": optimism_details,
            "label_shuffle": shuffle,
            "errors_note": errors["note"],
            "timings": {
                "fit_seconds_all_features": model.fit_seconds,
                "evaluation_seconds": time.perf_counter() - started,
                "predict_ms_per_cycle_batch": predict_ms,
            },
            "test_blocks": int(np.unique(test.blocks).size),
        },
        limitations=[
            "Évaluation sur vérité simulée (SIM) : la vérité de chaque pièce n'existe pas en atelier.",
            "p_nonconforming est un score de classement, pas une probabilité calibrée.",
            "Étiquette mesurée : Ra ou circularité non contrôlés = critère non vérifié ; des pièces "
            "hors Ra seul peuvent être étiquetées conformes.",
            f"Peu de non-conformes mesurés (train {labels.get('train', {}).get('nonconforming', 0)}, "
            f"validation {labels.get('validation', {}).get('nonconforming', 0)}) : choix du "
            "classifieur et du seuil fragiles.",
            f"Intervalles bootstrap sur {int(np.unique(test.blocks).size)} blocs machine x poste : "
            "peu de blocs, intervalles indicatifs ; ils n'incluent pas la variance d'apprentissage.",
            "Importances par permutation sur validation : descriptives, non causales.",
            "Le broutage simulé a une signature nette en vibration : repérer les défauts de "
            "circularité et de Ra est probablement plus facile ici qu'en atelier.",
            "L'optimisme du split aléatoire est une analyse sur les pièces antérieures au test.",
        ],
    )
    return report, model, frame


# ====================================================================== figures


def plot_predictions(model, frame: pd.DataFrame, events: pd.DataFrame, quality, path, timezone):
    """Test period, one panel per machine: prediction, measured parts, insert changes."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    blue, orange, ink, muted = "#2a78d6", "#eb6834", "#191919", "#666666"
    test = frame[frame["partition"] == "test"].sort_values("end_ts")
    prediction = pd.Series(model.predict_point(test), index=test.index)
    days = sorted(test["end_ts"].dt.tz_convert(timezone).dt.date.unique())
    machines = sorted(test["machine_id"].unique())
    figure, axes = plt.subplots(
        len(machines),
        len(days),
        figsize=(6.0 * len(days), 2.4 * len(machines) + 0.8),
        sharey=True,
        squeeze=False,
    )
    tolerance = quality["bore_tolerance_um"]
    local = test["end_ts"].dt.tz_convert(timezone)
    changes = events[events["event_type"] == "tool_change"]
    for row, machine in enumerate(machines):
        for column, day in enumerate(days):
            axis = axes[row][column]
            mask = (test["machine_id"] == machine) & (local.dt.date == day)
            times = local[mask].dt.tz_localize(None)
            axis.plot(times, prediction[mask], ".", ms=1.5, color=blue, label="prédiction")
            measured = mask & test[TARGET].notna()
            axis.plot(
                local[measured].dt.tz_localize(None),
                test.loc[measured, TARGET],
                "o",
                ms=3.5,
                mfc="none",
                mew=0.9,
                color=orange,
                label="pièce mesurée",
            )
            for bound in (-tolerance, tolerance):
                axis.axhline(bound, color=muted, lw=0.8, ls="--")
            stamps = changes.loc[changes["machine_id"] == machine, "ts"].dt.tz_convert(timezone)
            for stamp in stamps[stamps.dt.date == day]:
                axis.axvline(stamp.tz_localize(None), color=ink, lw=0.8, ls=":")
            axis.set_title(f"{machine} · {day:%d/%m}", fontsize=9, color=ink, loc="left")
            axis.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%Hh"))
            axis.tick_params(labelsize=8, colors=muted)
            axis.grid(axis="y", color="#e6e6e6", lw=0.6)
            for side in ("top", "right"):
                axis.spines[side].set_visible(False)
        axes[row][0].set_ylabel("écart de cote (µm)", fontsize=8, color=muted)
    handles, labels = axes[0][0].get_legend_handles_labels()
    figure.legend(handles, labels, loc="upper right", ncols=2, frameon=False, fontsize=9)
    figure.suptitle(
        "Source SIM · écart d'alésage sur le test (tirets : tolérance ; pointillés : "
        "changement de plaquette)",
        x=0.01,
        ha="left",
        fontsize=10,
        color=ink,
    )
    figure.tight_layout(rect=(0, 0, 1, 0.94))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=110)
    plt.close(figure)
    return path


# ====================================================================== CLI


def train_commands(subparsers):
    """The ``<modèle>`` sub-parsers of ``forge train``, shared by the training cards."""
    parser = subparsers.choices.get("train")
    if parser is None:
        parser = subparsers.add_parser("train", help="entraînement des modèles")
        parser.train_commands = parser.add_subparsers(
            dest="train_command", metavar="<modèle>", required=True
        )
    return parser.train_commands


def _cli_train(args) -> int:
    from forge.evaluation.reports import write_report

    started = time.perf_counter()
    try:
        config = load_train_config(args.config)
        report, model, frame = evaluate(config, args.data)
    except (OSError, ValidationError, ValueError) as error:
        print(f"forge train tabular : {error}", file=sys.stderr)
        return 2
    out = Path(args.out)
    write_report(report, out)
    model.save(args.model_dir or out.parent.parent / "models" / out.stem)
    if args.figures:
        sim_dir = Path(args.data or config.data)
        manifest = json.loads((sim_dir / "manifest.json").read_text(encoding="utf-8"))
        plot_predictions(
            model,
            frame,
            pd.read_parquet(sim_dir / "curated" / "events.parquet"),
            report.config["quality"],
            Path(args.figures) / f"predictions_{manifest['scenario']}.png",
            manifest["config"]["calendar"]["timezone"],
        )
    print(f"{out} ({time.perf_counter() - started:.1f} s)")
    return 0


def register(subparsers):
    run = train_commands(subparsers).add_parser(
        "tabular", help="métrologie virtuelle scikit-learn (SIM)"
    )
    run.add_argument("--config", required=True, help="configuration YAML (configs/train/)")
    run.add_argument("--out", required=True, help="rapport JSON (ReportEnvelope)")
    run.add_argument("--data", help="dossier du scénario ; remplace `data` de la configuration")
    run.add_argument("--model-dir", help="dossier du modèle (défaut : ../models/<rapport>)")
    run.add_argument("--figures", help="dossier des figures PNG (matplotlib, extra dev)")
    run.set_defaults(func=_cli_train)
