"""Scenario helpers shared by the simulator tests."""

from pathlib import Path

import yaml

from forge.config import Scenario

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = ROOT / "configs/scenarios"


def scenario_with(name: str = "test", **changes) -> Scenario:
    """Load a scenario and override nested values: ``scenario_with(**{"a.b": 1})``."""
    data = yaml.safe_load((SCENARIOS / f"{name}.yaml").read_text(encoding="utf-8"))
    for dotted, value in changes.items():
        node = data
        *parents, leaf = dotted.split(".")
        for key in parents:
            node = node[key]
        node[leaf] = value
    return Scenario.model_validate(data)
