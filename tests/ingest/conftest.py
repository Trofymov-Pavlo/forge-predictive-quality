import shutil
from pathlib import Path

import pytest
import yaml

from forge.config import Scenario
from forge.ingest.pipeline import ingest
from forge.sim.export import generate

ROOT = Path(__file__).resolve().parents[2]


def small_scenario() -> Scenario:
    """The ``test`` scenario with a third machine (third raw dialect) and sensor faults."""
    data = yaml.safe_load((ROOT / "configs/scenarios/test.yaml").read_text(encoding="utf-8"))
    data["name"] = "ingest-test"
    data["machines"].append(
        {
            "machine_id": "M3",
            "program_id": "BAGUE-B",
            "spindle_speed_rpm": 1800.0,
            "feed_mm_rev": 0.12,
            "cycle_time_s": 50.0,
        }
    )
    data["faults"] = [
        {
            "type": "sensor_frozen",
            "machine_id": "M1",
            "start_day": 1,
            "end_day": 2,
            "intensity": 0.3,
        },
        {
            "type": "sensor_dropout",
            "machine_id": "M2",
            "start_day": 2,
            "end_day": 3,
            "intensity": 0.3,
        },
        {
            "type": "sensor_spikes",
            "machine_id": "M3",
            "start_day": 0,
            "end_day": 1,
            "intensity": 0.3,
        },
    ]
    return Scenario.model_validate(data)


@pytest.fixture(scope="session")
def simulated(tmp_path_factory):
    """Generated scenario: (sim_dir, manifest). Tests read reference/ from here."""
    out = tmp_path_factory.mktemp("sim") / "ingest-test"
    manifest = generate(small_scenario(), out)
    return out, manifest


@pytest.fixture(scope="session")
def raw_only(tmp_path_factory, simulated):
    """Only raw/, copied alone: ingestion cannot reach reference/ or truth/."""
    sim_dir, _ = simulated
    target = tmp_path_factory.mktemp("isolated") / "raw"
    shutil.copytree(sim_dir / "raw", target)
    return target


@pytest.fixture(scope="session")
def curated(tmp_path_factory, raw_only):
    out = tmp_path_factory.mktemp("curated") / "curated"
    report = ingest(raw_only, out, ROOT / "configs/ingest/machines.yaml")
    return out, report
