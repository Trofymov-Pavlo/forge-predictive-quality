"""Measure SIM HTTP round trips against a fresh local Forge worker."""

import argparse
import hashlib
import platform
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import numpy as np

from forge.config import Scenario
from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit
from forge.serving.messages import messages
from forge.sim.line import LineSimulator


def send(client, outputs):
    timings = []
    for output in outputs:
        for path, body in messages(output):
            start = time.perf_counter()
            response = client.post(path, json=body)
            response.raise_for_status()
            if path == "/v1/cycles":
                timings.append(1000 * (time.perf_counter() - start))
    return timings


def summary(values):
    return {
        "cycles": len(values),
        **{f"p{q}_ms": float(np.percentile(values, q)) for q in (50, 95, 99)},
    }


def benchmark(url, count):
    with httpx.Client(base_url=url, timeout=30, trust_env=False) as client:
        response = client.get("/v1/model")
        response.raise_for_status()
        manifest = response.json()
        scenario = Scenario.model_validate(manifest["config"]["scenario"])
        simulator = LineSimulator(scenario)
        streams = {m.machine_id: [] for m in scenario.machines[:3]}
        if len(streams) != 3:
            raise ValueError("trois machines requises")
        warmup = 5
        target = warmup + 2 * count
        while min(map(len, streams.values())) < target:
            outputs = simulator.step()
            if not outputs:
                raise ValueError("scénario trop court")
            for output in outputs:
                if output.machine_id in streams:
                    streams[output.machine_id].append(output)
        sequential = []
        for stream in streams.values():
            send(client, stream[:warmup])
            sequential.extend(send(client, stream[warmup : warmup + count]))
        with ThreadPoolExecutor(max_workers=3) as pool:
            groups = list(
                pool.map(
                    lambda stream: send(client, stream[warmup + count : target]), streams.values()
                )
            )
    cpu = platform.processor()
    if platform.system() == "Darwin":
        cpu = subprocess.check_output(
            ["sysctl", "-n", "machdep.cpu.brand_string"], text=True
        ).strip()
    return ReportEnvelope(
        source=Source.SIM,
        seed=scenario.seed,
        data_sha256=hashlib.sha256(scenario.model_dump_json().encode()).hexdigest(),
        versions=collect_versions(),
        git_commit=current_git_commit(),
        config={
            "bundle_id": manifest["bundle_id"],
            "cpu": cpu,
            "os": platform.platform(),
            "machines": list(streams),
            "cycles_per_machine_per_phase": count,
            "warmup_per_machine": warmup,
        },
        partitions={"sequential": [warmup, warmup + count], "concurrent": [warmup + count, target]},
        metrics={"sequential": summary(sequential), "concurrent": summary(sum(groups, []))},
        limitations=[
            "SIM sur boucle locale, un processus uvicorn. Durées HTTP des cycles avec audit SQLite.",
            "Les deux phases utilisent des cycles successifs. Les mesures et événements sont envoyés hors chronométrage.",
        ],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--count", type=int, default=100)
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count doit être positif")
    report = benchmark(args.url, args.count)
    report.write(args.out)
    print(report.metrics)
