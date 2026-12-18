"""Loopback-only OPC UA demonstration for public SIM cycles, without encryption."""

import asyncio
import json
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from forge.serving.messages import messages
from forge.serving.schema import Cycle

ENDPOINT = "opc.tcp://127.0.0.1:4840/forge/"
PREFIX = "Forge.SIM.CycleEnd:"


def local(endpoint):
    addr = urlsplit(endpoint)
    if addr.scheme != "opc.tcp" or addr.hostname != "127.0.0.1" or not addr.port or addr.username:
        raise ValueError("OPC UA local uniquement")
    return endpoint


def encode(output):
    cycle = next(body for path, body in messages(output) if path == "/v1/cycles")
    return PREFIX + json.dumps(cycle, allow_nan=False, separators=(",", ":"))


class Receiver:
    """The event carries an atomic snapshot, even if the next cycle already started."""

    def __init__(self):
        self.queue = asyncio.Queue()

    def event_notification(self, event):
        message = getattr(getattr(event, "Message", None), "Text", None)
        if isinstance(message, str) and message.startswith(PREFIX):
            self.queue.put_nowait(message.removeprefix(PREFIX))

    async def forward(self, http, timeout=10):
        payload = await asyncio.wait_for(self.queue.get(), timeout)
        cycle = Cycle.model_validate_json(payload)
        response = await http.post("/v1/cycles", json=cycle.model_dump(mode="json"))
        response.raise_for_status()
        result = response.json()
        if result["decision"]["cycle_id"] != cycle.cycle_id:
            raise ValueError("réponse pour un autre cycle")
        return result


@asynccontextmanager
async def publisher(endpoint=ENDPOINT):
    from asyncua import Server, ua

    server = Server()
    await server.init()
    server.set_endpoint(local(endpoint))
    server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
    ns = await server.register_namespace("urn:forge:sim")
    node = await server.nodes.objects.add_object(ns, "ForgeSIM")
    variables = {key: await node.add_variable(ns, key, "null") for key in Cycle.model_fields}
    emitter = await server.get_event_generator(ua.ObjectIds.BaseEventType, server.nodes.server)
    lock = asyncio.Lock()

    async def publish(output):
        snapshot = encode(output)
        async with lock:
            for key, value in json.loads(snapshot.removeprefix(PREFIX)).items():
                await variables[key].write_value(json.dumps(value, allow_nan=False))
            await emitter.trigger(message=snapshot)

    async with server:
        yield publish


@asynccontextmanager
async def subscriber(endpoint=ENDPOINT):
    from asyncua import Client

    receiver = Receiver()
    async with Client(url=local(endpoint)) as client:
        subscription = await client.create_subscription(100, receiver)
        try:
            await subscription.subscribe_events(client.nodes.server)
            yield receiver
        finally:
            await subscription.delete()
