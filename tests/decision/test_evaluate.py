"""Tuning and evaluation: seed separation, sensitivity, and the command end to end."""

import pytest
import yaml

from forge import cli
from forge.config import load_costs
from forge.decision import evaluate as evaluation
from forge.decision.loop import Outcome
from forge.evaluation.reports import read_report, report_table

from .conftest import GRID, ROOT, scenario_data


def outcome(policy, **counts):
    values = dict.fromkeys(Outcome.__dataclass_fields__, 0)
    return Outcome(**{**values, "policy": policy, "parts": 1000, **counts})


def test_seeds_of_tuning_and_evaluation_must_differ():
    evaluation.check_seeds([1001, 1002], [2001, 2002])
    with pytest.raises(ValueError, match="confondues"):
        evaluation.check_seeds([1001, 2001], [2001, 2002])


def test_the_configured_seeds_are_disjoint():
    config = evaluation.load_decision_config(ROOT / "configs/train/decision.yaml")
    evaluated = evaluation.evaluation_seeds(config, 100)
    evaluation.check_seeds(config.tuning.seeds, evaluated)
    scenarios = {42, 43, 7}  # demo (the history), drift, test
    assert not scenarios & set(config.tuning.seeds)
    assert "drift" not in config.tuning.scenario


def test_evaluate_refuses_parameters_tuned_on_an_evaluated_seed():
    config = evaluation.load_decision_config(ROOT / "configs/train/decision.yaml")
    with pytest.raises(ValueError, match="confondues"):
        evaluation.evaluate(
            config, ROOT / "configs/scenarios/test.yaml", 2, settings={"seeds": [2002]}
        )


def test_sensitivity_finds_where_forge_stops_being_cheapest():
    costs = load_costs(ROOT / "configs/costs.yaml")
    outcomes = {
        evaluation.PRACTICE: [outcome(evaluation.PRACTICE, nonconforming_delivered=20)],
        evaluation.FORGE: [
            outcome(evaluation.FORGE, nonconforming_delivered=1, inspections_extra=100)
        ],
    }
    rows = evaluation.sensitivity_table(outcomes, costs, [0.02, 1.0, 10.0])
    best = {(r["coût modifié"], r["facteur"]): r["Forge meilleur"] for r in rows}
    assert best["inspection", 1.0] == "oui" and best["inspection", 10.0] == "oui"
    # 100 inspections cost 500: they stop paying when an escaped part costs under 26.
    assert best["escaped_nonconforming", 0.02] == "non"
    lost = {r["coût modifié"]: r for r in evaluation.breakeven(rows)}
    assert "×0.02" in lost["escaped_nonconforming"]["Forge n'est plus le moins cher pour"]
    assert lost["inspection"]["Forge n'est plus le moins cher pour"] == "aucun facteur essayé"


def test_paired_differences_are_taken_seed_by_seed():
    costs = load_costs(ROOT / "configs/costs.yaml")
    outcomes = {
        evaluation.PRACTICE: [outcome(evaluation.PRACTICE, scrapped=n) for n in (10, 30)],
        evaluation.FORGE: [outcome(evaluation.FORGE, scrapped=n) for n in (9, 29)],
    }
    (row,) = evaluation.paired_table(outcomes, costs, n_boot=50, seed=0)
    assert row["Δ coût /1000 pièces"] == -40 and row["IC 95 %"] == "[-40 ; -40]"
    assert row["graines où Forge coûte moins"] == "2/2"


def test_command_end_to_end(tmp_path, history, monkeypatch):
    line = tmp_path / "line.yaml"
    line.write_text(yaml.safe_dump(scenario_data("line", 4, 1, 9)), encoding="utf-8")
    train = tmp_path / "train.yaml"
    train.write_text(yaml.safe_dump({"data": str(history), "grid": GRID}), encoding="utf-8")
    config = tmp_path / "decision.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "history": str(history),
                "train_config": str(train),
                "costs": str(ROOT / "configs/costs.yaml"),
                "tuning": {"scenario": str(line), "seeds": [1001], "passes": 1},
                "evaluation": {"first_seed": 2001},
                "n_boot": 50,
                "forge_grid": {"inspect_risk": [0.02, 0.5]},
                "tool_life_grid": [60, 120],
                "spc_limit_grid": [3.0],
                "sensitivity_multipliers": [0.1, 1.0],
            }
        ),
        encoding="utf-8",
    )
    # The default drift windows need more cycles than this history holds.
    from forge.decision import models as fitting

    from .conftest import DRIFT

    monkeypatch.setattr(fitting, "DriftConfig", lambda seed=0: DRIFT)

    loops = []
    real = evaluation.run_closed_loop

    def spy(policy, scenario, seeds, n_jobs=1):
        loops.append((policy.name, list(seeds)))
        return real(policy, scenario, seeds, n_jobs=n_jobs)

    monkeypatch.setattr(evaluation, "run_closed_loop", spy)

    out = tmp_path / "decision.json"
    command = ["decide", "evaluate", "--scenario", str(line), "--seeds", "2", "--jobs", "1"]
    command += ["--config", str(config), "--out", str(out)]
    assert cli.main(command) == 0

    tuned = [seeds for _, seeds in loops if seeds == [1001]]
    assert tuned and all(seeds in ([1001], [2001, 2002]) for _, seeds in loops)
    compared = loops[-6:]  # the last six loops compare the six policies
    assert len({name for name, _ in compared}) == 6
    assert all(seeds == [2001, 2002] for _, seeds in compared)

    report = read_report(out)
    assert report.source.value == "SIM" and out.with_suffix(".png").is_file()
    assert report.config["tuning_seeds"] == [1001] and report.config["seeds"] == [2001, 2002]
    assert [r["politique"] for r in report.metrics["table"]][-1] == evaluation.FORGE
    assert any("hypothèses de coûts" in text for text in report.limitations)
    assert "Δ coût /1000 pièces" in report_table(report, key="paired_table")
    assert "Forge meilleur" in report_table(report, key="sensitivity_table")

    # Reusing the tuned parameters skips the tuning and gives the same numbers.
    loops.clear()
    second = tmp_path / "again.json"
    assert cli.main([*command[:-1], str(second), "--params", str(out)]) == 0
    assert all(seeds == [2001, 2002] for _, seeds in loops)
    assert read_report(second).metrics["runs"] == report.metrics["runs"]


def test_command_says_when_the_history_is_missing(tmp_path, capsys):
    text = (ROOT / "configs/train/decision.yaml").read_text(encoding="utf-8")
    config = tmp_path / "decision.yaml"
    config.write_text(text.replace("data/sim/demo", str(tmp_path / "absent")), encoding="utf-8")
    command = ["decide", "evaluate", "--scenario", "configs/scenarios/test.yaml", "--seeds", "2"]
    assert cli.main([*command, "--config", str(config), "--out", str(tmp_path / "r.json")]) == 2
    assert "forge sim generate" in capsys.readouterr().err
