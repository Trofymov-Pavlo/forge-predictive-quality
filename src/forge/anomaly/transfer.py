"""BOSCH M01/M02 → M03. Run with python -m forge.anomaly.transfer.

Freeze every variant before scoring the same future files. No target test
observation supplies a scale, an early-stopping loss or an aggregation choice.
"""

import argparse
import hashlib
from copy import deepcopy
from pathlib import Path

import numpy as np
import torch
import yaml

from forge.anomaly.autoencoder import AGGREGATIONS, AutoencoderDetector
from forge.anomaly.bosch import RMS_COLUMNS, BoschConfig, bosch_features, partitions
from forge.anomaly.detectors import AnomalyDetector
from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit
from forge.datasets import bosch
from forge.evaluation.metrics import average_precision, block_bootstrap_ci

BUDGETS = (0, 5, 10, 25, 50)
FINE_EPOCHS = 3
RATE_FACTOR = 0.1


def split(index, config):
    if config.target_machine != "M03" or set(index.machine) != {"M01", "M02", "M03"}:
        raise ValueError("transfert attendu de M01 et M02 vers M03")
    if index.file.duplicated().any() or index.sha256.duplicated().any():
        raise ValueError("fichier dupliqué")
    if not index.label.isin(["good", "bad"]).all():
        raise ValueError("étiquette inconnue")
    frame = index.sort_values("file").reset_index(drop=True).assign(cycle_id=lambda d: d.file)
    phase = partitions(frame, config.holdout, config.seed, config.target_machine)
    year = frame.period_start.dt.year
    target = phase == "test"
    normals = frame[target & (year == 2019) & (frame.label == "good")]
    if len(normals) < max(BUDGETS):
        raise ValueError("trop peu de fichiers normaux pour l’adaptation")
    order = np.random.default_rng(config.seed).permutation(len(normals))
    pool = normals.iloc[order[: max(BUDGETS)]]
    test = frame[target & year.isin([2020, 2021])]
    if test.label.nunique() != 2:
        raise ValueError("test sans les deux classes")
    return frame[phase == "train"], frame[phase == "validation"], pool, test


def adapt(source, normal):
    """Use exactly the same normal files and windows for each target method."""
    if normal.empty or not normal.label.eq("good").all() or not normal.machine.eq("M03").all():
        raise ValueError("adaptation réservée aux processus normaux de M03")
    scratch = AutoencoderDetector(
        source.load_signal,
        source.group,
        window=source.window,
        width=source.width,
        epochs=source.epochs,
        windows_per_file=source.windows_per_file,
        batch=source.batch,
        learning_rate=source.learning_rate,
        patience=source.patience,
        aggregation=source.aggregation,
        seed=source.seed,
    ).fit(normal)
    # Reuse the C13 scaler learned before scratch training, never its weights.
    scaled = deepcopy(source)
    scaled.scales.update(scratch.scales)
    tuned = deepcopy(scaled)
    rng = np.random.default_rng(source.seed)
    windows = torch.from_numpy(tuned._scale(*tuned._sample(normal, rng)))
    optimiser = torch.optim.Adam(tuned.network.parameters(), lr=source.learning_rate * RATE_FACTOR)
    tuned.network.train()
    for _ in range(FINE_EPOCHS):
        for indices in torch.from_numpy(rng.permutation(len(windows))).split(source.batch):
            batch = windows[indices]
            loss = torch.nn.functional.huber_loss(tuned.network(batch), batch)
            optimiser.zero_grad()
            loss.backward()
            optimiser.step()
    return {"recalage": scaled, "ajustement": tuned, "depuis zéro": scratch}


def fit_source(train, validation, config, load):
    model = AutoencoderDetector(load, "operation", seed=config.seed, **config.autoencoder)
    model.fit(train, validation[validation.label == "good"])
    scores = model.score_all(validation)
    y = (validation.label == "bad").to_numpy(int)
    model.aggregation = max(AGGREGATIONS, key=lambda key: average_precision(y, scores[key]))
    return model


def intervals(test, scores, reference, config):
    def ap(y, s):
        return average_precision(y, s) if y.any() else np.nan

    def difference(y, s, base):
        return ap(y, s) - ap(y, base)

    arrays = {"y": (test.label == "bad").to_numpy(int), "s": scores}
    params = dict(blocks=test.file, n_boot=config.n_boot, seed=config.seed)
    return {
        "ap": block_bootstrap_ci(ap, arrays, **params),
        "delta": block_bootstrap_ci(difference, arrays | {"base": reference}, **params),
    }


