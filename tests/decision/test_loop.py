"""Closed loop: accounting, common random numbers, hidden truth, batch = loop parity."""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import pytest

from forge.config import Costs
from forge.decision.loop import Ledger, Outcome, cost_breakdown, gauge_rejects, run_closed_loop
from forge.decision.policy import DecisionParams
from forge.decision.runs import ForgePolicy, Policy, PolicyRun, PracticePolicy
from forge.features.build import build_features
from forge.sim.line import CurrentPracticePolicy, LineSimulator, run

SEED = 1001
PARAMS = DecisionParams(inspect_risk=0.02, max_tool_life=120)


def measurement(**changes):
    values = {
        "cycle_id": "c",
        "gauge_status": "ok",
        "bore_dev_um": 1.0,
        "roundness_um": 1.5,
        "ra_um": None,
    }
    return {**values, **changes}


def test_gauge_verdict(line):
    quality = line.quality
    assert not gauge_rejects(measurement(), quality)
    assert gauge_rejects(measurement(bore_dev_um=-8.1), quality)
    assert gauge_rejects(measurement(roundness_um=4.1), quality)
    assert gauge_rejects(measurement(ra_um=0.81), quality)
    assert not gauge_rejects(measurement(bore_dev_um=50.0, gauge_status="rejected"), quality)


def test_ledger_splits_escaped_and_scrapped_parts(line):
    ledger = Ledger(line.quality)
    ledger.conforming = {"good": True, "false_reject": True, "caught": False, "escaped": False}
    ledger.record(
        [{"event_type": "tool_change"}, {"event_type": "restart"}],
        [
            measurement(cycle_id="false_reject", bore_dev_um=9.0),
            measurement(cycle_id="caught", bore_dev_um=9.0),
            measurement(cycle_id="escaped"),  # the gauge missed it
        ],
    )
    outcome = ledger.outcome("p", 1, routine=1)
    assert (outcome.nonconforming_produced, outcome.nonconforming_delivered) == (2, 1)
    assert (outcome.scrapped, outcome.conforming_scrapped) == (2, 1)
    assert (outcome.inspections_routine, outcome.inspections_extra) == (1, 2)
    assert (outcome.tool_changes, outcome.parts) == (1, 4)


def test_cost_breakdown():
    costs = Costs(
        label="hypothétiques",
        escaped_nonconforming=500,
        scrap=40,
        inspection=5,
        tool_change=30,
        stop_per_min=10,
        offset_correction=2,
    )
    outcome = Outcome("p", 1, 2000, 9, 2, 3, 0, 200, 10, 4, 5, 1, 15.0)
    breakdown = cost_breakdown(outcome, costs)
    assert breakdown["total"] == 2 * 500 + 3 * 40 + 10 * 5 + 4 * 30 + 15 * 10 + 5 * 2
    assert breakdown["per_1000_parts"] == pytest.approx(breakdown["total"] / 2)


def test_loop_with_current_practice_is_the_batch_run(line):
    batch = run(line, SEED)
    (result,) = run_closed_loop(PracticePolicy(), line, [SEED])
    outcome = result.outcome
    measurements = [m for o in batch.outputs for m in o.measurements] + batch.late_measurements
    events = [e for o in batch.outputs for e in o.events] + batch.late_events
    assert outcome.parts == len(batch.outputs)
    assert outcome.nonconforming_produced == sum(not o.truth["conforming"] for o in batch.outputs)
    assert outcome.tool_changes == sum(e["event_type"] == "tool_change" for e in events)
    assert outcome.inspections_routine == len(measurements)
    assert outcome.inspections_extra == 0


def test_inspecting_every_part_is_counted(line):
    (result,) = run_closed_loop(PracticePolicy(inspect_all=True), line, [SEED])
    outcome = result.outcome
    assert outcome.inspections_routine + outcome.inspections_extra == outcome.parts
    assert outcome.nonconforming_delivered <= outcome.nonconforming_produced


