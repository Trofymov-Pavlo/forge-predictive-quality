"""The compared policies, each as a per-run state driven cycle by cycle.

A ``Policy`` is immutable and shared; ``new_run`` gives the state of one
simulated run. For each finished cycle the loop calls ``observe(output)``, which
returns the feature row to score (or ``None`` when the policy uses no model),
then ``act(output, row, inference)``, which returns the actions to apply at
``end_ts``. ``output.truth`` is emptied by the loop before a policy sees it.

* P0 ``PracticePolicy``: the current practice of C03, optionally with another
  insert life or every part inspected (reference policies).
* P1 ``SpcPolicy``: current practice whose offset corrections come from an EWMA
  chart on the measured deviations (C09) instead of the operator's rule.
* P2 ``ForgePolicy``: prediction, interval, anomaly and drift, through
  ``policy.decide``.
"""

import copy
import math
from collections import Counter, deque
from dataclasses import dataclass, field

import numpy as np

from forge.config import Scenario
from forge.decision.models import ForgeModels
from forge.decision.policy import DecisionContext, DecisionParams, DecisionRecord, decide
from forge.features.build import FeatureStream
from forge.monitoring.spc import EWMAChart, PhaseOne
from forge.sim.line import (
    CurrentPracticePolicy,
    CycleOutput,
    inspect,
    offset_correction,
    stop,
    tool_change,
)

CENTRE_WINDOW = 10  # predictions since the last adjustment that give the process centre
SLOPE_WINDOW = 50  # predictions used by the trend rule
SLOPE_MIN_PARTS = 20


class Policy:
    """A policy that scores rows also has ``models`` (``infer``)."""

    name: str

    def new_run(self, scenario: Scenario) -> "PolicyRun":
        raise NotImplementedError


class PolicyRun:
    records: tuple | list = ()
    reasons: Counter | None = None  # decisions per reason code, when the policy has some

    def observe(self, output: CycleOutput) -> dict | None:
        return None

    def act(self, output: CycleOutput, row, inference) -> list:
        raise NotImplementedError


# ------------------------------------------------------------------ references


@dataclass(frozen=True)
class PracticePolicy(Policy):
    name: str = "P0 pratique actuelle"
    tool_life: int | None = None  # None: the scenario's
    inspect_all: bool = False

    def new_run(self, scenario):
        return _PracticeRun(scenario, self)


class _PracticeRun(PolicyRun):
    def __init__(self, scenario, policy: PracticePolicy):
        self.practice = CurrentPracticePolicy(scenario)
        if policy.tool_life is not None:
            self.practice.tool_life = policy.tool_life
        self.inspect_all = policy.inspect_all

    def act(self, output, row, inference):
        actions = self.practice.decide([output])
        if self.inspect_all:
            actions.append(inspect(output.cycle["part_id"]))
        return actions


@dataclass(frozen=True)
class SpcPolicy(Policy):
    phases: dict[str, PhaseOne]  # per machine, from the history's train measurements
    limit: float
    name: str = "P1 SPC (EWMA)"

    def new_run(self, scenario):
        return _SpcRun(scenario, self)


class _SpcRun(PolicyRun):
    def __init__(self, scenario, policy: SpcPolicy):
        self.practice = CurrentPracticePolicy(scenario)
        self.practice.threshold = math.inf  # corrections come from the chart only
        self.charts = {
            machine: EWMAChart(mean=phase.mean, sigma=phase.sigma, L=policy.limit)
            for machine, phase in policy.phases.items()
        }

    def act(self, output, row, inference):
        actions = self.practice.decide([output])
        machine, chart = output.machine_id, self.charts.get(output.machine_id)
        if chart is None:
            return actions
        for measurement in output.measurements:
            if measurement["gauge_status"] != "ok":
                continue
            produced = self.practice.produced_at.get(measurement["cycle_id"])
            adjusted = self.practice.last_adjust.get(machine)
            if produced is None or (adjusted is not None and produced <= adjusted):
                continue  # made before the last adjustment: says nothing about today
            result = chart.update(measurement["bore_dev_um"])
            if result["alarm"]:
                delta = -round(result["statistic"], 1)
                actions.append(offset_correction(machine, delta, source="operator"))
                self.practice.last_adjust[machine] = output.cycle["end_ts"]
                chart.reset()
        return actions


# ------------------------------------------------------------------ Forge


@dataclass
class _Memory:
    """What the rule remembers of one machine between two cycles."""

    risk_window: int
    anomaly_window: int
    tool_id: str | None = None
    parts_since_change: int = 0
    gauge_failed: bool = False
    changed_ts: object = None
    adjusted_ts: object = None
    predictions: deque = field(default_factory=lambda: deque(maxlen=SLOPE_WINDOW))
    risks: deque = field(default_factory=deque)
    hits: deque = field(default_factory=deque)

    def __post_init__(self):
        self.risks = deque(maxlen=self.risk_window)
        self.hits = deque(maxlen=self.anomaly_window)

    def adjusted(self, ts):
        self.adjusted_ts = ts
        self.predictions.clear()

    def changed(self, ts):
        self.adjusted(ts)
        self.changed_ts = ts
        self.parts_since_change = 0
        self.gauge_failed = False
        self.risks.clear()
        self.hits.clear()


def feed(stream: FeatureStream, output: CycleOutput, rates: dict[str, float]) -> dict:
    """Features of one simulator output, in the arrival order of ``build_features``.

    Measurements first, then the events strictly before ``end_ts``, the cycle,
    and last the events stamped at ``end_ts`` (they apply to the next cycle).
    """
    end = output.cycle["end_ts"]
    for measurement in output.measurements:
        stream.on_measurement(measurement)
    for event in output.events:
        if event["ts"] < end:
            stream.on_event(event)
    signals = {
        channel: (np.asarray(values, dtype=np.float64), rates[channel])
        for channel, values in output.signals.items()
    }
    row = stream.on_cycle(output.cycle, signals)
    for event in output.events:
        if event["ts"] >= end:
            stream.on_event(event)
    return row


