"""SIM virtual metrology from the two raw acquisition windows.

Each input row carries the C08 cycle identifiers and a `signals` mapping in
FeatureStream format: channel -> (samples, sample_rate_hz). The full model
also consumes C08 context. Missing and degraded acquisitions are masked
before convolution; the network sees availability indicators.
"""

import hashlib
import json
import platform
import subprocess
import sys
import time
from collections.abc import Mapping
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

import numpy as np
import pandas as pd
import torch
import yaml
from pydantic import Field, field_validator, model_validator
from torch import nn

from forge.config import Strict
from forge.contracts import (
    ReportEnvelope,
    Source,
    collect_versions,
    current_git_commit,
    fingerprint,
)
from forge.evaluation.reports import write_report
from forge.evaluation.splits import bounds_from_manifest, temporal_split
from forge.features.build import _signals_by_cycle, build_features, load_tables
from forge.features.metadata import CONTEXT, FEATURE_GROUPS
from forge.features.signal import POWER_CHANNEL, VIB_CHANNEL
from forge.models.baselines import TARGET, _data_sha256, _labelled
from forge.models.tabular import (
    LABEL,
    _compare,
    _Test,
    _threshold,
    load_train_config,
    nonconforming_label,
    train_commands,
)
from forge.sim.physics import POWER_WINDOW_S, VIB_WINDOW_S

CHANNELS = (POWER_CHANNEL, VIB_CHANNEL)
PREDICTIONS = ("pred_bore_dev_um", "p_nonconforming")
CHECKPOINT_VERSION = 1


