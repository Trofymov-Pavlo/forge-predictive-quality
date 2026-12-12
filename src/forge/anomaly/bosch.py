"""Anomalies on the real BOSCH vibrations (card C13). Source: BOSCH.

Protocol, fixed before any test result was read:

* train: 2019 ``good`` files, minus a held-out share drawn per machine x operation;
* validation: the held-out 2019 ``good`` files and the 2019 ``bad`` files. Its
  ``good`` scores set the thresholds, its PR-AUC picks hyper-parameters and method;
* test: every 2020-2021 file, evaluated once;
* transfer: the same with train and validation from M01 and M02, test = all M03.

One file is one process: windows of a file never cross partitions.
"""

import hashlib
from pathlib import Path

import numpy as np
import pandas as pd
from pydantic import Field

from forge.anomaly.autoencoder import AGGREGATIONS, AutoencoderDetector
from forge.anomaly.detectors import AnomalyDetector
from forge.anomaly.evaluation import (
    evaluate_scores,
    table_row,
    thresholds_from_normals,
)
from forge.config import Strict
from forge.datasets import bosch
from forge.evaluation.metrics import average_precision
from forge.features.signal import signal_features

AXES = ("x", "y", "z")
# Hz; the whole band up to the 1 kHz Nyquist frequency
BANDS = {
    "b0": (5.0, 100.0),
    "b1": (100.0, 250.0),
    "b2": (250.0, 500.0),
    "b3": (500.0, 750.0),
    "b4": (750.0, 1000.0),
}
# `mean` is left out: it is gravity and sensor mounting, it would identify the machine
KEPT = ("std", "rms", "peak", "crest_factor", "kurtosis", "skewness", "dominant_hz", "centroid_hz")
FEATURES = [f"{a}_{name}" for a in AXES for name in (*KEPT, *(f"band_{b}" for b in BANDS))]
LOG_FEATURES = [f for f in FEATURES if f.split("_", 1)[1] in {"std", "rms", "peak"} or "band_" in f]
RMS_COLUMNS = [f"{a}_rms" for a in AXES]


class BoschConfig(Strict):
    data: str = "data/external/bosch_cnc"
    seed: int = 0
    n_boot: int = Field(default=1000, gt=0)
    holdout: float = Field(default=0.25, gt=0, lt=1)
    max_samples: list[int] = [128, 256, 512]
    autoencoder: dict = Field(default_factory=dict)
    # transfer: machine evaluated after learning on the others
    target_machine: str = "M03"


def bosch_features(index: pd.DataFrame, load=bosch.load_signal) -> pd.DataFrame:
    """The C08 signal features of each axis of each file (the mean is removed first)."""
    rows = []
    for record in index.to_dict("records"):
        signal = load(record).astype(np.float64)
        signal -= signal.mean(axis=0)
        row = {}
        for j, axis in enumerate(AXES):
            values = signal_features(signal[:, j], bosch.SAMPLING_HZ, BANDS)
            row.update({f"{axis}_{k}": v for k, v in values.items() if k != "mean"})
        rows.append(row)
    features = pd.DataFrame(rows, index=index.index)[FEATURES]
    return pd.concat([index, features], axis=1).assign(cycle_id=index["file"])


def partitions(index: pd.DataFrame, holdout: float, seed: int, target: str | None = None):
    """``train`` / ``validation`` / ``test`` / ``unused`` for each file.

    With ``target``, train and validation come from the other machines and the
    test is every file of ``target``.
    """
    year = index["period_start"].dt.year
    source = year == 2019
    result = pd.Series("unused", index=index.index, dtype=object)
    if target is None:
        result[year >= 2020] = "test"
    else:
        result[index["machine"] == target] = "test"
        source &= index["machine"] != target
    result[source & (index["label"] == "bad")] = "validation"
    good = index[source & (index["label"] == "good")].sort_values("file")
    rng = np.random.default_rng(seed)
    for _, group in good.groupby(["machine", "operation"], sort=True):
        held = max(1, round(holdout * len(group))) if len(group) > 1 else 0
        order = rng.permutation(group.index.to_numpy())
        result[order[:held]] = "validation"
        result[order[held:]] = "train"
    return result


