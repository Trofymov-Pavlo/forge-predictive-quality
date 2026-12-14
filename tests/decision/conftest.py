"""A small history run and the models fitted on it, shared by the decision tests."""

from pathlib import Path

import pytest
import yaml

from forge.config import Scenario
from forge.decision.models import fit_models
from forge.ingest.config import DEFAULT_MAPPING
from forge.ingest.pipeline import ingest
from forge.models.tabular import TrainConfig
from forge.monitoring.drift import DriftConfig
from forge.sim.export import generate

ROOT = Path(__file__).resolve().parents[2]
GRID = {
    "ridge": {"alpha": [1.0]},
    "hgb": {
        "learning_rate": [0.1],
        "max_leaf_nodes": [7],
        "min_samples_leaf": [20],
        "max_iter": [50],
    },
    "classifier": {
        "learning_rate": [0.1],
        "max_leaf_nodes": [7],
        "min_samples_leaf": [20],
        "max_iter": [30],
    },
}
DRIFT = DriftConfig(
    window=100,
    stride=10,
    domain_window=100,
    domain_stride=50,
    reference_sample=200,
    quality_window=50,
    coverage_window=30,
)


def scenario_data(name: str, days: int, hours: int, seed: int) -> dict:
    """The ``test`` scenario with longer shifts, more gauged parts and a short insert life."""
    data = yaml.safe_load((ROOT / "configs/scenarios/test.yaml").read_text(encoding="utf-8"))
    data.update(name=name, seed=seed)
    data["calendar"].update(
        days=days,
        working_weekdays=[0, 1, 2, 3, 4, 5, 6],
        shifts=[{"name": "matin", "start": "06:00", "end": f"{6 + hours:02d}:00"}],
        pauses=[],
    )
    data["physics"]["operator"]["tool_life_parts"] = 120
    data["control"]["sample_every_n"] = 3
    block = days // 4
    data["splits"] = dict.fromkeys(
        ("train_days", "validation_days", "calibration_days", "test_days"), block
    )
    return data


@pytest.fixture(scope="session")
def history(tmp_path_factory):
    out = tmp_path_factory.mktemp("decision") / "history"
    generate(Scenario.model_validate(scenario_data("history", 8, 6, 5)), out)
    ingest(out / "raw", out / "curated", DEFAULT_MAPPING)
    return out


@pytest.fixture(scope="session")
def train_config(history):
    return TrainConfig(data=str(history), grid=GRID)


@pytest.fixture(scope="session")
def models(history, train_config):
    return fit_models(history, train_config, drift_config=DRIFT)


@pytest.fixture(scope="session")
def line() -> Scenario:
    """A short scenario to close the loop on."""
    return Scenario.model_validate(scenario_data("line", 4, 2, 9))
