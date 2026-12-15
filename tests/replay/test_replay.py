"""Integration with a real, restartable uvicorn worker and the C16 reference."""

import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager

import httpx
import pandas as pd
import pytest
from serving.test_api import bundle_path as bundle_path

from forge.config import load_scenario
from forge.decision.loop import run_closed_loop
from forge.decision.runs import ForgePolicy, PracticePolicy
from forge.registry import Bundle
from forge.replay import Clock, replay

SERVER = """
import sys
import uvicorn
from forge.registry import Bundle
from forge.serving.api import create_app
app=create_app(Bundle.load(sys.argv[1]),sys.argv[2])
uvicorn.run(app,host="127.0.0.1",port=int(sys.argv[3]),log_level="error")
"""


@contextmanager
def worker(path, db, port):
    process = subprocess.Popen([sys.executable, "-c", SERVER, str(path), str(db), str(port)])
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=10
        ) as client:
            for _ in range(300):
                assert process.poll() is None
                try:
                    client.get("/health").raise_for_status()
                    break
                except httpx.TransportError:
                    time.sleep(0.1)
            else:
                pytest.fail("démarrage uvicorn")
            yield client
    finally:
        process.terminate()
        process.wait(timeout=10)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_clock_uses_absolute_deadlines():
    elapsed = [0.0]

    def advance(delay):
        elapsed[0] += delay

    clock = Clock(600, now=lambda: elapsed[0], sleep=advance)
    start = pd.Timestamp("2026-03-01T10:00:00Z")
    clock.wait(start)
    advance(0.3)
    clock.wait(start + pd.Timedelta(minutes=10))
    assert elapsed[0] == pytest.approx(1, abs=1e-6)


def test_closed_loop_restart_after_lost_reply(bundle_path, tmp_path):
    scenario = load_scenario("configs/scenarios/test.yaml")
    bundle = Bundle.load(bundle_path)
    expected = run_closed_loop(
        ForgePolicy(bundle.models, bundle.params), scenario, [scenario.seed]
    )[0]
    port = free_port()
    db = tmp_path / "audit.sqlite"
    servers = ExitStack()
    client = servers.enter_context(worker(bundle_path, db, port))
    sent = 0

    def flaky(request):
        nonlocal sent, client
        sent += 1
        if sent == 22:
            raise httpx.ConnectError("coupure")
        response = client.send(request)
        if sent == 21:
            servers.close()
            client = servers.enter_context(worker(bundle_path, db, port))
            raise httpx.ReadError("réponse perdue")
        return response

    delays = []
    with servers:
        with httpx.Client(transport=httpx.MockTransport(flaky), base_url=client.base_url) as proxy:
            result = replay(
                scenario, proxy, mode="closed", speed=1e12, clock=Clock(1e12, sleep=delays.append)
            )
    assert result.metrics["outcome"] == expected.outcome.to_dict()
    assert result.metrics["retries"] == 2
    assert delays == [0.25, 0.5]
    with sqlite3.connect(db) as connection:
        total, unique = connection.execute(
            "SELECT COUNT(*),COUNT(DISTINCT seq) FROM replay"
        ).fetchone()
        assert total == unique == result.metrics["messages"]
        assert (
            connection.execute(
                "SELECT count(*) FROM audit WHERE path='/v1/cycles' AND json_extract(response,'$.decision_id') IS NOT NULL"
            ).fetchone()[0]
            == expected.outcome.parts
        )


def test_open_loop(bundle_path, tmp_path):
    scenario = load_scenario("configs/scenarios/test.yaml")
    expected = run_closed_loop(PracticePolicy(), scenario, [scenario.seed])[0]
    with worker(bundle_path, tmp_path / "open.sqlite", free_port()) as client:
        result = replay(scenario, client, mode="open", speed=1e12)
    assert result.metrics["outcome"] == expected.outcome.to_dict()


def test_operator_and_retry_identity(bundle_path, tmp_path):
    from fastapi.testclient import TestClient

    from forge.replay import Sender
    from forge.serving.api import create_app
    from forge.serving.messages import messages
    from forge.sim.line import LineSimulator

    bundle = Bundle.load(bundle_path)
    output = LineSimulator(bundle.scenario).step()[0]
    db = tmp_path / "audit.sqlite"
    with TestClient(create_app(bundle, db)) as client:
        sender = Sender(client, Clock(60))
        for path, body in messages(output):
            result = sender.send(path, body)
        key = result["decision_id"]
        url = f"/v1/decisions/{key}/ack"
        assert client.get(url).json()["accepted"] is None
        assert client.post(url, json={"accepted": False, "operator": "alice"}).status_code == 200
        assert sender.accepted(key) is False
        headers = {"X-Forge-Run": sender.run_id, "X-Forge-Sequence": str(sender.sequence - 1)}
        assert client.post(path, headers=headers, json=body).json() == result
        assert (
            client.post(path, headers=headers, json=body | {"cycle_id": "changed"}).status_code
            == 409
        )
    with TestClient(create_app(bundle, db)) as client:
        sender.client = client
        assert sender.accepted(key) is False


def test_concurrent_first_open(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from forge.serving.api import Audit

    start = Barrier(3)

    def initialize(index):
        audit = Audit(tmp_path / "shared.sqlite", str(index))
        try:
            start.wait(timeout=5)
            assert list(audit.history("new")) == []
        finally:
            audit.close()

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(initialize, range(3)))