def _fit_and_select(frame: pd.DataFrame, config: BoschConfig, load):
    """Fit on train, choose on validation. Returns scores of every file and the choices."""
    train = frame[frame["partition"] == "train"]
    validation = frame[frame["partition"] == "validation"]
    y_validation = (validation["label"] == "bad").to_numpy(int)

    def validation_ap(scores) -> float:
        return average_precision(
            y_validation, np.asarray(scores)[frame["partition"] == "validation"]
        )

    common = {"features": FEATURES, "group": "operation", "log_features": LOG_FEATURES}
    detectors, scores, choices = {}, {}, {}
    detectors["rms_spc"] = AnomalyDetector("rms_spc", columns=RMS_COLUMNS, **common).fit(train)
    forests = {
        size: AnomalyDetector("iforest", seed=config.seed, max_samples=size, **common).fit(train)
        for size in config.max_samples
    }
    best = max(forests, key=lambda s: validation_ap(forests[s].score(frame)["anomaly_score"]))
    detectors["iforest"], choices["iforest_max_samples"] = forests[best], best
    detectors["mahalanobis"] = AnomalyDetector("mahalanobis", **common).fit(train)
    for name, detector in detectors.items():
        scores[name] = detector.score(frame)["anomaly_score"].to_numpy()

    autoencoder = AutoencoderDetector(load, "operation", seed=config.seed, **config.autoencoder)
    autoencoder.fit(train, validation[validation["label"] == "good"])
    every = autoencoder.score_all(frame)
    autoencoder.aggregation = max(AGGREGATIONS, key=lambda a: validation_ap(every[a]))
    detectors["autoencoder"] = autoencoder
    scores["autoencoder"] = every[autoencoder.aggregation].to_numpy()
    choices["autoencoder_aggregation"] = autoencoder.aggregation
    choices["autoencoder_history"] = autoencoder.history
    choices["validation_pr_auc"] = {n: validation_ap(s) for n, s in scores.items()}
    choices["validation_normals"] = int((y_validation == 0).sum())
    choices["method"] = max(choices["validation_pr_auc"], key=choices["validation_pr_auc"].get)
    return detectors, scores, choices


def _protocol(frame: pd.DataFrame, config: BoschConfig, load, target: str | None):
    frame = frame.assign(partition=partitions(frame, config.holdout, config.seed, target))
    detectors, scores, choices = _fit_and_select(frame, config, load)
    bad = (frame["label"] == "bad").to_numpy()
    normals = (frame["partition"] == "validation").to_numpy() & ~bad
    test = (frame["partition"] == "test").to_numpy()
    result = {
        "counts": {
            part: {"good": int((~bad[m]).sum()), "bad": int(bad[m].sum())}
            for part in ("train", "validation", "test")
            for m in [(frame["partition"] == part).to_numpy()]
        },
        "choices": choices,
        "methods": {},
    }
    for name, values in scores.items():
        thresholds = thresholds_from_normals(values[normals])
        args = {"thresholds": thresholds, "n_boot": config.n_boot, "seed": config.seed}
        entry = {
            "test": evaluate_scores(bad[test], values[test], blocks=frame["file"][test], **args)
        }
        for column in ("operation", "timeframe", "machine"):
            entry[f"by_{column}"] = {}
            for key in sorted(frame.loc[test, column].unique()):
                rows = test & (frame[column] == key).to_numpy()
                entry[f"by_{column}"][key] = {
                    "files": int(rows.sum()),
                    "bad": int(bad[rows].sum()),
                    **{
                        f"{level:.0%}": {
                            "detected": int((values[rows & bad] > threshold).sum()),
                            "false_alarms": int((values[rows & ~bad] > threshold).sum()),
                        }
                        for level, threshold in thresholds.items()
                    },
                }
        result["methods"][name] = entry
    scored = frame[["file", "machine", "operation", "timeframe", "label", "partition"]].assign(
        **scores
    )
    return result, detectors, scored