class CNNHyperparameters(Strict):
    epochs: int = Field(default=30, gt=0)
    patience: int = Field(default=6, gt=0)
    batch_size: int = Field(default=128, gt=0)
    learning_rate: float = Field(default=0.002, gt=0, allow_inf_nan=False)
    channels: int = Field(default=12, gt=0)
    pc_weight: float = Field(default=1.0, gt=0, allow_inf_nan=False)
    power_rate_hz: float = Field(default=250, gt=0, allow_inf_nan=False)
    vibration_rate_hz: float = Field(default=1000, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _nonempty_windows(self):
        if any(count < 1 for _, count in self.windows.values()):
            raise ValueError("au moins un échantillon par fenêtre requis")
        return self

    @property
    def windows(self):
        return {
            POWER_CHANNEL: (self.power_rate_hz, round(self.power_rate_hz * POWER_WINDOW_S)),
            VIB_CHANNEL: (
                self.vibration_rate_hz,
                round(self.vibration_rate_hz * VIB_WINDOW_S),
            ),
        }


class CNNConfig(CNNHyperparameters):
    seed: int = Field(default=0, ge=0, lt=2**32)
    signal_only: bool = False


class CNNTrainConfig(Strict):
    data: str
    tabular_config: str = "configs/train/tabular.yaml"
    model: CNNHyperparameters = Field(default_factory=CNNHyperparameters)
    seeds: list[int] = [0, 1, 2]
    n_boot: int = Field(default=1000, gt=0)
    latency_cycles: int = Field(default=200, gt=0)
    cpu_threads: int = Field(default=1, gt=0)

    @field_validator("seeds")
    @classmethod
    def _seeds(cls, seeds):
        if not seeds or len(set(seeds)) != len(seeds) or not all(0 <= s < 2**32 for s in seeds):
            raise ValueError("graines distinctes dans [0, 2**32) requises")
        return seeds


class _Network(nn.Module):
    def __init__(self, width: int, n_context: int):
        super().__init__()
        self.power = self._branch(width)
        self.vibration = self._branch(width)
        self.fusion = nn.Sequential(nn.Linear(width * 2 + n_context + 2, width * 2), nn.SiLU())
        self.bore = nn.Linear(width * 2, 1)
        self.nonconforming = nn.Linear(width * 2, 1)

    @staticmethod
    def _branch(width):
        return nn.Sequential(
            nn.Conv1d(1, width, kernel_size=9, padding=4),
            nn.SiLU(),
            nn.Conv1d(width, width, kernel_size=5, padding=2, stride=2),
            nn.SiLU(),
            nn.AdaptiveAvgPool1d(1),
            nn.Flatten(1),
        )

    def forward(self, power, vibration, available, context):
        features = torch.cat(
            (
                self.power(power) * available[:, :1],
                self.vibration(vibration) * available[:, 1:],
                available,
                context,
            ),
            dim=1,
        )
        fused = self.fusion(features)
        return self.bore(fused).squeeze(1), self.nonconforming(fused).squeeze(1)


@contextmanager
def _deterministic(seed):
    previous = torch.are_deterministic_algorithms_enabled()
    warn_only = torch.is_deterministic_algorithms_warn_only_enabled()
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(seed)
        torch.use_deterministic_algorithms(True)
        try:
            yield
        finally:
            torch.use_deterministic_algorithms(previous, warn_only=warn_only)


class CNNQualityModel:
    """Two CNN branches and two heads, fitted on measured SIM parts."""

    name = "cnn"

    def __init__(self, quality: Mapping, config: CNNConfig | None = None):
        self.quality = dict(quality)
        self.config = config or CNNConfig()
        self.context_columns = () if self.config.signal_only else FEATURE_GROUPS[CONTEXT]
        self.network = None

    def _raw_inputs(self, frame):
        available = np.zeros((len(frame), len(CHANNELS)), dtype=bool)
        windows = self.config.windows
        waves = [np.zeros((len(frame), windows[c][1]), dtype=np.float32) for c in CHANNELS]
        for i, (cycle_id, status, signals) in enumerate(
            frame[["cycle_id", "signal_status", "signals"]].itertuples(index=False, name=None)
        ):
            if status != "ok":
                continue
            for j, channel in enumerate(CHANNELS):
                if channel not in signals:
                    continue
                values, rate = signals[channel]
                rate_expected, count = windows[channel]
                values = np.asarray(values, dtype=np.float32)
                if (
                    rate != rate_expected
                    or values.shape != (count,)
                    or not np.isfinite(values).all()
                ):
                    raise ValueError(
                        f"{cycle_id}, {channel} : {count} échantillons finis à {rate_expected:g} Hz requis"
                    )
                waves[j][i] = values
                available[i, j] = True
        context = frame[list(self.context_columns)].to_numpy(dtype=np.float32)
        return waves, available, context

    def _fit_normalization(self, raw):
        waves, available, context = raw
        self.signal_stats = []
        for j, wave in enumerate(waves):
            valid = wave[available[:, j]]
            mean, scale = (float(valid.mean()), float(valid.std())) if valid.size else (0.0, 1.0)
            self.signal_stats.append((mean, scale or 1.0))
        self.context_stats = []
        for column in context.T:
            valid = column[np.isfinite(column)]
            mean, scale = (float(valid.mean()), float(valid.std())) if valid.size else (0.0, 1.0)
            self.context_stats.append((mean, scale or 1.0))

    def _normalize(self, raw):
        waves, available, context = raw
        normalized = []
        for j, (wave, (mean, scale)) in enumerate(zip(waves, self.signal_stats, strict=True)):
            wave = (wave - mean) / scale
            wave[~available[:, j]] = 0.0
            normalized.append(torch.from_numpy(wave[:, None, :]))
        means, scales = np.asarray(self.context_stats, dtype=np.float32).reshape(-1, 2).T
        missing = ~np.isfinite(context)
        context = (np.where(missing, means, context) - means) / scales
        context = np.concatenate((context, missing.astype(np.float32)), axis=1)
        return (
            *normalized,
            torch.from_numpy(available.astype(np.float32)),
            torch.from_numpy(context),
        )

    def _new_network(self):
        return _Network(self.config.channels, len(self.context_columns) * 2)

    def fit(self, train_frame: pd.DataFrame, validation_frame: pd.DataFrame):
        train = train_frame[train_frame[TARGET].notna()]
        validation = validation_frame[validation_frame[TARGET].notna()]
        if train.empty or validation.empty:
            raise ValueError("pièces mesurées requises dans train et dans validation")
        train_raw = self._raw_inputs(train)
        self._fit_normalization(train_raw)
        train_x = self._normalize(train_raw)
        val_x = self._normalize(self._raw_inputs(validation))
        train_y = torch.tensor(train[TARGET].to_numpy(), dtype=torch.float32)
        val_y = torch.tensor(validation[TARGET].to_numpy(), dtype=torch.float32)
        train_class = torch.tensor(
            nonconforming_label(train, self.quality).to_numpy(), dtype=torch.float32
        )
        val_class = torch.tensor(
            nonconforming_label(validation, self.quality).to_numpy(), dtype=torch.float32
        )
        positives = int(train_class.sum())
        negatives = len(train) - positives
        weight = torch.tensor(negatives / positives if positives and negatives else 1.0)
        self.label_counts = {
            "train": {"n": len(train), "positives": positives},
            "validation": {"n": len(validation), "positives": int(val_class.sum())},
        }
        with _deterministic(self.config.seed):
            self._fit(train_x, train_y, train_class, val_x, val_y, val_class, weight)
        return self

    def _fit(self, train_x, train_y, train_class, val_x, val_y, val_class, weight):
        network = self._new_network()
        optimizer = torch.optim.Adam(network.parameters(), lr=self.config.learning_rate)
        huber = nn.HuberLoss()
        bce = nn.BCEWithLogitsLoss(pos_weight=weight)
        batches = self.config.batch_size
        best_loss = float("inf")
        self.history = []
        for epoch in range(1, self.config.epochs + 1):
            network.train()
            train_loss = 0.0
            for indices in torch.randperm(len(train_y)).split(batches):
                point, logit = network(*(x[indices] for x in train_x))
                loss = huber(point, train_y[indices]) + self.config.pc_weight * bce(
                    logit, train_class[indices]
                )
                optimizer.zero_grad()
                loss.backward()
                optimizer.step()
                train_loss += loss.item() * len(indices)
            network.eval()
            with torch.inference_mode():
                outputs = [
                    network(*(x[start : start + batches] for x in val_x))
                    for start in range(0, len(val_y), batches)
                ]
                point, logit = (torch.cat(parts) for parts in zip(*outputs, strict=True))
                val_loss = (
                    huber(point, val_y) + self.config.pc_weight * bce(logit, val_class)
                ).item()
                val_mae = (point - val_y).abs().mean().item()
            if not np.isfinite(val_loss):
                raise ValueError("perte de validation non finie")
            self.history.append(
                {
                    "epoch": epoch,
                    "train_loss": train_loss / len(train_y),
                    "validation_loss": val_loss,
                    "validation_mae_um": val_mae,
                }
            )
            if val_loss < best_loss:
                self.best_epoch = epoch
                best_loss = val_loss
                state = deepcopy(network.state_dict())
            if epoch - self.best_epoch >= self.config.patience:
                break
        network.load_state_dict(state)
        self.network = network.eval()

    def predict(self, frame: pd.DataFrame) -> pd.DataFrame:
        if self.network is None:
            raise ValueError("modèle CNN non entraîné")
        result = frame[["cycle_id"]].copy()
        if frame.empty:
            return result.assign(**dict.fromkeys(PREDICTIONS, np.nan))
        batches = self.config.batch_size
        points, scores = [], []
        with torch.inference_mode():
            for start in range(0, len(frame), batches):
                batch = frame.iloc[start : start + batches]
                point, logit = self.network(*self._normalize(self._raw_inputs(batch)))
                points.append(point.numpy())
                scores.append(logit.sigmoid().numpy())
        result[PREDICTIONS[0]] = np.concatenate(points)
        result[PREDICTIONS[1]] = np.concatenate(scores)
        return result

    def save(self, directory: str | Path):
        if self.network is None:
            raise ValueError("modèle CNN non entraîné")
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        torch.save(
            {
                "version": CHECKPOINT_VERSION,
                "quality": self.quality,
                "config": self.config.model_dump(),
                "signal_stats": self.signal_stats,
                "context_columns": self.context_columns,
                "context_stats": self.context_stats,
                "state": self.network.state_dict(),
                "history": self.history,
                "best_epoch": self.best_epoch,
                "label_counts": self.label_counts,
            },
            directory / "cnn.pt",
        )

    @classmethod
    def load(cls, directory: str | Path):
        state = torch.load(Path(directory) / "cnn.pt", map_location="cpu", weights_only=True)
        if state["version"] != CHECKPOINT_VERSION:
            raise ValueError(f"version CNN incompatible : {state['version']}")
        model = cls(state["quality"], CNNConfig.model_validate(state["config"]))
        if model.context_columns != state["context_columns"]:
            raise ValueError("colonnes de contexte CNN incompatibles")
        for field in ("signal_stats", "context_stats", "history", "best_epoch", "label_counts"):
            setattr(model, field, state[field])
        with torch.random.fork_rng(devices=[]):
            model.network = model._new_network()
        model.network.load_state_dict(state["state"])
        model.network.eval()
        return model


def _latency(model, frame, cycles):
    """CPU, batch size one, from a ready C08 row and raw samples to both outputs."""
    indices = np.linspace(0, len(frame) - 1, min(cycles, len(frame)), dtype=int)
    samples = [frame.iloc[[i]] for i in indices]
    for sample in samples[:10]:
        model.predict(sample)
    elapsed = []
    for sample in samples:
        started = time.perf_counter_ns()
        model.predict(sample)
        elapsed.append((time.perf_counter_ns() - started) / 1e6)
    cpu = platform.processor() or platform.machine()
    if sys.platform == "darwin":
        identification = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True
        )
        cpu = identification.stdout.strip() or cpu
    return {
        "cycles": len(elapsed),
        "cpu": cpu,
        "batch_size": 1,
        "torch_threads": torch.get_num_threads(),
        "platform": platform.platform(),
        "p50_ms": float(np.median(elapsed)),
        "p95_ms": float(np.percentile(elapsed, 95)),
    }


