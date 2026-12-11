import pytest
import yaml

from forge.config import Scenario
from forge.sim.export import generate

from .helpers import ROOT


def feature_scenario() -> Scenario:
    """The ``test`` scenario with short tool life and a frozen sensor: every state path is used."""
    data = yaml.safe_load((ROOT / "configs/scenarios/test.yaml").read_text(encoding="utf-8"))
    data["name"] = "features-test"
    data["physics"]["operator"]["tool_life_parts"] = 40
    data["physics"]["operator"]["correction_threshold_um"] = 2.0
    data["faults"] = [
        {
            "type": "sensor_frozen",
            "machine_id": "M1",
            "start_day": 1,
            "end_day": 2,
            "intensity": 0.3,
        }
    ]
    return Scenario.model_validate(data)


@pytest.fixture(scope="session")
def simulated(tmp_path_factory):
    out = tmp_path_factory.mktemp("sim") / "features-test"
    generate(feature_scenario(), out)
    return out


@pytest.fixture(scope="session")
def reference(simulated):
    return simulated / "reference"


@pytest.fixture(scope="session")
def built(reference):
    from forge.features.build import build_features

    return build_features(reference)