@dataclass(frozen=True)
class ForgePolicy(Policy):
    models: ForgeModels
    params: DecisionParams
    name: str = "P2 Forge"
    keep_records: bool = False

    def new_run(self, scenario):
        return _ForgeRun(scenario, self)


class _ForgeRun(PolicyRun):
    def __init__(self, scenario, policy: ForgePolicy):
        self.models, self.params = policy.models, policy.params
        self.keep_records, self.records = policy.keep_records, []
        self.reasons = Counter()
        sensors, quality = scenario.physics.sensors, scenario.quality
        self.rates = {
            "spindle_power_w": sensors.power_rate_hz,
            "vib_accel_g": sensors.vibration_rate_hz,
        }
        self.roundness_max, self.ra_max = quality.roundness_max_um, quality.ra_max_um
        self.stream = FeatureStream()
        self.monitor = copy.deepcopy(policy.models.drift)
        self.machines: dict[str, _Memory] = {}
        self.produced_at: dict = {}

    def memory(self, machine_id: str) -> _Memory:
        if machine_id not in self.machines:
            self.machines[machine_id] = _Memory(self.params.risk_window, self.params.anomaly_window)
        return self.machines[machine_id]

    def record_event(self, event):
        memory = self.memory(event["machine_id"])
        kind, ts = event["event_type"], event["ts"]
        if kind == "tool_change" and (memory.changed_ts is None or ts > memory.changed_ts):
            memory.changed(ts)
        elif kind == "offset_correction" and (
            memory.adjusted_ts is None or ts > memory.adjusted_ts
        ):
            memory.adjusted(ts)

    def record_measurement(self, machine_id, measurement):
        if measurement["gauge_status"] != "ok":
            return
        memory = self.memory(machine_id)
        self.monitor.update_measurement(
            measurement["cycle_id"], machine_id, measurement["bore_dev_um"]
        )
        produced = self.produced_at.get(measurement["cycle_id"])
        if produced is None or (memory.changed_ts is not None and produced <= memory.changed_ts):
            return
        ra, roundness = measurement["ra_um"], measurement["roundness_um"]
        if (roundness is not None and roundness > self.roundness_max) or (
            ra is not None and ra > self.ra_max
        ):
            memory.gauge_failed = True

    def observe(self, output):
        memory, cycle = self.memory(output.machine_id), output.cycle
        self.produced_at[cycle["cycle_id"]] = cycle["end_ts"]
        for event in output.events:
            self.record_event(event)
        if memory.tool_id != cycle["tool_id"]:
            memory.tool_id = cycle["tool_id"]
            memory.parts_since_change = 0
        memory.parts_since_change += 1
        for measurement in output.measurements:
            self.record_measurement(output.machine_id, measurement)
        return feed(self.stream, output, self.rates)

    def context(self, output, row, inference) -> DecisionContext:
        """Add this cycle to the machine's memory and describe the situation."""
        memory, cycle = self.memory(output.machine_id), output.cycle
        drift = self.monitor.update(row, inference["pred_bore_um"])
        score = inference["anomaly_score"]
        memory.predictions.append(inference["pred_bore_um"])
        memory.risks.append(inference["p_nonconforming"])
        memory.hits.append(score is not None and score > self.models.anomaly_threshold)
        recent = list(memory.predictions)[-CENTRE_WINDOW:]
        slope = None
        if len(memory.predictions) >= SLOPE_MIN_PARTS:
            y = np.asarray(memory.predictions)
            x = np.arange(y.size) - (y.size - 1) / 2.0
            slope = float(x @ y / (x @ x))
        return DecisionContext(
            cycle_id=cycle["cycle_id"],
            machine_id=output.machine_id,
            part_id=cycle["part_id"],
            end_ts=cycle["end_ts"].to_pydatetime(),
            signal_status=cycle["signal_status"],
            tolerance_um=self.models.tolerance_um,
            pred_bore_um=inference["pred_bore_um"],
            lo_um=inference["lo_um"],
            hi_um=inference["hi_um"],
            state=inference["state"],
            p_nonconforming=inference["p_nonconforming"],
            anomaly_score=score,
            anomaly_threshold=self.models.anomaly_threshold,
            anomaly_hits=int(sum(memory.hits)),
            drift_state=drift.state.value,
            centre_um=float(np.mean(recent)) if recent else None,
            centre_parts=len(memory.predictions),
            slope_um_per_part=slope,
            mean_risk=float(np.mean(memory.risks)),
            risk_parts=len(memory.risks),
            parts_since_change=memory.parts_since_change,
            gauge_failed=memory.gauge_failed,
        )

    def act(self, output, row, inference):
        context = self.context(output, row, inference)
        decision = decide(context, self.params)
        self.reasons.update(decision.reasons)
        if self.keep_records:
            self.records.append(DecisionRecord.build(context, decision, self.models.version))
        machine, end = output.machine_id, output.cycle["end_ts"]
        memory, actions = self.memory(machine), []
        if decision.inspect:
            actions.append(inspect(context.part_id))
        if decision.change_tool:
            actions.append(tool_change(machine))
            memory.changed(end)
        if decision.offset_delta_um is not None:
            actions.append(offset_correction(machine, decision.offset_delta_um))
            memory.adjusted(end)
        if decision.stop_minutes is not None:
            actions.append(stop(machine, decision.stop_minutes))
        return actions