def _comparison(config, frame, test, models, validation, fit_runs, quality):
    reference_config = load_train_config(config.tabular_config)
    _, rows, details = _compare(frame, test, reference_config, quality)
    names = {False: "CNN + contexte", True: "CNN signaux seuls"}
    for signal_only, name in names.items():
        metrics = []
        for seed, model in zip(config.seeds, models[signal_only], strict=True):
            scores_val = model.predict(validation)[PREDICTIONS[1]].to_numpy()
            threshold = _threshold(validation, scores_val)
            prediction = model.predict(test.frame)
            result = test.evaluate(
                prediction[PREDICTIONS[0]].to_numpy(),
                prediction[PREDICTIONS[1]].to_numpy(),
                threshold,
            )
            metrics.append(result)
            fit_runs[signal_only][seed]["metrics"] = result
        primary = metrics[0]
        rows.append(test.row(name, primary))
        details[name] = primary
    return rows, details


def _seed_summary(config, fit_runs):
    rows = []
    for signal_only, runs in fit_runs.items():
        name = "CNN signaux seuls" if signal_only else "CNN + contexte"
        test = [run["metrics"]["simulated_truth_all_parts"] for run in runs.values()]
        for label, key in (("MAE (µm)", "mae_ci"), ("PR-AUC", "pr_auc_ci")):
            values = np.asarray([result[key]["estimate"] for result in test])
            if not np.isfinite(values).all():
                mean = variance = None
            else:
                mean = float(values.mean())
                variance = float(values.var(ddof=1)) if len(values) > 1 else None
            rows.append(
                {
                    "modèle": name,
                    "métrique sur vérité SIM": label,
                    **dict(zip((f"graine {seed}" for seed in config.seeds), values, strict=True)),
                    "moyenne": mean,
                    "variance échantillon": variance,
                }
            )
    return rows


