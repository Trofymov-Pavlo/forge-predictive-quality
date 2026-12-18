"""SIM production replay through the local decision API."""

import math
import time
from dataclasses import replace
from uuid import uuid4

import httpx
import pandas as pd

from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit
from forge.decision.loop import Ledger
from forge.decision.policy import ACCEPT, CHANGE, INSPECT, DecisionRecord
from forge.serving.messages import messages
from forge.sim.export import config_sha256
from forge.sim.line import (
    CurrentPracticePolicy,
    LineSimulator,
    inspect,
    offset_correction,
    stop,
    tool_change,
)


class Clock:
    """Absolute deadlines avoid accumulating HTTP time in every simulated interval."""

    def __init__(self, speed, now=time.monotonic, sleep=time.sleep):
        if not math.isfinite(speed) or speed <= 0:
            raise ValueError("facteur positif fini requis")
        self.speed = speed
        self.now = now
        self.sleep = sleep
        self.origin = None
        self.latest = None
        self.started = now()

    def wait(self, stamp):
        if self.origin is None:
            self.origin = stamp
            self.started = self.now()
        self.latest = max(stamp, self.latest or stamp)
        deadline = self.started + (stamp - self.origin).total_seconds() / self.speed
        remaining = deadline - self.now()
        if remaining > 0:
            self.sleep(remaining)


class Sender:
    """Stop-and-wait: retain exactly one outstanding message until its response arrives."""

    def __init__(self, client, clock):
        self.client = client
        self.clock = clock
        self.run_id = uuid4().hex
        self.sequence = 0
        self.retries = 0
        self.bundle_id = None

    def request(self, method, path, **kwargs):
        delay = 0.25
        while True:
            try:
                response = self.client.request(method, path, **kwargs)
                if response.status_code not in (502, 503, 504, 429):
                    response.raise_for_status()
                    return response.json()
            except httpx.TransportError:
                pass
            self.retries += 1
            self.clock.sleep(delay)
            delay = min(delay * 2, 5)

    def send(self, path, body):
        headers = {"X-Forge-Run": self.run_id, "X-Forge-Sequence": str(self.sequence)}
        result = self.request("POST", path, headers=headers, json=body)
        if self.bundle_id and result["bundle_id"] != self.bundle_id:
            raise ValueError("changement du paquet actif pendant le rejeu")
        self.bundle_id = result["bundle_id"]
        self.sequence += 1
        return result

    def accepted(self, decision_id):
        while True:
            result = self.request(
                "GET",
                f"/v1/decisions/{decision_id}/ack",
                headers={"X-Forge-Run": self.run_id, "X-Forge-Sequence": str(self.sequence)},
            )
            if result["accepted"] is not None:
                return result["accepted"]
            self.clock.sleep(0.5)


def actions(record):
    chosen = []
    if INSPECT in record.actions:
        chosen.append(inspect(record.part_id))
    if CHANGE in record.actions:
        chosen.append(tool_change(record.machine_id))
    if record.offset_delta_um is not None:
        chosen.append(offset_correction(record.machine_id, record.offset_delta_um))
    if record.stop_minutes is not None:
        chosen.append(stop(record.machine_id, record.stop_minutes))
    return chosen


def replay(scenario, client, *, mode, speed, wait_ack=False, clock=None):
    if mode not in ("open", "closed") or (mode == "open" and wait_ack):
        raise ValueError("mode de rejeu incompatible")
    simulator = LineSimulator(scenario)
    practice = CurrentPracticePolicy(scenario)
    ledger = Ledger(scenario.quality)
    clock = clock or Clock(speed)
    sender = Sender(client, clock)
    pending = []
    refusals = 0
    while outputs := simulator.step(pending):
        pending = []
        for output in outputs:
            ledger.cycle(output)
            visible = replace(output, truth={})
            for path, body in messages(visible):
                stamp = body.get("end_ts") or body.get("ts") or body.get("measured_ts")
                clock.wait(pd.Timestamp(stamp))
                result = sender.send(path, body)
                if path != "/v1/cycles":
                    continue
                record = DecisionRecord.model_validate(result["decision"])
                if (
                    record.cycle_id != visible.cycle["cycle_id"]
                    or record.part_id != visible.cycle["part_id"]
                    or record.machine_id != visible.machine_id
                ):
                    raise ValueError("décision reçue pour une autre pièce")
                if mode == "open":
                    pending.extend(practice.decide([visible]))
                elif (
                    wait_ack
                    and record.actions != (ACCEPT,)
                    and not sender.accepted(result["decision_id"])
                ):
                    refusals += 1
                else:
                    pending.extend(actions(record))
        ledger.actions(pending)
    events, measurements = simulator.drain()
    ledger.record(events, measurements)
    late = [(m["measured_ts"], 0, "measurements", m) for m in measurements]
    late.extend((e["ts"], 1, "events", e) for e in events)
    for stamp, _, route, row in sorted(late, key=lambda item: item[:2]):
        clock.wait(stamp)
        sender.send(
            f"/v1/{route}",
            {k: v.isoformat() if isinstance(v, pd.Timestamp) else v for k, v in row.items()},
        )
    every = scenario.control.sample_every_n
    routine = sum(machine.seq // every for machine in simulator.machines)
    outcome = ledger.outcome(
        "P2 Forge" if mode == "closed" else "P0 pratique actuelle", scenario.seed, routine
    )
    elapsed = clock.now() - clock.started
    simulated = (clock.latest - clock.origin).total_seconds() if clock.latest else 0
    return ReportEnvelope(
        source=Source.SIM,
        seed=scenario.seed,
        data_sha256=config_sha256(scenario),
        versions=collect_versions(),
        git_commit=current_git_commit(),
        config={
            "scenario": scenario.name,
            "mode": mode,
            "speed": speed,
            "wait_ack": wait_ack,
            "run_id": sender.run_id,
            "bundle_id": sender.bundle_id,
        },
        partitions={"calendar": scenario.calendar.model_dump(mode="json")},
        metrics={
            "outcome": outcome.to_dict(),
            "refusals": refusals,
            "messages": sender.sequence,
            "retries": sender.retries,
            "elapsed_s": elapsed,
            "simulated_s": simulated,
            "effective_speed": simulated / elapsed if elapsed else None,
        },
        limitations=[
            "SIM : la conformité vraie sert uniquement au bilan de production.",
            "Le facteur demandé dépend du débit HTTP, des interruptions et de la disponibilité de l’opérateur.",
        ],
    )
