"""Flank-wear (VB) regression on the real NASA Milling runs (card C15). Source: NASA.

Protocol: leave-one-case-out over the 16 cases, so no run of a case is ever in both
train and test. Hyper-parameters are fixed in the configuration before any result is
read (16 cases are too few for a nested search). Only runs with a measured VB are
targets; missing VB is never imputed. Signal features are time-domain only: the file
does not give the sampling frequency of a run, so no spectral feature is invented.
"""

import hashlib
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch
import yaml
from pydantic import ValidationError
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from torch import nn

from forge.config import Strict
from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit
from forge.datasets import nasa_milling as nasa
from forge.evaluation.metrics import block_bootstrap_ci, regression_metrics
from forge.evaluation.reports import write_report
from forge.features.signal import TIME_FEATURES, signal_features
from forge.models.tabular import train_commands

CONDITIONS = ["doc_mm", "feed_mm_rev", "material"]
RANK = ["run", "time_min"]
ADC_LIMIT_V = 10.0  # every other run peaks at 9.995 V : the acquisition range
MODELS = ("mean", "baseline_rank_conditions", "ridge", "gbm", "cnn")


class GBMConfig(Strict):
    n_estimators: int
    max_depth: int
    learning_rate: float
    subsample: float


class CNNSettings(Strict):
    epochs: int
    lr: float
    channels: int
    downsample: int
    weight_decay: float


class BootstrapConfig(Strict):
    n_boot: int
    seed: int


class WearConfig(Strict):
    data: str = str(nasa.DEFAULT)
    seed: int = 0
    ridge_alpha: float
    gbm: GBMConfig
    cnn: CNNSettings
    bootstrap: BootstrapConfig


def load_dataset(data):
    """Measured runs only: table, signal features, and raw signals (n, channels, samples)."""
    runs = nasa.load_runs(data)
    measured = runs[runs.vb_mm.notna()].reset_index(drop=True)
    rows, signals, keep, excluded = [], [], [], []
    for case, run in zip(measured.case, measured.run, strict=True):
        raw = nasa.load_run_signals(data, int(case), int(run))
        peak = max(float(np.abs(v).max()) for v in raw.values())
        if not np.isfinite(peak) or peak > ADC_LIMIT_V:
            excluded.append({"case": int(case), "run": int(run), "peak_abs": peak})
            keep.append(False)
            continue
        keep.append(True)
        row = {}
        for channel in nasa.CHANNELS:
            for name, value in signal_features(raw[channel], 1.0, spectral=False).items():
                row[f"{channel}_{name}"] = value
        rows.append(row)
        signals.append(np.stack([raw[c] for c in nasa.CHANNELS]))
    measured = measured[keep].reset_index(drop=True)
    features = pd.DataFrame(rows)
    if not np.isfinite(features.to_numpy()).all():
        raise ValueError("variable de signal non finie : aucune imputation")
    return measured, features, np.stack(signals), excluded


class _Net(nn.Module):
    def __init__(self, channels, extra):
        super().__init__()
        self.conv = nn.Sequential(
            nn.Conv1d(6, channels, 7, stride=2, padding=3),
            nn.ReLU(),
            nn.Conv1d(channels, channels, 5, stride=2, padding=2),
            nn.ReLU(),
            nn.AdaptiveAvgPool1d(1),
        )
        self.head = nn.Sequential(nn.Linear(channels + extra, 16), nn.ReLU(), nn.Linear(16, 1))

    def forward(self, signal, extra):
        return self.head(torch.cat([self.conv(signal).flatten(1), extra], dim=1)).squeeze(1)


def _pool(signals, factor):
    n = signals.shape[2] // factor * factor
    return signals[:, :, :n].reshape(signals.shape[0], signals.shape[1], -1, factor).mean(3)


def fit_predict_cnn(settings, seed, train_signals, train_extra, y, test_signals, test_extra):
    torch.manual_seed(seed)
    torch.use_deterministic_algorithms(True)
    train_s, test_s = (
        _pool(train_signals, settings.downsample),
        _pool(test_signals, settings.downsample),
    )
    mean, std = train_s.mean((0, 2), keepdims=True), train_s.std((0, 2), keepdims=True) + 1e-9
    em, es = train_extra.mean(0), train_extra.std(0) + 1e-9
    ym, ys = float(y.mean()), float(y.std()) + 1e-9

    def tensor(a):
        return torch.tensor(a, dtype=torch.float32)

    xs, xe, yt = (
        tensor((train_s - mean) / std),
        tensor((train_extra - em) / es),
        tensor((y - ym) / ys),
    )
    net = _Net(settings.channels, train_extra.shape[1])
    optimizer = torch.optim.Adam(
        net.parameters(), lr=settings.lr, weight_decay=settings.weight_decay
    )
    for _ in range(settings.epochs):
        optimizer.zero_grad()
        nn.functional.mse_loss(net(xs, xe), yt).backward()
        optimizer.step()
    net.eval()
    with torch.no_grad():
        out = net(tensor((test_s - mean) / std), tensor((test_extra - em) / es)).numpy()
    return out * ys + ym