def evaluate(config: CNNTrainConfig, data_dir: str | Path | None = None):
    """Train with C07 partitions, then compare to C09/C10 on identical test rows."""
    sim_dir = Path(data_dir or config.data)
    manifest = json.loads((sim_dir / "manifest.json").read_text(encoding="utf-8"))
    quality = manifest["config"]["quality"]
    timezone = manifest["config"]["calendar"]["timezone"]

    tables = load_tables(sim_dir / "curated")
    features, _ = build_features(tables)
    features["partition"] = temporal_split(
        features["end_ts"], bounds_from_manifest(manifest)
    ).to_numpy()
    signals = _signals_by_cycle(tables["signals"])
    features["signals"] = [signals.get(cycle_id, {}) for cycle_id in features["cycle_id"]]
    frame = _labelled(features, tables["measurements"], quality)
    frame[LABEL] = nonconforming_label(frame, quality)
    train = frame[frame["partition"] == "train"]
    validation = frame[(frame["partition"] == "validation") & frame[TARGET].notna()]

    models = {False: [], True: []}
    fit_runs = {False: {}, True: {}}
    started = time.perf_counter()
    for signal_only in models:
        for seed in config.seeds:
            settings = CNNConfig(**config.model.model_dump(), signal_only=signal_only, seed=seed)
            begin = time.perf_counter()
            model = CNNQualityModel(quality, settings).fit(train, validation)
            models[signal_only].append(model)
            fit_runs[signal_only][seed] = {
                "fit_seconds": time.perf_counter() - begin,
                "best_epoch": model.best_epoch,
                "parameters": sum(p.numel() for p in model.network.parameters()),
                "labels": model.label_counts,
                "history": model.history,
            }
    fit_seconds = time.perf_counter() - started

    truth = pd.read_parquet(sim_dir / "truth" / "truth.parquet")
    primary = models[False][0]
    test = _Test(frame, truth, timezone, config.n_boot, config.seeds[0])
    rows, details = _comparison(config, frame, test, models, validation, fit_runs, quality)
    digest = hashlib.sha256()
    data_hashes = {
        "curated_tables_without_signals": _data_sha256(sim_dir, manifest),
        "signals": fingerprint(tables["signals"], "signals"),
        "simulated_truth": fingerprint(truth, "truth"),
    }
    for value in data_hashes.values():
        digest.update(bytes.fromhex(value))
    report = ReportEnvelope(
        source=Source.SIM,
        data_sha256=digest.hexdigest(),
        seed=config.seeds[0],
        git_commit=current_git_commit(),
        versions=collect_versions(),
        config={
            "scenario": manifest["scenario"],
            "quality": quality,
            "train": {**config.model_dump(), "data": sim_dir.as_posix()},
            "tabular_reference": load_train_config(config.tabular_config).model_dump(),
            "data_hashes": data_hashes,
            "bootstrap_blocks": "machine x poste (jour local, matin/après-midi)",
            "threshold_costs": {"false_negative": 10, "false_positive": 1, "note": "hypothétiques"},
        },
        partitions=dict(manifest["splits"]),
        metrics={
            "table": rows,
            "seed_table": _seed_summary(config, fit_runs),
            "models": details,
            "cnn_with_context_runs": fit_runs[False],
            "cnn_signal_only_runs": fit_runs[True],
            "cnn_fit_seconds_all_runs": fit_seconds,
            "test_blocks": int(np.unique(test.blocks).size),
            "test_signal_status": test.frame["signal_status"].value_counts().to_dict(),
            "latency": _latency(primary, test.frame, config.latency_cycles),
            "latency_signal_only": _latency(models[True][0], test.frame, config.latency_cycles),
        },
        limitations=[
            "Évaluation sur vérité simulée (SIM). Le score de non-conformité n'est pas calibré.",
            "Étiquette mesurée : Ra ou circularité absents signifient que le critère n'a pas été contrôlé.",
            "Les intervalles bootstrap portent sur les blocs du test pour la première graine. "
            "La variance entre graines est rapportée séparément.",
            "Les fenêtres et fréquences d'acquisition sont fixes. Les signaux absents ou dégradés "
            "sont masqués ; le CNN signaux seuls ne peut alors se baser que sur leur disponibilité.",
            "La latence inclut la mise en forme des signaux du cycle, hors construction des variables C08 et E/S.",
        ],
    )
    return report, primary


