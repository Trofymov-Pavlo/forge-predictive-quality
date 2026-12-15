"""HTTP contract, audit and chronological parity with the offline policy."""

import json
import math
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import pytest
import yaml
from decision.conftest import DRIFT, GRID, scenario_data
from fastapi.testclient import TestClient

from forge.config import load_scenario
from forge.decision.policy import DecisionRecord, decide
from forge.features.metadata import FEATURE_NAMES
from forge.registry import Bundle
from forge.registry.train import train
from forge.serving.api import create_app
from forge.serving.messages import messages
from forge.sim.line import LineSimulator, run, split_bounds


@pytest.fixture(scope="module")
def bundle_path(tmp_path_factory):
    base = tmp_path_factory.mktemp("serving")
    scenario = base / "scenario.yaml"
    scenario.write_text(yaml.safe_dump(scenario_data("serving", 4, 4, 5)))
    tabular = base / "train.yaml"
    tabular.write_text(yaml.safe_dump({"grid": GRID, "data": str(base / "history")}))
    config = base / "pipeline.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "scenario": str(scenario),
                "tabular": str(tabular),
                "history": str(base / "history"),
                "registry": str(base / "registry"),
                "drift": DRIFT.model_dump(),
                "decision_report": "docs/evidence/C16/decision_demo.json",
            }
        )
    )
    return train(config)


@pytest.fixture(scope="module")
def bundle(bundle_path):
    return Bundle.load(bundle_path)


@pytest.fixture
def client(bundle, tmp_path):
    with TestClient(create_app(bundle, tmp_path / "audit.sqlite")) as client:
        yield client


@pytest.fixture
def cycle(bundle):
    output = LineSimulator(bundle.scenario).step()[0]
    return next(body for path, body in messages(output) if path == "/v1/cycles")


def test_unavailable(tmp_path):
    with TestClient(create_app(None, tmp_path / "audit.sqlite")) as client:
        assert client.get("/health").status_code == 503
        assert client.get("/v1/model").status_code == 503


def test_strict(client, cycle):
    for key in cycle:
        data = cycle.copy()
        del data[key]
        assert client.post("/v1/cycles", json=data).status_code == 422
    for extra in [
        {"truth": {}},
        {"cycle_time_s": -1},
        {"end_ts": "2026-01-01"},
        {"material_hrc_cert": "60"},
        {"signals": {"vib_accel_g": [1.0] * 4097}},
        {"feed_mm_rev": float("nan")},
    ]:
        assert (
            client.post(
                "/v1/cycles",
                content=json.dumps(cycle | extra),
                headers={"content-type": "application/json"},
            ).status_code
            == 422
        )
    assert client.get(f"/v1/machines/{cycle['machine_id']}/state").json()["cycles"] == 0


def test_missing_ack_audit(client, bundle, cycle, tmp_path):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/v1/model").json()["bundle_id"] == bundle.bundle_id
    body = client.post("/v1/cycles", json=cycle | {"signals": {}}).json()
    assert "controler" in body["decision"]["actions"]
    assert body["decision"]["inputs"]["signal_status"] == "missing"
    assert body["decision"]["inputs"]["anomaly_score"] is None
    assert body["features"]["power_mean_w"] is None
    url = f"/v1/decisions/{body['decision_id']}/ack"
    ack = {"operator": "test", "accepted": False}
    assert client.post(url, json=ack).json()["accepted"] is False
    assert client.post(url, json=ack).status_code == 409
    with sqlite3.connect(tmp_path / "audit.sqlite") as db:
        rows = db.execute("select bundle_id,status,response from audit order by id").fetchall()
        assert all(row[0] == bundle.bundle_id for row in rows)
        assert [row[1] for row in rows] == [200, 200, 200, 200, 409]
        assert json.loads(rows[2][2]) == body
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("delete from audit")


def test_race_and_out_of_order(client, cycle):
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(
            pool.map(lambda _: client.post("/v1/cycles", json=cycle).status_code, range(2))
        )
    assert sorted(statuses) == [200, 409]
    event = dict(
        machine_id=cycle["machine_id"],
        ts=cycle["start_ts"],
        event_type="restart",
        event_id="e1",
        value=None,
        tool_id=None,
        source="operator",
    )
    assert client.post("/v1/events", json=event).status_code == 409
    assert client.get(f"/v1/machines/{cycle['machine_id']}/state").json()["cycles"] == 1


def test_partition_parity(client, bundle):
    scenario = load_scenario("configs/scenarios/test.yaml")
    bounds = split_bounds(scenario)["test"]
    offline = Bundle(bundle.manifest, bundle.models)
    tested = 0
    # Replay the history first: a gauge result can cross a partition boundary.
    for output in run(scenario).outputs:
        if (
            pd.Timestamp(bounds["start_utc"])
            <= output.cycle["end_ts"]
            < pd.Timestamp(bounds["end_utc"])
        ):
            tested += 1
        row = offline.run.observe(output)
        inference = bundle.models.infer([row])[0]
        context = offline.run.context(output, row, inference)
        record = DecisionRecord.build(context, decide(context, bundle.params), bundle.bundle_id)
        for path, body in messages(output):
            response = client.post(path, json=body)
            assert response.status_code == 200, response.text
            if path == "/v1/cycles":
                payload = response.json()
                assert payload["decision"] == record.model_dump(mode="json")
                assert payload["features"] == {
                    key: row[key] if math.isfinite(row[key]) else None for key in FEATURE_NAMES
                }
    assert tested > 0


def test_failed_inference_can_be_retried(client, cycle, bundle, monkeypatch):
    def fail(rows):
        raise RuntimeError("interruption")

    with monkeypatch.context() as patch:
        patch.setattr(bundle.models, "infer", fail)
        with pytest.raises(RuntimeError, match="interruption"):
            client.post("/v1/cycles", json=cycle)
    response = client.post("/v1/cycles", json=cycle)
    assert response.status_code == 200
    assert response.json()["features"]["parts_since_tool_change"] == 1


def test_openapi_doc():
    from pathlib import Path

    from forge.serving.doc import render

    assert Path("docs/API.md").read_text() == render()
