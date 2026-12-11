"""Step-by-step simulator: determinism, batch parity, actions, calendar."""

import pandas as pd
import pytest

from forge.contracts import fingerprint
from forge.sim import (
    CurrentPracticePolicy,
    LineSimulator,
    inspect,
    offset_correction,
    run,
    stop,
    tool_change,
)
from forge.sim.calendar import working_windows
from forge.sim.export import build_tables, generate
from forge.sim.line import MACHINES_WITHOUT_AMBIENT_SENSOR, TOOL_CHANGE_S, RunResult

from .helpers import scenario_with


def test_same_seed_same_fingerprints_other_seed_differs(tmp_path, test_scenario, generated):
    _, first = generated
    again = generate(test_scenario, tmp_path / "again")
    assert again["fingerprints"] == first["fingerprints"]
    assert again["raw_files"] == first["raw_files"]
    other = generate(test_scenario, tmp_path / "other", seed=test_scenario.seed + 1)
    for table, digest in first["fingerprints"].items():
        assert other["fingerprints"][table] != digest, table
    assert set(other["raw_files"].values()).isdisjoint(first["raw_files"].values())


def test_step_mode_with_current_practice_reproduces_batch(test_scenario, generated):
    _, manifest = generated
    simulator = LineSimulator(test_scenario)
    policy = CurrentPracticePolicy(test_scenario)
    outputs, actions = [], []
    while step := simulator.step(actions):
        outputs += step
        actions = policy.decide(step)
    events, measurements = simulator.drain()
    tables = build_tables(RunResult(outputs, events, measurements, simulator))
    for name, digest in manifest["fingerprints"].items():
        assert fingerprint(tables[name], name) == digest, name


def _first(simulator, machine_id):
    while True:
        (output,) = simulator.step()
        if output.machine_id == machine_id:
            return output


def test_tool_change_resets_wear_and_logs_policy_event(test_scenario):
    simulator = LineSimulator(test_scenario)
    for _ in range(40):
        simulator.step()
    before = _first(simulator, "M1")
    (after,) = simulator.step([tool_change("M1")])
    while after.machine_id != "M1":
        (after,) = simulator.step()
    assert after.cycle["tool_id"] != before.cycle["tool_id"]
    assert after.truth["vb_mm"] < before.truth["vb_mm"]
    change = [e for e in after.events if e["event_type"] == "tool_change"]
    assert change and change[0]["source"] == "policy"
    assert change[0]["tool_id"] == after.cycle["tool_id"]
    gap = after.cycle["start_ts"] - before.cycle["end_ts"]
    assert gap >= pd.Timedelta(seconds=TOOL_CHANGE_S)


def test_offset_correction_shifts_bore_by_delta(test_scenario):
    """Common random numbers: the same cycle with and without a +5 µm correction."""
    plain, corrected = LineSimulator(test_scenario), LineSimulator(test_scenario)
    for simulator, actions in ((plain, []), (corrected, [offset_correction("M2", 5.0)])):
        _first(simulator, "M2")
        (out,) = simulator.step(actions)
        while out.machine_id != "M2":
            (out,) = simulator.step()
        simulator.last = out
    delta = corrected.last.truth["true_bore_dev_um"] - plain.last.truth["true_bore_dev_um"]
    assert delta == pytest.approx(5.0)
    assert corrected.last.cycle["setpoint_offset_um"] == pytest.approx(5.0)


def test_stop_cools_the_machine_and_restarts(test_scenario):
    """Same seed with and without a 4-minute stop: the stopped machine is cooler."""
    runs = {}
    for label, actions in (("plain", []), ("stopped", [stop("M1", 4.0)])):
        simulator = LineSimulator(test_scenario)
        for _ in range(8):
            simulator.step()
        before = _first(simulator, "M1")
        (after,) = simulator.step(actions)
        while after.machine_id != "M1":
            (after,) = simulator.step()
        runs[label] = (before, after)
    before, after = runs["stopped"]
    assert after.cycle["start_ts"] - before.cycle["end_ts"] >= pd.Timedelta(minutes=4)
    assert after.truth["thermal_um"] < runs["plain"][1].truth["thermal_um"]
    kinds = [(e["event_type"], e["source"]) for e in after.events]
    assert ("stop", "policy") in kinds and ("restart", "policy") in kinds


def test_inspect_measures_the_requested_part(test_scenario):
    simulator = LineSimulator(test_scenario)
    (first,) = simulator.step()
    part = first.cycle["part_id"]
    received = []
    actions = [inspect(part)]
    while not received:
        (output,) = simulator.step(actions)
        actions = []
        received += [m for m in output.measurements if m["part_id"] == part]
    assert received[0]["cycle_id"] == first.cycle["cycle_id"]
    with pytest.raises(KeyError):
        simulator.step([inspect("SN-unknown")])


def test_unknown_machine_is_refused(test_scenario):
    with pytest.raises(KeyError, match="M9"):
        LineSimulator(test_scenario).step([tool_change("M9")])


def test_calendar_crosses_october_dst_at_six_local():
    scenario = scenario_with("demo")
    windows = working_windows(scenario.calendar)
    starts = {w.local_date.isoformat(): w.start for w in windows if w.first_of_day}
    assert "2026-10-25" not in starts  # Sunday off
    assert starts["2026-10-24"].hour == 4  # 06:00 CEST = 04:00 UTC
    assert starts["2026-10-26"].hour == 5  # 06:00 CET = 05:00 UTC
    assert {w.first_of_day for w in windows} == {True, False}  # pauses give restarts


def test_pauses_and_shift_ends_emit_balanced_stop_restart(test_scenario):
    result = run(test_scenario)
    events = [e for o in result.outputs for e in o.events] + result.late_events
    for machine in ("M1", "M2"):
        kinds = [e["event_type"] for e in events if e["machine_id"] == machine]
        starts = kinds.count("warmup_start") + kinds.count("restart")
        assert kinds.count("stop") == starts
        assert kinds.count("warmup_start") == 4  # four working days


def test_missing_ambient_sensor_gives_null_never_invented():
    scenario = scenario_with(
        "demo",
        **{
            "calendar.days": 4,
            "splits": {
                "train_days": 1,
                "validation_days": 1,
                "calibration_days": 1,
                "test_days": 1,
            },
        },
    )
    simulator = LineSimulator(scenario)
    for _ in range(300):
        (output,) = simulator.step()
        index = [m.machine_id for m in scenario.machines].index(output.machine_id)
        if index in MACHINES_WITHOUT_AMBIENT_SENSOR:
            assert output.cycle["ambient_temp_c"] is None
        else:
            assert output.cycle["ambient_temp_c"] is not None


def test_policies_share_random_numbers_until_they_act_differently(test_scenario):
    """Lots and inserts depend on the seed, not on the decisions taken."""
    baseline = run(test_scenario)

    class Idle:
        def decide(self, outputs):
            return []

    idle = run(test_scenario, policy=Idle())
    for machine in ("M1", "M2"):
        first = [o.cycle["material_hrc_cert"] for o in baseline.outputs if o.machine_id == machine]
        second = [o.cycle["material_hrc_cert"] for o in idle.outputs if o.machine_id == machine]
        common = min(len(first), len(second))
        assert common > 100 and first[:common] == second[:common]
