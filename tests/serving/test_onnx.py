"""SIM: the CNN supplements a real C19 decision without changing its inputs."""

import numpy as np
import pytest
from fastapi.testclient import TestClient
from models.test_cnn import QUALITY, _cycles

from forge.models.cnn import PREDICTIONS, CNNConfig, CNNQualityModel
from forge.models.export_onnx import export, parity
from forge.serving.onnx_backend import load_backend, shadow_app
from serving.test_api import bundle as bundle
from serving.test_api import bundle_path as bundle_path
from serving.test_api import cycle as cycle


@pytest.fixture(scope="module")
def exported(bundle, tmp_path_factory):
    base = tmp_path_factory.mktemp("cnn")
    model = CNNQualityModel(QUALITY, CNNConfig(epochs=1, channels=3)).fit(_cycles(1), _cycles(2))
    model.save(base / "pt")
    export(base / "pt", base / "export", bundle.bundle_id)
    return base / "export"


@pytest.mark.parametrize("size", [1, 7, 23])
def test_dynamic_batches(exported, size):
    data = _cycles(3, size)
    data.loc[0, "signal_status"] = "missing"
    left = load_backend(exported, "torch").predict(data)
    right = load_backend(exported, "onnxruntime").predict(data)
    assert max(parity(left, right).values()) < 1e-4


def test_reject_invalid_outputs():
    frame = _cycles(4).assign(pred_bore_dev_um=0.0, p_nonconforming=0.0)
    for value in (1e-4, np.nan, np.inf):
        with pytest.raises(ValueError):
            parity(frame, frame.assign(pred_bore_dev_um=value))
    with pytest.raises(ValueError):
        parity(frame, frame.iloc[::-1])


def test_audited_cycle_scored_by_both_backends(bundle, cycle, exported, tmp_path):
    db = tmp_path / "audit.sqlite"
    with TestClient(shadow_app(bundle, exported, "torch", db)) as client:
        response = client.post("/v1/cycles", json=cycle)
        assert response.status_code == 200
        path = f"/v1/decisions/{response.json()['decision_id']}/cnn"
        ref = client.get(path)
        assert ref.status_code == 200
    with TestClient(shadow_app(bundle, exported, "onnxruntime", db)) as client:
        assert client.get("/v1/decisions/unknown/cnn").status_code == 404
        result = client.get(path).json()
        assert result["backend"] == "onnxruntime" and result["shadow"]
        assert result["cycle_id"] == cycle["cycle_id"]
        for key in PREDICTIONS:
            assert abs(result[key] - ref.json()[key]) < 1e-4


def test_no_silent_fallback(exported, tmp_path):
    with pytest.raises(ValueError, match="inconnu"):
        load_backend(exported, "other")
    (tmp_path / "metadata.json").write_bytes((exported / "metadata.json").read_bytes())
    (tmp_path / "cnn.onnx").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="empreinte"):
        load_backend(tmp_path, "onnxruntime")
