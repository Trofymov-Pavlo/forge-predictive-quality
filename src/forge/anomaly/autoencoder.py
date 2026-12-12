"""Small 1D convolutional autoencoder on raw vibration windows (CPU, seeded).

The score of a file aggregates the reconstruction errors of its windows. Each
window loses its mean (gravity and mounting offset) and each axis is divided by
the standard deviation of the normal windows of the same operation.
"""

from pathlib import Path

import numpy as np
import pandas as pd
import torch
from torch import nn

AGGREGATIONS = {
    "mean": np.mean,
    "p95": lambda errors: np.quantile(errors, 0.95),
    "max": np.max,
}


def cut_windows(signal: np.ndarray, window: int) -> np.ndarray:
    """``(n, 3)`` -> ``(k, 3, window)``; the last window ends at the end of the signal."""
    if len(signal) < window:
        signal = np.pad(signal, ((0, window - len(signal)), (0, 0)), mode="wrap")
    starts = list(range(0, len(signal) - window + 1, window))
    if starts[-1] + window < len(signal):
        starts.append(len(signal) - window)
    windows = np.stack([signal[s : s + window] for s in starts]).astype(np.float32)
    windows -= windows.mean(axis=1, keepdims=True)
    return windows.transpose(0, 2, 1)


def _network(width: int) -> nn.Sequential:
    def down(i, o):
        return nn.Conv1d(i, o, 9, stride=4, padding=4)

    def up(i, o):
        return nn.ConvTranspose1d(i, o, 8, stride=4, padding=2)

    return nn.Sequential(
        *(down(3, width), nn.GELU(), down(width, 2 * width), nn.GELU(), down(2 * width, 8)),
        nn.GELU(),
        *(up(8, 2 * width), nn.GELU(), up(2 * width, width), nn.GELU(), up(width, 3)),
    )


class AutoencoderDetector:
    """Same interface as ``AnomalyDetector``; ``load_signal(row)`` gives ``(n, 3)``."""

    name = "autoencoder"

    def __init__(
        self,
        load_signal,
        group: str,
        *,
        window: int = 2048,
        width: int = 16,
        epochs: int = 15,
        windows_per_file: int = 20,
        batch: int = 128,
        learning_rate: float = 2e-3,
        patience: int = 3,
        aggregation: str = "mean",
        seed: int = 0,
    ):
        if window % 64:
            raise ValueError("window doit être un multiple de 64")
        self.load_signal, self.group = load_signal, group
        self.window, self.width, self.epochs = window, width, epochs
        self.windows_per_file, self.batch = windows_per_file, batch
        self.learning_rate, self.patience = learning_rate, patience
        self.aggregation, self.seed = aggregation, seed
        self.history: list[dict] = []

    def _sample(self, frame: pd.DataFrame, rng) -> tuple[np.ndarray, np.ndarray]:
        windows, keys = [], []
        for row in frame.to_dict("records"):
            cut = cut_windows(self.load_signal(row), self.window)
            if len(cut) > self.windows_per_file:
                cut = cut[np.sort(rng.choice(len(cut), self.windows_per_file, replace=False))]
            windows.append(cut)
            keys += [row[self.group]] * len(cut)
        return np.concatenate(windows), np.asarray(keys)

    def _scale(self, windows: np.ndarray, keys) -> np.ndarray:
        scaled = windows.copy()
        for key in np.unique(keys):
            scaled[keys == key] /= self.scales.get(key, self.default)[None, :, None]
        return scaled

    def fit(self, frame: pd.DataFrame, holdout: pd.DataFrame | None = None):
        for data in (frame, holdout):
            if data is not None and "label" in data and (data["label"] == "bad").any():
                raise ValueError("aucun processus `bad` n'est permis à l'ajustement")
        torch.manual_seed(self.seed)
        rng = np.random.default_rng(self.seed)
        windows, keys = self._sample(frame, rng)
        self.default = np.maximum(windows.std(axis=(0, 2)), 1e-6)
        self.scales = {
            key: np.maximum(windows[keys == key].std(axis=(0, 2)), 1e-6) for key in np.unique(keys)
        }
        train = torch.from_numpy(self._scale(windows, keys))
        check = None
        if holdout is not None and len(holdout):
            check = torch.from_numpy(self._scale(*self._sample(holdout, rng)))
        self.network = _network(self.width)
        optimiser = torch.optim.Adam(self.network.parameters(), lr=self.learning_rate)
        best, best_state, stale = np.inf, None, 0
        for epoch in range(self.epochs):
            self.network.train()
            total = 0.0
            order = torch.from_numpy(rng.permutation(len(train)))
            for start in range(0, len(train), self.batch):
                batch = train[order[start : start + self.batch]]
                loss = nn.functional.huber_loss(self.network(batch), batch)
                optimiser.zero_grad()
                loss.backward()
                optimiser.step()
                total += loss.item() * len(batch)
            record = {"epoch": epoch + 1, "train_loss": total / len(train)}
            if check is not None:
                record["holdout_error"] = float(self._errors(check).mean())
            self.history.append(record)
            watched = record.get("holdout_error", record["train_loss"])
            if watched < best - 1e-4:
                best, stale = watched, 0
                best_state = {k: v.clone() for k, v in self.network.state_dict().items()}
            else:
                stale += 1
                if stale >= self.patience:
                    break
        self.network.load_state_dict(best_state)
        return self

    def _errors(self, windows: torch.Tensor) -> np.ndarray:
        """Huber reconstruction error of each window."""
        self.network.eval()
        errors = []
        with torch.no_grad():
            for start in range(0, len(windows), self.batch):
                batch = windows[start : start + self.batch]
                loss = nn.functional.huber_loss(self.network(batch), batch, reduction="none")
                errors.append(loss.mean(dim=(1, 2)).numpy())
        return np.concatenate(errors)

    def window_errors(self, row) -> np.ndarray:
        windows = cut_windows(self.load_signal(row), self.window)
        keys = np.full(len(windows), row[self.group])
        return self._errors(torch.from_numpy(self._scale(windows, keys)))

    def score_all(self, frame: pd.DataFrame) -> pd.DataFrame:
        """One column per aggregation, so the choice on validation costs one pass."""
        rows = []
        for row in frame.to_dict("records"):
            errors = self.window_errors(row)
            rows.append({name: float(f(errors)) for name, f in AGGREGATIONS.items()})
        return pd.DataFrame(rows, index=frame.index)

    def score(self, frame: pd.DataFrame) -> pd.DataFrame:
        scores = self.score_all(frame)[self.aggregation].to_numpy()
        return pd.DataFrame({"cycle_id": frame["cycle_id"].to_numpy(), "anomaly_score": scores})

    def save(self, directory: str | Path) -> Path:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.name}.pt"
        state = {k: v for k, v in self.__dict__.items() if k not in ("load_signal", "network")}
        torch.save({"state": state, "weights": self.network.state_dict()}, path)
        return path

    @classmethod
    def load(cls, directory: str | Path, load_signal) -> "AutoencoderDetector":
        # own artefact: it holds numpy arrays, hence weights_only=False
        content = torch.load(Path(directory) / f"{cls.name}.pt", weights_only=False)
        detector = cls.__new__(cls)
        detector.__dict__.update(content["state"])
        detector.load_signal = load_signal
        detector.network = _network(detector.width)
        detector.network.load_state_dict(content["weights"])
        return detector
