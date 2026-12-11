import pytest

from forge.config import Scenario, load_scenario
from forge.sim.export import generate

from .helpers import SCENARIOS


@pytest.fixture(scope="session")
def test_scenario() -> Scenario:
    return load_scenario(SCENARIOS / "test.yaml")


@pytest.fixture(scope="session")
def generated(tmp_path_factory, test_scenario):
    """The ``test`` scenario generated once for the session: (out_dir, manifest)."""
    out = tmp_path_factory.mktemp("sim") / "test"
    manifest = generate(test_scenario, out)
    return out, manifest