def leave_one_case_out(config, measured, features, signals):
    y = measured.vb_mm.to_numpy()
    cases = measured.case.to_numpy()
    full = pd.concat([measured[RANK + CONDITIONS], features], axis=1)
    base = measured[RANK + CONDITIONS]
    extra = measured[RANK + CONDITIONS].to_numpy(dtype=float)
    predictions = {m: np.full(len(y), np.nan) for m in MODELS}
    for case in np.unique(cases):
        test, train = cases == case, cases != case
        assert not set(cases[train]) & set(cases[test])
        predictions["mean"][test] = y[train].mean()
        ridge = lambda: make_pipeline(StandardScaler(), Ridge(alpha=config.ridge_alpha))  # noqa: E731
        predictions["baseline_rank_conditions"][test] = (
            ridge().fit(base[train], y[train]).predict(base[test])
        )
        predictions["ridge"][test] = ridge().fit(full[train], y[train]).predict(full[test])
        gbm = GradientBoostingRegressor(random_state=config.seed, **config.gbm.model_dump())
        predictions["gbm"][test] = gbm.fit(full[train], y[train]).predict(full[test])
        predictions["cnn"][test] = fit_predict_cnn(
            config.cnn,
            config.seed,
            signals[train],
            extra[train],
            y[train],
            signals[test],
            extra[test],
        )
    return y, cases, predictions


def evaluate(config: WearConfig):
    measured, features, signals, excluded = load_dataset(config.data)
    y, cases, predictions = leave_one_case_out(config, measured, features, signals)
    table = []
    for name in MODELS:
        pred = predictions[name]
        metrics = regression_metrics(y, pred, groups=cases)
        ci = block_bootstrap_ci(
            lambda y_true, y_pred: float(np.mean(np.abs(y_pred - y_true))),
            {"y_true": y, "y_pred": pred},
            cases,
            n_boot=config.bootstrap.n_boot,
            seed=config.bootstrap.seed,
        )
        table.append(
            {
                "model": name,
                "runs": metrics["n"],
                "mae_mm": metrics["mae"],
                "mae_ci_low": ci["low"],
                "mae_ci_high": ci["high"],
                "rmse_mm": metrics["rmse"],
                "bias_mm": metrics["bias"],
                "cases_better_than_baseline": int(
                    sum(
                        metrics["by_group"][str(c)]["mae"]
                        < regression_metrics(y, predictions["baseline_rank_conditions"], cases)[
                            "by_group"
                        ][str(c)]["mae"]
                        for c in np.unique(cases)
                    )
                )
                if name not in ("baseline_rank_conditions",)
                else None,
                "_by_case": metrics["by_group"],
            }
        )
    by_case = [
        {
            "case": int(c),
            "runs": int((cases == c).sum()),
            **{f"mae_{row['model']}": row["_by_case"][str(c)]["mae"] for row in table},
        }
        for c in np.unique(cases)
    ]
    for row in table:
        del row["_by_case"]
    digest = hashlib.sha256((Path(config.data) / "mill.mat").read_bytes()).hexdigest()
    return ReportEnvelope(
        source=Source.NASA,
        data_sha256=digest,
        seed=config.seed,
        git_commit=current_git_commit(),
        versions=collect_versions(),
        config=config.model_dump(),
        partitions={"scheme": "leave-one-case-out", "group": "case", "cases": 16},
        metrics={
            "target": "VB (mm), runs avec mesure",
            "features": {
                "signal_time_domain": len(TIME_FEATURES) * len(nasa.CHANNELS),
                "conditions": CONDITIONS,
                "rank": RANK,
            },
            "excluded_runs": excluded,
            "exclusion_rule": f"run écarté si une voie dépasse {ADC_LIMIT_V} V en valeur absolue (plage d'acquisition ; tous les autres runs restent sous 10 V)",
            "table": table,
            "by_case": by_case,
        },
        limitations=[
            "16 cas, 145 runs mesurés retenus (un run à amplitude aberrante, hors plage d'acquisition, est écarté et listé) : aucune conclusion au-delà de ce jeu ; les cas 9 à 16 répètent les réglages 1 à 8 avec d'autres plaquettes.",
            "Hyperparamètres fixés sans recherche ; un seul graine pour le CNN et le GBM.",
            "Intervalles bootstrap par cas (16 blocs) : larges, à lire comme un ordre de grandeur.",
            "Le rang et le temps du run, disponibles avant la mesure, portent l'essentiel du signal d'usure ; la baseline les utilise aussi.",
            "Variables temporelles seulement : la fréquence d'échantillonnage par run n'est pas fournie.",
            "Les importances et lectures physiques sont descriptives, pas causales.",
        ],
    )


def _cli_train(args) -> int:
    started = time.perf_counter()
    try:
        config = WearConfig.model_validate(
            yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
        )
        if args.data:
            config = config.model_copy(update={"data": args.data})
        report = evaluate(config)
        out = write_report(report, args.out)
    except (OSError, ValueError, KeyError, ValidationError) as error:
        print(f"forge train wear : {error}", file=sys.stderr)
        return 2
    print(f"{out} ({time.perf_counter() - started:.1f} s)")
    return 0


def register(subparsers):
    parser = train_commands(subparsers).add_parser(
        "wear", help="usure VB NASA (leave-one-case-out)"
    )
    parser.add_argument("--config", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--data", help="dossier NASA ; remplace la configuration")
    parser.set_defaults(func=_cli_train)
