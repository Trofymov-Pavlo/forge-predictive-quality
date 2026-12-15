"""The models Forge decides with, all fitted on one history run. Source: SIM.

Prediction (C10), conformal interval per machine (C12), anomaly detector (C13)
and drift monitor (C14), each fitted on its own partition of the history:
train, validation and calibration. ``truth/`` is never read here. C18 will
replace ``fit_models`` by loading a registered artifact.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from forge.anomaly import sim as anomaly_sim
from forge.anomaly.detectors import AnomalyDetector
from forge.evaluation.splits import bounds_from_manifest, temporal_split
from forge.features.build import build_features
from forge.models.baselines import TARGET, _data_sha256, _labelled
from forge.models.conformal import ConformalWrapper
from forge.models.tabular import TabularQualityModel, TrainConfig
from forge.monitoring.drift import DriftConfig, DriftMonitor, run_stream

ANOMALY_LEVEL = 0.01  # false-alarm level of the C13 threshold used by the rule


@dataclass
class ForgeModels:
    quality: TabularQualityModel
    conformal: ConformalWrapper
    anomaly: AnomalyDetector
    anomaly_threshold: float
    drift: DriftMonitor  # calibrated; every run works on its own copy
    tolerance_um: float
    data_sha256: str

    @property
    def version(self) -> str:
        return f"c16-{self.data_sha256[:12]}"

    def infer(self, rows: list[dict]) -> list[dict]:
        """One result per C08 feature row; rows of several machines or runs may be mixed."""
        frame = pd.DataFrame(rows)
        prediction = self.quality.predict(frame)
        interval = self.conformal.predict_interval(frame, prediction=prediction)
        scores = self.anomaly.score(frame)["anomaly_score"].to_numpy(float)
        return [
            {
                "pred_bore_um": float(point),
                "p_nonconforming": float(risk),
                "lo_um": float(lo),
                "hi_um": float(hi),
                "state": str(state),
                "anomaly_score": None if np.isnan(score) else float(score),
            }
            for point, risk, lo, hi, state, score in zip(
                prediction["pred_bore_dev_um"],
                prediction["p_nonconforming"],
                interval["lo_um"],
                interval["hi_um"],
                interval["state"],
                scores,
                strict=True,
            )
        ]


def load_history(history: str | Path):
    """Labelled C08 frame of the history run with its partitions, without the hidden truth."""
    history = Path(history)
    manifest = json.loads((history / "manifest.json").read_text(encoding="utf-8"))
    features, _ = build_features(history / "curated")
    features["partition"] = temporal_split(
        features["end_ts"], bounds_from_manifest(manifest)
    ).to_numpy()
    measurements = pd.read_parquet(history / "curated" / "measurements.parquet")
    frame = _labelled(features, measurements, manifest["config"]["quality"])
    return frame, manifest, _data_sha256(history, manifest)


def fit_models(
    history: str | Path,
    train: TrainConfig,
    seed: int = 0,
    drift_config: DriftConfig | None = None,
) -> ForgeModels:
    frame, manifest, digest = load_history(history)
    quality = manifest["config"]["quality"]
    train_frame = frame[frame["partition"] == "train"]
    validation = frame[(frame["partition"] == "validation") & frame[TARGET].notna()]
    model = TabularQualityModel(
        quality,
        grid=train.grid,
        seed=seed,
        time_budget_s=train.time_budget_s,
        quantiles=train.quantiles,
    ).fit(train_frame, validation)
    tolerance = float(quality["bore_tolerance_um"])
    conformal = ConformalWrapper(model, "mondrian", tolerance_um=tolerance).calibrate(
        frame[frame["partition"] == "calibration"]
    )
    detectors, chosen, thresholds, _ = anomaly_sim.fit(frame, anomaly_sim.SimConfig(seed=seed))

    predictions = model.predict(frame)["pred_bore_dev_um"].to_numpy(float)
    monitor = DriftMonitor(drift_config or DriftConfig(seed=seed)).fit(
        train_frame, predictions[(frame["partition"] == "train").to_numpy()]
    )
    # As in C14: thresholds fixed on the first half of validation, then the rest is replayed.
    stream = frame.assign(prediction_um=predictions)
    stream = stream[stream["partition"] == "validation"].sort_values(["end_ts", "cycle_id"])
    run_stream(monitor, stream, stream["prediction_um"].to_numpy(), stream["end_ts"].median())
    return ForgeModels(
        quality=model,
        conformal=conformal,
        anomaly=detectors[chosen],
        anomaly_threshold=float(thresholds[chosen][ANOMALY_LEVEL]),
        drift=monitor,
        tolerance_um=tolerance,
        data_sha256=digest,
    )
