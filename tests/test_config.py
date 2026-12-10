from pathlib import Path

import pytest
import yaml

from forge.config import ConfigError, Costs, Scenario, load_costs, load_scenario

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ROOT / "configs/scenarios"


@pytest.mark.parametrize("name", ["test", "demo", "drift"])
def test_example_scenarios_load(name):
    scenario = load_scenario(SCENARIOS / f"{name}.yaml")
    assert isinstance(scenario, Scenario)
    assert scenario.name == name
    assert scenario.splits.total == scenario.calendar.days
    assert scenario.calendar.timezone == "Europe/Paris"


def test_drift_injects_faults_after_training_period():
    scenario = load_scenario(SCENARIOS / "drift.yaml")
    assert scenario.faults
    assert all(f.start_day >= scenario.splits.train_days for f in scenario.faults)


def test_costs_load_and_are_hypothetical():
    costs = load_costs(ROOT / "configs/costs.yaml")
    assert isinstance(costs, Costs)
    assert "hypoth" in costs.label.lower()


def _mutated(tmp_path, source, change):
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    change(data)
    path = tmp_path / source.name
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def _set(path, value):
    def change(data):
        node = data
        for part in path[:-1]:
            node = node[part]
        node[path[-1]] = value

    return change


@pytest.mark.parametrize(
    "change,field",
    [
        (_set(["quality", "bore_tolerance_um"], -1), "quality.bore_tolerance_um"),
        (_set(["physics", "wear", "typo_rate"], 1.0), "physics.wear.typo_rate"),
        (_set(["calendar", "timezone"], "Mars/Olympus"), "calendar.timezone"),
        (_set(["calendar", "days"], 5), "splits"),
        (_set(["control", "sample_every_n"], 0), "control.sample_every_n"),
        (_set(["physics", "chipping", "probability_per_cycle"], 1.5), "probability_per_cycle"),
        (lambda d: d["physics"].pop("thermal"), "physics.thermal"),
        (lambda d: d["machines"].append(d["machines"][0]), "machine_id en double"),
        (_set(["calendar", "shifts", 0, "start"], 840), "calendar.shifts.0.start"),
    ],
)
def test_invalid_scenario_names_the_field(tmp_path, change, field):
    path = _mutated(tmp_path, SCENARIOS / "test.yaml", change)
    with pytest.raises(ConfigError, match=field) as caught:
        load_scenario(path)
    assert str(path) in str(caught.value)


def test_unquoted_time_is_refused(tmp_path):
    text = (SCENARIOS / "test.yaml").read_text(encoding="utf-8").replace('"14:00"', "14:00")
    path = tmp_path / "unquoted.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match="guillemets"):
        load_scenario(path)


def test_fault_on_unknown_machine(tmp_path):
    def change(data):
        data["faults"] = [{"type": "chatter", "machine_id": "M9", "start_day": 1, "intensity": 1.0}]

    with pytest.raises(ConfigError, match="machine inconnue 'M9'"):
        load_scenario(_mutated(tmp_path, SCENARIOS / "test.yaml", change))


@pytest.mark.parametrize(
    "change,field",
    [
        (_set(["label"], "Coûts réels"), "hypothétiques"),
        (_set(["scrap"], -1), "scrap"),
        (_set(["scrap"], float("nan")), "scrap"),
        (lambda d: d.pop("inspection"), "inspection"),
    ],
)
def test_invalid_costs(tmp_path, change, field):
    with pytest.raises(ConfigError, match=field):
        load_costs(_mutated(tmp_path, ROOT / "configs/costs.yaml", change))


def test_unreadable_file(tmp_path):
    with pytest.raises(ConfigError, match="lecture impossible"):
        load_scenario(tmp_path / "absent.yaml")
