"""Optional SIM shadow inference. Run uvicorn forge.serving.onnx_backend:factory --factory."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from fastapi import HTTPException

from forge.models.cnn import CNNConfig, CNNQualityModel
from forge.registry import current_bundle, digest

INPUTS = ("power", "vibration", "available", "context")


class Runtime:
    def __init__(self, path):
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(path), sess_options=options, providers=["CPUExecutionProvider"]
        )

    def __call__(self, *args):
        arrays = {name: x.numpy() for name, x in zip(INPUTS, args, strict=True)}
        return tuple(torch.from_numpy(x) for x in self.session.run(None, arrays))


def load_backend(folder, backend):
    folder = Path(folder)
    metadata = json.loads((folder / "metadata.json").read_bytes())
    if backend not in ("torch", "onnxruntime"):
        raise ValueError("backend CNN inconnu")
    name = "cnn.pt" if backend == "torch" else "cnn.onnx"
    if digest((folder / name).read_bytes()) != metadata["sha256"][name]:
        raise ValueError("empreinte CNN invalide")
    if backend == "torch":
        return CNNQualityModel.load(folder)
    model = CNNQualityModel(metadata["quality"], CNNConfig.model_validate(metadata["config"]))
    if list(model.context_columns) != metadata["context_columns"]:
        raise ValueError("contexte CNN incompatible")
    model.signal_stats = metadata["signal_stats"]
    model.context_stats = metadata["context_stats"]
    model.network = Runtime(folder / name)
    return model


def shadow_app(bundle, folder, backend, audit_path):
    from forge.serving.api import create_app

    model = load_backend(folder, backend)
    meta = json.loads((Path(folder) / "metadata.json").read_bytes())
    if meta["bundle_id"] != bundle.bundle_id:
        raise ValueError("export lié à un autre paquet")
    service = create_app(bundle, audit_path)

    @service.get("/v1/decisions/{decision_id}/cnn")
    def score(decision_id: str):
        if not Path(audit_path).is_file():
            raise HTTPException(404, "décision inconnue")
        with closing(
            sqlite3.connect(Path(audit_path).resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            row = db.execute(
                """SELECT body,response FROM audit
                WHERE path='/v1/cycles' AND status=200 AND bundle_id=?
                AND json_extract(response,'$.decision_id')=? ORDER BY id DESC LIMIT 1""",
                (bundle.bundle_id, decision_id),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "décision inconnue")
        cycle, record = map(json.loads, row)
        signals = {
            key: (values, model.config.windows[key][0])
            for key, values in (cycle.get("signals") or {}).items()
            if values is not None
        }
        features = {k: np.nan if v is None else v for k, v in record["features"].items()}
        frame = pd.DataFrame(
            [
                {
                    **features,
                    "cycle_id": cycle["cycle_id"],
                    "signals": signals,
                    "signal_status": record["decision"]["inputs"]["signal_status"],
                }
            ]
        )
        try:
            result = model.predict(frame).iloc[0].to_dict()
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return dict(
            result,
            source="SIM",
            backend=backend,
            decision_id=decision_id,
            bundle_id=bundle.bundle_id,
            checkpoint_sha256=meta["sha256"]["cnn.pt"],
            shadow=True,
        )

    return service


def factory():
    bundle = current_bundle()
    return shadow_app(
        bundle,
        Path("artifacts/onnx") / bundle.bundle_id,
        os.getenv("FORGE_CNN_BACKEND", "onnxruntime"),
        "artifacts/audit.sqlite",
    )
