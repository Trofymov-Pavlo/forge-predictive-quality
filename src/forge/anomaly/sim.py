"""The same kind of detector on simulated cycles, for the C16 policy. Source: SIM.

Fit on every train cycle (no hidden truth: a workshop does not know which cycles
were normal); thresholds from the validation scores of measured conforming
parts; the method is the one that best ranks the measured non-conforming parts
of validation. The hidden truth is used for the evaluation only.
"""

from pathlib import Path

import pandas as pd
from pydantic import Field

from forge.anomaly.detectors import METHODS, AnomalyDetector
from forge.anomaly.evaluation import evaluate_scores, table_row, thresholds_from_normals
from forge.config import Strict
from forge.evaluation.metrics import average_precision
from forge.features.metadata import FEATURE_GROUPS, SIGNAL

DEFECTS = ("chipping", "chatter")
FEATURES = [n for n in FEATURE_GROUPS[SIGNAL] if n not in {"signal_missing", "signal_degraded"}]
AMPLITUDE = ("power_rms_w", "vib_rms_g")
LOG_FEATURES = [n for n in FEATURES if "_band_" in n or n.endswith(("_std_w", "_std_g"))]
EVALUATED = ("calibration", "test")


class SimConfig(Strict):
    data: str = "data/sim/demo"
    also_evaluate: list[str] = Field(default_factory=list)
    seed: int = 0
    n_boot: int = Field(default=1000, gt=0)
    max_samples: int = 256


def load_frame(sim_dir: Path):
    """C08 features, partitions, measured labels, and the hidden truth for evaluation."""
    from forge.models.baselines import _data_sha256, _labelled, _load_inputs

    manifest, features, measurements, _, truth = _load_inputs(sim_dir)
    frame = _labelled(features, measurements, manifest["config"]["quality"])
    return frame, truth, _data_sha256(sim_dir, manifest), manifest


def fit(frame: pd.DataFrame, config: SimConfig):
    """Returns ``(detectors, chosen name, thresholds, validation PR-AUC)``. No truth here.

    Equal PR-AUC: the simplest method wins (order of ``METHODS``).
    """
    train = frame[frame["partition"] == "train"]
    validation = frame[frame["partition"] == "validation"]
    detectors, thresholds, ranking = {}, {}, {}
    measured = validation["nonconforming_measured"].notna().to_numpy()
    labels = validation.loc[measured, "nonconforming_measured"].astype(int).to_numpy()
    for method in METHODS:
        detector = AnomalyDetector(
            method,
            FEATURES,
            "machine_id",
            log_features=LOG_FEATURES,
            columns=AMPLITUDE,
            seed=config.seed,
            max_samples=config.max_samples,
        ).fit(train)
        scores = detector.score(validation)["anomaly_score"].to_numpy()
        known = scores[measured]
        finite = ~pd.isna(known)
        ranking[method] = (
            average_precision(labels[finite], known[finite]) if labels[finite].sum() else 0.0
        )
        thresholds[method] = thresholds_from_normals(known[finite][labels[finite] == 0])
        detectors[method] = detector
    return detectors, max(ranking, key=ranking.get), thresholds, ranking


def _assess(frame, truth, detectors, thresholds, config) -> dict:
    merged = frame[frame["partition"].isin(EVALUATED)].merge(
        truth[["cycle_id", "fault"]], on="cycle_id", how="left"
    )
    faults = merged["fault"].str.split("+")
    positive = faults.map(lambda f: bool(set(f) & set(DEFECTS))).to_numpy()
    blocks = (merged["machine_id"] + merged["end_ts"].dt.strftime("|%Y-%m-%d")).to_numpy()
    results = {}
    for method, detector in detectors.items():
        scores = detector.score(merged)["anomaly_score"].to_numpy()
        entry = evaluate_scores(
            positive,
            scores,
            thresholds[method],
            blocks,
            n_boot=config.n_boot,
            seed=config.seed,
        )
        entry["by_defect"] = {
            defect: {
                "cycles": int(mask.sum()),
                **{
                    f"recall {level:.0%}": float((scores[mask] > threshold).mean())
                    for level, threshold in thresholds[method].items()
                    if mask.sum()
                },
            }
            for defect in DEFECTS
            for mask in [faults.map(lambda f, d=defect: d in f).to_numpy() & ~pd.isna(scores)]
        }
        results[method] = entry
    return results


def evaluate(config: SimConfig, data_dir=None):
    """Returns ``(report, chosen detector)``."""
    from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit

    main = Path(data_dir or config.data)
    frame, truth, digest, manifest = load_frame(main)
    detectors, chosen, thresholds, ranking = fit(frame, config)
    scenarios = {manifest["config"]["name"]: _assess(frame, truth, detectors, thresholds, config)}
    for extra in config.also_evaluate:
        other, other_truth, _, other_manifest = load_frame(Path(extra))
        scenarios[other_manifest["config"]["name"]] = _assess(
            other, other_truth, detectors, thresholds, config
        )
    validation = frame[frame["partition"] == "validation"]
    nonconforming = int(validation["nonconforming_measured"].fillna(False).astype(bool).sum())
    tie = sum(v == ranking[chosen] for v in ranking.values()) > 1
    choice = f"Méthode choisie sur {nonconforming} pièces non conformes mesurées en validation"
    choice += (
        " ; à égalité, la plus simple est prise : ce choix n'apporte aucune information."
        if tie
        else "."
    )
    rows = [
        {"scénario": name, **table_row(m + (" (retenue)" if m == chosen else ""), entry)}
        for name, results in scenarios.items()
        for m, entry in results.items()
    ]
    report = ReportEnvelope(
        source=Source.SIM,
        data_sha256=digest,
        seed=config.seed,
        git_commit=current_git_commit(),
        versions=collect_versions(),
        config=config.model_dump(),
        partitions=dict(manifest["splits"]),
        metrics={
            "table": rows,
            "chosen": chosen,
            "validation_pr_auc_measured_nonconforming": ranking,
            "thresholds": {m: {f"{k:.0%}": v for k, v in t.items()} for m, t in thresholds.items()},
            "scenarios": scenarios,
        },
        limitations=[
            "Évaluation sur vérité simulée : positifs = cycles avec broutage ou ébréchure ; "
            "les autres défauts (dureté, usure accélérée...) comptent comme normaux.",
            "Entraînement sur tous les cycles de train, défauts compris (aucune étiquette).",
            "Seuils fixés sur les pièces mesurées conformes de validation, rares.",
            choice,
            "Un cycle sans signal valide n'a pas de score (colonne `unscored`), jamais un zéro.",
            "La signature des défauts est celle que le simulateur génère : ces chiffres ne "
            "disent rien d'une machine réelle.",
        ],
    )
    return report, detectors[chosen]
