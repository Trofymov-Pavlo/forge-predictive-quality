"""Detectors on per-cycle features: fit on normal data, score how far a cycle is.

Every detector scales each feature per group (operation for BOSCH, machine for
SIM) with the median and the inter-quartile range of its fit frame. A cycle
whose features are missing gets no score (NaN): nothing is imputed.
"""

from collections.abc import Sequence
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.covariance import LedoitWolf
from sklearn.ensemble import IsolationForest

METHODS = ("rms_spc", "iforest", "mahalanobis")
IQR_TO_SIGMA = 1.349


class AnomalyDetector:
    """``fit(frame)`` / ``score(frame) -> DataFrame[cycle_id, anomaly_score]`` / save / load.

    ``rms_spc`` is the workshop baseline: the largest absolute deviation of an
    amplitude feature (``columns``), as on a control chart per operation.
    """

    name = "anomaly"

    def __init__(
        self,
        method: str,
        features: Sequence[str],
        group: str,
        *,
        log_features: Sequence[str] = (),
        columns: Sequence[str] = (),
        seed: int = 0,
        **params,
    ):
        if method not in METHODS:
            raise ValueError(f"méthode inconnue : {method}")
        self.method, self.features, self.group = method, list(features), group
        self.log_features, self.columns = list(log_features), list(columns)
        self.seed, self.params = seed, params
        if method == "rms_spc" and not self.columns:
            raise ValueError("rms_spc : colonnes d'amplitude requises")

    def _raw(self, frame: pd.DataFrame) -> np.ndarray:
        values = frame[self.features].to_numpy(float).copy()
        for j, name in enumerate(self.features):
            if name in self.log_features:
                values[:, j] = np.log(np.maximum(values[:, j], 0.0) + 1e-9)
        return values

    def _scaled(self, frame: pd.DataFrame) -> np.ndarray:
        values = self._raw(frame)
        for i, key in enumerate(frame[self.group]):
            centre, scale = self.scales.get(key, self.default)
            values[i] = (values[i] - centre) / scale
        return values

    @staticmethod
    def _centre_scale(values: np.ndarray):
        low, centre, high = np.nanpercentile(values, [25, 50, 75], axis=0)
        scale = (high - low) / IQR_TO_SIGMA
        return centre, np.where(scale > 1e-9, scale, 1.0)

    def fit(self, frame: pd.DataFrame) -> "AnomalyDetector":
        if "label" in frame and (frame["label"] == "bad").any():
            raise ValueError("aucun processus `bad` n'est permis à l'ajustement")
        values = self._raw(frame)
        usable = np.isfinite(values).all(axis=1)
        if usable.sum() < 20:
            raise ValueError(f"{usable.sum()} cycles exploitables : trop peu pour ajuster")
        values, frame = values[usable], frame[usable]
        self.default = self._centre_scale(values)
        keys = frame[self.group].to_numpy()
        self.scales = {
            key: self._centre_scale(values[keys == key])
            for key in np.unique(keys)
            if (keys == key).sum() >= 5
        }
        scaled = self._scaled(frame)
        if self.method == "iforest":
            size = min(int(self.params.get("max_samples", 256)), len(scaled))
            self.model = IsolationForest(
                n_estimators=int(self.params.get("n_estimators", 300)),
                max_samples=size,
                random_state=self.seed,
            ).fit(scaled)
        elif self.method == "mahalanobis":
            self.model = LedoitWolf().fit(scaled)
        return self

    def score(self, frame: pd.DataFrame) -> pd.DataFrame:
        scaled = self._scaled(frame)
        usable = np.isfinite(scaled).all(axis=1)
        scores = np.full(len(frame), np.nan)
        if usable.any():
            inside = scaled[usable]
            if self.method == "iforest":
                scores[usable] = -self.model.score_samples(inside)
            elif self.method == "mahalanobis":
                scores[usable] = np.sqrt(self.model.mahalanobis(inside))
            else:
                columns = [self.features.index(c) for c in self.columns]
                scores[usable] = np.abs(inside[:, columns]).max(axis=1)
        return pd.DataFrame({"cycle_id": frame["cycle_id"].to_numpy(), "anomaly_score": scores})

    def save(self, directory: str | Path) -> Path:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.name}.joblib"
        joblib.dump(dict(self.__dict__), path)
        return path

    @classmethod
    def load(cls, directory: str | Path) -> "AnomalyDetector":
        detector = cls.__new__(cls)
        detector.__dict__.update(joblib.load(Path(directory) / f"{cls.name}.joblib"))
        return detector
