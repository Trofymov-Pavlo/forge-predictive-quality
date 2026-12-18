"""Publish the first SIM cycle to a fresh local Forge API."""

import asyncio

import httpx

from forge.gateway import publisher, subscriber
from forge.registry import current_bundle
from forge.sim.line import LineSimulator


async def demo():
    cycle = LineSimulator(current_bundle().scenario).step()[0]
    async with (
        publisher() as publish,
        subscriber() as receiver,
        httpx.AsyncClient(base_url="http://127.0.0.1:8000", trust_env=False) as http,
    ):
        await publish(cycle)
        print((await receiver.forward(http))["decision"])


if __name__ == "__main__":
    asyncio.run(demo())
