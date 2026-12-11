"""Leakage guards: as-of invariance, shuffled labels, random-split optimism.

These checks make the classic production-data mistakes visible: a feature
built from information not yet available at decision time, a pipeline that
learns the evaluation labels, a random split that mixes past and future.
"""

from collections.abc import Callable, Mapping

import numpy as np
import pandas as pd


class LeakageError(AssertionError):
    """A leakage check failed; the message says which one and where."""


def _signals_availability(data: Mapping[str, pd.DataFrame]) -> pd.Series:
    end = data["cycles"].set_index("cycle_id")["end_ts"]
    return data["signals"]["cycle_id"].map(end)


# Availability time of every row, per contract table (ARCHITECTURE.md, as-of rule).
DEFAULT_AVAILABILITY: dict[str, Callable] = {
    "cycles": lambda data: data["cycles"]["end_ts"],
    "measurements": lambda data: data["measurements"]["measured_ts"],
    "events": lambda data: data["events"]["ts"],
    "signals": _signals_availability,
}


def _perturb(frame: pd.DataFrame, future: pd.Series, protected: set[str]) -> pd.DataFrame:
    """Change every value of the future rows (and drop half of them); keep keys and times."""
    frame = frame.copy()
    future = future.fillna(False).to_numpy(dtype=bool)
    rows = np.flatnonzero(future)
    for column in frame.columns:
        if column in protected or not len(rows):
            continue
        series = frame[column]
        if pd.api.types.is_bool_dtype(series):
            frame.iloc[rows, frame.columns.get_loc(column)] = ~series.iloc[rows].astype(bool)
        elif pd.api.types.is_numeric_dtype(series):
            frame.iloc[rows, frame.columns.get_loc(column)] = series.iloc[rows] * -3.0 + 1000.0
        elif (
            series.dtype == object and len(series) and isinstance(series.iloc[rows[0]], np.ndarray)
        ):
            frame[column] = [
                (np.asarray(v)[::-1] * -3 + 1000).astype(np.asarray(v).dtype) if f else v
                for v, f in zip(series, future, strict=True)
            ]
    dropped = rows[::2]
    return frame.drop(index=frame.index[dropped])


def assert_asof_invariant(
    builder: Callable[[Mapping[str, pd.DataFrame]], pd.DataFrame],
    data: Mapping[str, pd.DataFrame],
    cutoff: pd.Timestamp,
    availability: Mapping[str, Callable] | None = None,
    key: str = "cycle_id",
    protected: tuple[str, ...] = (
        "cycle_id",
        "part_id",
        "machine_id",
        "measurement_id",
        "event_id",
        "start_ts",
        "end_ts",
        "measured_ts",
        "ts",
    ),
) -> dict:
    """Features of cycles ending at or before ``cutoff`` must ignore everything after it.

    Every row made available after ``cutoff`` (``availability``: by default
    ``end_ts`` for cycles and their signals, ``measured_ts`` for measurements,
    ``ts`` for events) has all its values changed and half of those rows are
    deleted; ``builder`` is run again. Any difference in the features of the
    earlier cycles is a leak, reported by column.
    """
    availability = dict(DEFAULT_AVAILABILITY if availability is None else availability)
    before = builder(data)
    before = before.set_index(key) if key in before.columns else before
    perturbed, counts = {}, {}
    for name, frame in data.items():
        if name not in availability:
            perturbed[name] = frame
            continue
        future = availability[name](data) > cutoff
        counts[name] = int(future.sum())
        perturbed[name] = _perturb(frame, future, set(protected))
    if not any(counts.values()):
        raise ValueError(f"aucune information postérieure à {cutoff} : test vide")
    after = builder(perturbed)
    after = after.set_index(key) if key in after.columns else after
    past = data["cycles"].loc[data["cycles"]["end_ts"] <= cutoff, "cycle_id"]
    past = [c for c in past if c in before.index]
    if not past:
        raise ValueError(f"aucun cycle terminé avant {cutoff} : test vide")
    missing = [c for c in past if c not in after.index]
    if missing:
        raise LeakageError(
            f"cycles antérieurs disparus après perturbation du futur : {missing[:5]}"
        )
    a, b = before.loc[past].sort_index(), after.loc[past, before.columns].sort_index()
    changed = [
        column
        for column in a.columns
        if not a[column].equals(b[column])
        and not np.allclose(
            a[column].astype(float), b[column].astype(float), equal_nan=True, rtol=0, atol=0
        )
    ]
    if changed:
        raise LeakageError(
            f"fuite as-of : variables {changed} des cycles terminés avant {cutoff} "
            "changent quand on modifie l'information postérieure"
        )
    return {"cutoff": str(cutoff), "past_cycles": len(past), "perturbed_rows": counts}


