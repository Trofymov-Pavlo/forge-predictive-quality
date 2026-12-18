"""Verify the HTTP boundary separately from the optional OPC UA transport."""

import asyncio
import json
import socket
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import httpx
import pytest
from serving.test_api import bundle as bundle
from serving.test_api import bundle_path as bundle_path

from forge.gateway import Receiver, encode, local, publisher, subscriber
from forge.serving.api import create_app
from forge.sim.line import LineSimulator


def test_reject_remote():
    with pytest.raises(ValueError):
        local("opc.tcp://example.org:4840")


async def verify(receiver, app, db, output):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        result = await receiver.forward(client)
    with closing(sqlite3.connect(db)) as conn:
        body, response = conn.execute(
            "SELECT body,response FROM audit WHERE path='/v1/cycles' AND status=200"
        ).fetchone()
    assert json.loads(response)["decision_id"] == result["decision_id"]
    assert result["decision"]["cycle_id"] == output.cycle["cycle_id"]
    assert "truth" not in json.loads(body)


def test_snapshot_scored_in_audit(bundle, tmp_path):
    db = tmp_path / "audit.sqlite"
    output = LineSimulator(bundle.scenario).step()[0]

    async def run():
        app = create_app(bundle, db)
        async with app.router.lifespan_context(app):
            receiver = Receiver()
            receiver.event_notification(SimpleNamespace(Message=None))
            assert receiver.queue.empty()
            receiver.event_notification(
                SimpleNamespace(Message=SimpleNamespace(Text=encode(output)))
            )
            await verify(receiver, app, db, output)

    asyncio.run(run())


@pytest.mark.slow
def test_opcua_integration(bundle, tmp_path):
    async def run():
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            endpoint = f"opc.tcp://127.0.0.1:{sock.getsockname()[1]}/forge/"
        output = LineSimulator(bundle.scenario).step()[0]
        db = tmp_path / "ua.sqlite"
        app = create_app(bundle, db)
        async with (
            app.router.lifespan_context(app),
            publisher(endpoint) as publish,
            subscriber(endpoint) as receiver,
        ):
            await publish(output)
            await verify(receiver, app, db, output)

    asyncio.run(run())