def _plot_history(report, path):
    from matplotlib.figure import Figure

    figure = Figure(figsize=(10, 4), layout="constrained")
    for axis, key, title in zip(
        figure.subplots(1, 2),
        ("cnn_with_context_runs", "cnn_signal_only_runs"),
        ("CNN + contexte", "CNN signaux seuls"),
        strict=True,
    ):
        for index, (seed, run) in enumerate(report.metrics[key].items()):
            history = pd.DataFrame(run["history"])
            color = f"C{index % 10}"
            axis.plot(
                history["epoch"], history["validation_loss"], color=color, label=f"Graine {seed}"
            )
            axis.plot(history["epoch"], history["train_loss"], "--", color=color, alpha=0.6)
            best = history.loc[history["epoch"] == run["best_epoch"]].iloc[0]
            axis.scatter(best["epoch"], best["validation_loss"], color=color)
        axis.set(title=title, xlabel="Époque", ylabel="Perte Huber + BCE pondérée")
        axis.legend()
    figure.suptitle("SIM · apprentissage (pointillés) et validation")
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=135)


def _cli_train(args) -> int:
    started = time.perf_counter()
    try:
        config = CNNTrainConfig.model_validate(
            yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
        )
        torch.set_num_threads(config.cpu_threads)
        report, model = evaluate(config, args.data)
        output = Path(args.out)
        model.save(args.model_dir or output.parent.parent / "models" / output.stem)
        write_report(report, output)
        if args.figures:
            _plot_history(report, Path(args.figures) / f"{output.stem}_learning.png")
    except (OSError, ValueError) as error:
        print(f"forge train cnn : {error}", file=sys.stderr)
        return 2
    print(f"{output} ({time.perf_counter() - started:.1f} s)")
    return 0


def register(subparsers):
    parser = train_commands(subparsers).add_parser("cnn", help="métrologie virtuelle 1D-CNN (SIM)")
    parser.add_argument("--config", required=True, help="configuration YAML")
    parser.add_argument("--out", required=True, help="rapport JSON (ReportEnvelope)")
    parser.add_argument("--data", help="dossier du scénario ; remplace la configuration")
    parser.add_argument("--model-dir", help="dossier du modèle (défaut : ../models/<rapport>)")
    parser.add_argument("--figures", help="dossier des courbes PNG (matplotlib, extra dev)")
    parser.set_defaults(func=_cli_train)