def evaluate(config):
    index = bosch.BoschIndex.load(config.data)
    train, validation, pool, test = split(index, config)
    source = fit_source(train, validation, config, bosch.load_signal)
    spc = AnomalyDetector(
        "rms_spc", RMS_COLUMNS, "operation", log_features=RMS_COLUMNS, columns=RMS_COLUMNS
    )
    spc.fit(bosch_features(train))
    models = {k: adapt(source, pool.iloc[:k]) for k in BUDGETS if k}
    reference = source.score(test).anomaly_score.to_numpy()
    fixed = {
        "sans adaptation": reference,
        "SPC RMS": spc.score(bosch_features(test)).anomaly_score.to_numpy(),
    }
    rows = []

    def record(method, k, scores):
        if not np.isfinite(scores).all():
            raise ValueError("score non fini")
        rows.append({"method": method, "k": k, **intervals(test, scores, reference, config)})

    for name, scores in fixed.items():
        record(name, 0, scores)
    for k, variants in models.items():
        for name, model in variants.items():
            record(name, k, model.score(test).anomaly_score.to_numpy())
    return ReportEnvelope(
        source=Source.BOSCH,
        seed=config.seed,
        data_sha256=hashlib.sha256(bosch.MANIFEST.read_bytes()).hexdigest(),
        versions=collect_versions(),
        git_commit=current_git_commit(),
        config=config.model_dump()
        | {
            "budgets": list(BUDGETS),
            "fine_epochs": FINE_EPOCHS,
            "fine_lr_factor": RATE_FACTOR,
            "aggregation": source.aggregation,
            "source_epochs": len(source.history),
            "protocol": "M01+M02 2019, adaptation M03 good 2019 par préfixes, test commun M03 2020–2021",
        },
        partitions={
            "train": len(train),
            "validation": len(validation),
            "adaptation_order": pool.file.tolist(),
            "test": len(test),
            "test_bad": int(test.label.eq("bad").sum()),
            "test_files_sha256": hashlib.sha256("\n".join(test.file).encode()).hexdigest(),
        },
        metrics={"results": rows, "prevalence": float(test.label.eq("bad").mean())},
        limitations=[
            "BOSCH · vibrations de fraisage, aucune donnée NTN. Une anomalie de processus ne décrit pas la qualité dimensionnelle.",
            "Peu de positifs. Les intervalles bootstrap par fichier ignorent la dépendance entre fichiers d’une séance et la variabilité du tirage d’adaptation. Tirages sans positif exclus.",
            "Un seul ordre d’adaptation. Le recalage conserve les échelles source pour les opérations absentes. Le modèle depuis zéro utilise son échelle globale pour ces opérations.",
            "La PR-AUC mesure le classement. Aucun seuil de production ni budget minimal fiable ne peut être déduit de cette courbe.",
            "Comparaisons exploratoires, sans correction multiple. Les écarts appariés comparent chaque méthode au réseau source figé. Le test diffère de C13 car il exclut toute l’année d’adaptation.",
        ],
    )


def plot(report, path):
    import matplotlib.pyplot as plt

    fig, (left, right) = plt.subplots(1, 2, figsize=(12, 5.6), layout="constrained")
    rows = report.metrics["results"]
    budgets = report.config["budgets"]
    colors = ["#35465c", "#976016", "#32ac98", "#233686", "#bb435c"]
    labels = ["Réseau source", "SPC RMS", "Recalage", "Ajustement fin", "Depuis zéro"]
    for method, color, label in zip(
        dict.fromkeys(r["method"] for r in rows), colors, labels, strict=True
    ):
        group = [r for r in rows if r["method"] == method]
        for ax, metric in [(left, "ap"), (right, "delta")]:
            x = [r["k"] for r in group]
            values = [r[metric] for r in group]
            fixed = x == [0]
            if fixed:
                x = [0, max(budgets)]
                values *= 2
            # Recalibration and fine tuning nearly coincide. Keep the true x positions.
            style = {"recalage": "s-", "ajustement": "o:"}.get(method, "o-")
            ax.plot(
                x,
                [v["estimate"] for v in values],
                "--" if fixed else style,
                markersize=8 if method == "recalage" else 5,
                markerfacecolor="white" if method == "recalage" else color,
                linewidth=2.6 if method == "recalage" else 1.6,
                color=color,
                label=label,
            )
            ax.fill_between(
                x, [v["low"] for v in values], [v["high"] for v in values], color=color, alpha=0.09
            )
    left.set_title("PR-AUC sur les fichiers futurs", loc="left")
    right.set_title("Écart apparié au réseau source", loc="left")
    for ax in (left, right):
        ax.set_xticks(budgets)
        ax.set_xlabel("Fichiers normaux de M03 pour l’adaptation")
        ax.grid(axis="y", alpha=0.22)
        ax.spines[["top", "right"]].set_visible(False)
    p = report.partitions
    fig.suptitle(
        f"BOSCH   /   M01 + M02 → M03     ·     {p['test_bad']} anomalies sur {p['test']} fichiers\nIntervalles à {rows[0]['ap']['level']:.0%} par bootstrap de fichiers",
        fontsize=14,
    )
    fig.legend(
        *left.get_legend_handles_labels(), loc="outside lower center", ncols=5, frameon=False
    )
    fig.savefig(path, dpi=160)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("artifacts/transfer"))
    args = parser.parse_args()
    settings = yaml.safe_load(Path("configs/train/anomaly_bosch.yaml").read_text())
    if settings.pop("source") != "BOSCH":
        raise ValueError("source BOSCH obligatoire")
    torch.set_num_threads(2)
    report = evaluate(BoschConfig.model_validate(settings))
    report.write(args.out / "transfer.json")
    plot(report, args.out / "transfer.png")


if __name__ == "__main__":
    main()