def _trace(line, tool_life):
    """Outputs and actions, step by step, of a current-practice run with another insert life."""
    simulator = LineSimulator(line, SEED)
    policy = CurrentPracticePolicy(line)
    policy.tool_life = tool_life
    actions, outputs, taken = [], [], []
    while step := simulator.step(actions):
        actions = policy.decide(step)
        outputs.append(step[0])
        taken.append(tuple(actions))
    return outputs, taken


def test_common_random_numbers(line):
    """Same seed: identical parts until the first action differs, same lots afterwards."""
    long_life, short_life = _trace(line, 120), _trace(line, 40)
    first = next(
        i for i, (a, b) in enumerate(zip(long_life[1], short_life[1], strict=False)) if a != b
    )
    assert first >= 30
    for a, b in zip(long_life[0][: first + 1], short_life[0][: first + 1], strict=True):
        assert a.cycle == b.cycle and a.truth == b.truth

    def lots(outputs):
        return {
            o.cycle["cycle_id"]: (o.cycle["material_lot"], o.cycle["material_hrc_cert"])
            for o in outputs
        }

    a, b = lots(long_life[0]), lots(short_life[0])
    assert all(a[key] == b[key] for key in a.keys() & b.keys())


@dataclass
class _Spy(Policy):
    """Wraps a policy and keeps what it was given and what it computed."""

    inner: Policy
    name: str = "spy"
    outputs: list = field(default_factory=list)
    rows: list = field(default_factory=list)

    @property
    def models(self):
        return self.inner.models

    def new_run(self, scenario):
        spy, run_ = self, self.inner.new_run(scenario)

        class Run(PolicyRun):
            records = run_.records
            reasons = run_.reasons

            def observe(self, output):
                row = run_.observe(output)
                spy.outputs.append(output)
                spy.rows.append(row)
                return row

            def act(self, output, row, inference):
                return run_.act(output, row, inference)

        return Run()


def test_forge_never_sees_the_truth_and_computes_the_batch_features(models, line):
    spy = _Spy(ForgePolicy(models, PARAMS))
    run_closed_loop(spy, line, [SEED])
    assert spy.outputs and all(o.truth == {} for o in spy.outputs)
    sensors = line.physics.sensors
    rates = {
        "spindle_power_w": sensors.power_rate_hz,
        "vib_accel_g": sensors.vibration_rate_hz,
    }
    tables = {
        "cycles": pd.DataFrame([o.cycle for o in spy.outputs]),
        "measurements": pd.DataFrame([m for o in spy.outputs for m in o.measurements]),
        "events": pd.DataFrame([e for o in spy.outputs for e in o.events]),
        "signals": pd.DataFrame(
            [
                {
                    "cycle_id": o.cycle["cycle_id"],
                    "channel": channel,
                    "sample_rate_hz": rates[channel],
                    "values": np.asarray(values),
                }
                for o in spy.outputs
                for channel, values in o.signals.items()
            ]
        ),
    }
    batch, _ = build_features(tables)
    online = pd.DataFrame(spy.rows)[list(batch.columns)]
    online["end_ts"] = pd.to_datetime(online["end_ts"], utc=True)
    pd.testing.assert_frame_equal(
        online.sort_values("cycle_id").reset_index(drop=True),
        batch.sort_values("cycle_id").reset_index(drop=True),
        check_dtype=False,
        check_exact=True,
    )


def test_forge_records_every_decision_and_leaves_the_models_untouched(models, line):
    before = {m: models.drift.status(m) for m in models.drift.machines}
    cycles = {m: models.drift.machines[m].cycles for m in models.drift.machines}
    policy = ForgePolicy(models, PARAMS, keep_records=True)
    (first,) = run_closed_loop(policy, line, [SEED])
    (again,) = run_closed_loop(policy, line, [SEED])
    assert len(first.records) == first.outcome.parts
    assert first.outcome == again.outcome and first.records == again.records
    assert {r.model_version for r in first.records} == {models.version}
    assert sum(first.reasons.values()) == sum(len(r.reasons) for r in first.records)
    assert {m: models.drift.status(m) for m in models.drift.machines} == before
    assert {m: models.drift.machines[m].cycles for m in models.drift.machines} == cycles
