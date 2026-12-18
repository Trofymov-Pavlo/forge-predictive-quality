"""Registry lifecycle from a small SIM history through a fresh scoring process."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from forge.cli import main
from forge.registry import Bundle, current_bundle, promote
from forge.registry.train import train
from forge.sim.line import LineSimulator


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    base = tmp_path_factory.mktemp("registry")
    scenario = yaml.safe_load(Path("configs/scenarios/test.yaml").read_text())
    scenario["control"]["sample_every_n"] = 2
    scenario["calendar"].update(shifts=[dict(name="matin", start="06:00", end="12:00")], pauses=[])
    scenario_path = base / "scenario.yaml"
    scenario_path.write_text(yaml.safe_dump(scenario))
    tabular = yaml.safe_load(Path("configs/train/tabular.yaml").read_text())
    for grid in tabular["grid"].values():
        for key, values in grid.items():
            grid[key] = [values[0]]
    tabular_path = base / "tabular.yaml"
    tabular_path.write_text(yaml.safe_dump(tabular))
    config = base / "pipeline.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "scenario": str(scenario_path),
                "history": str(base / "history"),
                "registry": str(base / "registry"),
                "tabular": str(tabular_path),
                "decision_report": "docs/evidence/C16/decision_demo.json",
                "drift": {
                    "window": 50,
                    "stride": 10,
                    "domain_window": 50,
                    "domain_stride": 25,
                    "reference_sample": 100,
                    "quality_window": 30,
                    "coverage_window": 20,
                },
            }
        )
    )
    assert main(["train", "--config", str(config)]) == 0
    return config, next((base / "registry").iterdir())


def first_record(bundle):
    cycle = LineSimulator(bundle.scenario).step()[0]
    return bundle.score_cycle(cycle)


def test_same_seed_and_reuse(trained):
    config, path = trained
    first = Bundle.load(path)
    second = Bundle.load(train(config))
    assert first.manifest["metrics"] == second.manifest["metrics"]
    assert first_record(first).inputs == first_record(second).inputs


def test_fresh_process(trained):
    _, path = trained
    script = """
import sys
from forge.registry import Bundle
from forge.sim.line import LineSimulator
bundle = Bundle.load(sys.argv[1])
print(bundle.score_cycle(LineSimulator(bundle.scenario).step()[0]).model_dump_json())
"""
    result = subprocess.check_output([sys.executable, "-c", script, str(path)], text=True)
    assert json.loads(result) == first_record(Bundle.load(path)).model_dump(mode="json")


@pytest.mark.parametrize("filename", ["models.joblib", "MODEL.md", "manifest.json"])
def test_refuse_tampering_before_deserialization(trained, tmp_path, filename, monkeypatch):
    _, path = trained
    damaged = shutil.copytree(path, tmp_path / path.name)
    component = damaged / filename
    if filename == "manifest.json":
        metadata = json.loads(component.read_text())
        metadata["schema_version"] += 1
        component.write_text(json.dumps(metadata))
    else:
        component.write_bytes(component.read_bytes() + b"x")
    monkeypatch.setattr("joblib.load", lambda *args: pytest.fail("unverified deserialization"))
    (tmp_path / "current").write_text("previous")
    with pytest.raises(ValueError, match="empreinte|schema_version"):
        promote(path.name, tmp_path)
    assert (tmp_path / "current").read_text() == "previous"


def test_registry_commands(trained, capsys):
    _, path = trained
    prefix = ["registry", "--root", str(path.parent)]
    assert main(prefix + ["list"]) == 0
    assert path.name in capsys.readouterr().out
    assert main(prefix + ["promote", path.name]) == 0
    assert current_bundle(path.parent).bundle_id == path.name
    assert main(prefix + ["verify", "current"]) == 0
    capsys.readouterr()
    assert main(prefix + ["show", "current"]) == 0
    assert json.loads(capsys.readouterr().out)["bundle_id"] == path.name
    assert main(prefix + ["verify", "../other"]) == 2