def label_shuffle_check(
    model_factory: Callable[[], object],
    X_train,
    y_train,
    X_eval,
    y_eval,
    evaluate: Callable[[object, object, object], float],
    baseline: float,
    tolerance: float,
    seed: int = 0,
    repeats: int = 10,
) -> dict:
    """Models trained on shuffled labels must not beat the baseline by more than ``tolerance``.

    ``evaluate(model, X, y)`` returns a score where higher is better. Use a
    metric symmetric around chance (ROC-AUC with baseline 0.5, minus MAE with
    the train-mean baseline): a model trained on shuffled labels picks a random
    direction, which may align with an informative feature or its opposite;
    ROC-AUC averages back to 0.5 over permutations, PR-AUC does not (it is
    convex in that direction, so its mean exceeds the prevalence). The mean
    over ``repeats`` permutations is compared. If shuffled models still score
    well, information about the evaluation labels reaches the model by another
    path.
    """
    y_train = np.asarray(y_train)
    scores = []
    for repeat in range(repeats):
        shuffled = np.random.default_rng(seed + repeat).permutation(y_train)
        model = model_factory()
        model.fit(X_train, shuffled)
        scores.append(float(evaluate(model, X_eval, y_eval)))
    score = float(np.mean(scores))
    result = {
        "shuffled_score_mean": score,
        "shuffled_scores": scores,
        "baseline": float(baseline),
        "tolerance": tolerance,
        "seed": seed,
    }
    if score > baseline + tolerance:
        raise LeakageError(
            f"étiquettes permutées : score moyen {score:.4f} > baseline {baseline:.4f} + {tolerance} ; "
            "les étiquettes d'évaluation atteignent le modèle"
        )
    return result


def optimism_report(
    model_factory: Callable[[], object],
    X: pd.DataFrame,
    y,
    times: pd.Series,
    evaluate: Callable[[object, object, object], float],
    test_fraction: float = 0.25,
    seed: int = 0,
) -> dict:
    """Score with a random split versus a temporal split of the same size (analysis only).

    The temporal split keeps the last ``test_fraction`` of the timeline for
    testing; the random split draws the same number of rows anywhere. On drifting
    production data the random split is optimistic: neighbours in time end up
    on both sides. Never use the random score as a result.
    """
    y = np.asarray(y)
    order = np.argsort(times.to_numpy(), kind="mergesort")
    n_test = int(round(test_fraction * len(order)))
    temporal_test = order[-n_test:]
    random_test = np.random.default_rng(seed).permutation(len(order))[:n_test]
    scores = {}
    for name, test in (("temporal", temporal_test), ("random", random_test)):
        mask = np.zeros(len(order), dtype=bool)
        mask[test] = True
        model = model_factory()
        model.fit(X.iloc[~mask], y[~mask])
        scores[name] = float(evaluate(model, X.iloc[mask], y[mask]))
    return {
        "temporal_score": scores["temporal"],
        "random_score": scores["random"],
        "optimism": scores["random"] - scores["temporal"],
        "test_fraction": test_fraction,
        "seed": seed,
        "note": "analyse : le split aléatoire n'est jamais un résultat",
    }