def evaluate(config: BoschConfig, data_dir=None, load=bosch.load_signal, index=None):
    """Returns ``(report, detectors, scored files)`` for the main protocol and the transfer."""
    from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit

    dest = Path(data_dir or config.data)
    if index is None:
        index = bosch.BoschIndex.load(dest)
        digest = hashlib.sha256(bosch.MANIFEST.read_bytes()).hexdigest()
    else:
        digest = hashlib.sha256("".join(index["sha256"]).encode()).hexdigest()
    frame = bosch_features(index, load)
    main, detectors, scored = _protocol(frame, config, load, None)
    transfer, _, transfer_scored = _protocol(frame, config, load, config.target_machine)
    chosen = main["choices"]["method"]
    test_bad = main["counts"]["test"]["bad"]
    rows = [
        table_row(name + (" (retenue)" if name == chosen else ""), entry["test"])
        for name, entry in main["methods"].items()
    ]
    transfer_rows = [table_row(name, entry["test"]) for name, entry in transfer["methods"].items()]
    observed = []
    on_test = {n: e["test"]["pr_auc"]["estimate"] for n, e in main["methods"].items()}
    best = max(on_test, key=on_test.get)
    if best != chosen:
        observed.append(
            f"La méthode retenue sur validation ({chosen}) n'est pas la mieux classée en test "
            f"({best}) : elle reste retenue, choisir après lecture du test serait une fuite."
        )
    if len(main["choices"]["autoencoder_history"]) == config.autoencoder.get("epochs", 15):
        observed.append(
            "L'autoencodeur s'est arrêté au nombre maximal d'époques, son erreur baissait "
            "encore : il n'a pas fini de converger."
        )
    report = ReportEnvelope(
        source=Source.BOSCH,
        data_sha256=digest,
        seed=config.seed,
        git_commit=current_git_commit(),
        versions=collect_versions(),
        config=config.model_dump(),
        partitions={"main": main["counts"], "transfer": transfer["counts"]},
        metrics={
            "statement": f"{test_bad} anomalies de test (2020-2021).",
            "table": rows,
            "transfer_table": transfer_rows,
            "main": main,
            "transfer": transfer,
        },
        limitations=[
            f"{test_bad} anomalies de test : les intervalles sont larges, un écart entre "
            "méthodes inférieur à leur largeur ne veut rien dire.",
            f"{main['choices']['validation_normals']} processus normaux de validation : le seuil "
            "à 1 % de fausses alertes repose sur quelques valeurs extrêmes.",
            "La validation est tirée au hasard dans 2019, comme l'entraînement : elle ne "
            "prévoit pas la dérive des années suivantes, lisible dans les fausses alertes "
            "réalisées en test.",
            "La nature des anomalies Bosch n'est pas détaillée ; une détection ne dit pas la "
            "cause.",
            f"Transfert : {transfer['counts']['test']['bad']} anomalies sur "
            f"{config.target_machine}, à lire comme un ordre de grandeur.",
            "Intervalles bootstrap par fichier ; les fichiers d'une même séance ne sont pas "
            "indépendants, les intervalles sont sans doute trop étroits.",
            "La PR-AUC dépend de la part d'anomalies : celles de validation et de test ne se "
            "comparent pas entre elles (colonne `hasard`).",
            *observed,
        ],
    )
    scored = pd.concat(
        [scored.assign(protocol="main"), transfer_scored.assign(protocol="transfer")]
    )
    return report, detectors, scored


def plot(scored: pd.DataFrame, directory: str | Path):
    """Score distributions and precision-recall curves of the test files."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from sklearn.metrics import precision_recall_curve

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    test = scored[(scored["protocol"] == "main") & (scored["partition"] == "test")]
    methods = ["rms_spc", "iforest", "mahalanobis", "autoencoder"]
    y = (test["label"] == "bad").to_numpy()
    title = f"Source BOSCH · test 2020-2021 · {int((~y).sum())} good, {int(y.sum())} bad"

    figure, axes = plt.subplots(1, len(methods), figsize=(13, 3.2))
    for axis, name in zip(axes, methods, strict=True):
        values = np.log10(test[name].to_numpy())
        bins = np.linspace(values.min(), values.max(), 40)
        axis.hist(values[~y], bins, color="#9a9a9a", density=True, label="good")
        axis.hist(values[y], bins, color="#ec4647", alpha=0.7, density=True, label="bad")
        axis.set_title(name, fontsize=9)
        axis.set_xlabel("log10(score)", fontsize=8)
        axis.set_yticks([])
    axes[0].legend(frameon=False, fontsize=8)
    figure.suptitle(title, x=0.01, ha="left", fontsize=9)
    figure.tight_layout()
    figure.savefig(directory / "bosch_scores.png", dpi=110)
    plt.close(figure)

    figure, axis = plt.subplots(figsize=(6, 4.5))
    for name, color in zip(methods, ("#9a9a9a", "#2f6fdb", "#1d8a5b", "#ec4647"), strict=True):
        precision, recall, _ = precision_recall_curve(y, test[name])
        axis.step(recall, precision, where="post", color=color, label=name)
    axis.axhline(y.mean(), color="#191919", ls=":", lw=1, label="hasard")
    axis.set_xlabel("rappel")
    axis.set_ylabel("précision")
    axis.set_title(title, fontsize=9, loc="left")
    axis.legend(frameon=False, fontsize=8)
    figure.tight_layout()
    figure.savefig(directory / "bosch_pr.png", dpi=110)
    plt.close(figure)
