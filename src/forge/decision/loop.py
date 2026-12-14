"""Closed loop: a policy acts on the line simulator and the outcome is counted.

The simulator's common random numbers make two policies on one seed see the
same wear rates, material lots and process noise; they differ through their
actions only. (The gauge's noise stream advances with every measurement, so
extra inspections change the noise of later gauge readings.)

Several seeds of one group advance side by side, so that the model scores their
rows in one batch. The group size is fixed, independent of ``n_jobs``.

Accounting, on the hidden truth (evaluation only, never shown to a policy):
a part whose gauge reading is valid and out of specification is scrapped,
conforming or not; every other part is delivered, and a delivered part that is
truly non-conforming has escaped. A part sent to control waits for its result.
"""

from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace

from joblib import Parallel, delayed
from threadpoolctl import threadpool_limits

from forge.config import Costs, Scenario
from forge.decision.runs import Policy
from forge.sim.line import LineSimulator

GROUP_SIZE = 4

COST_ITEMS = (
    ("escaped_nonconforming", "nonconforming_delivered"),
    ("scrap", "scrapped"),
    ("inspection", "inspections_extra"),
    ("tool_change", "tool_changes"),
    ("stop_per_min", "stop_minutes"),
    ("offset_correction", "offset_corrections"),
)


@dataclass(frozen=True)
class Outcome:
    """Counts of one run of one policy."""

    policy: str
    seed: int
    parts: int
    nonconforming_produced: int
    nonconforming_delivered: int
    scrapped: int
    conforming_scrapped: int
    inspections_routine: int
    inspections_extra: int
    tool_changes: int
    offset_corrections: int
    stops: int
    stop_minutes: float

    def to_dict(self) -> dict:
        return asdict(self)


def gauge_rejects(measurement: dict, quality) -> bool:
    """A valid reading out of specification; a rejected reading decides nothing."""
    if measurement["gauge_status"] != "ok":
        return False
    ra = measurement["ra_um"]
    return (
        abs(measurement["bore_dev_um"]) > quality.bore_tolerance_um
        or measurement["roundness_um"] > quality.roundness_max_um
        or (ra is not None and ra > quality.ra_max_um)
    )


class Ledger:
    """Truth and results of one run."""

    def __init__(self, quality):
        self.quality = quality
        self.conforming: dict[str, bool] = {}
        self.rejected: set[str] = set()
        self.measured = self.tool_changes = self.offset_corrections = self.stops = 0
        self.stop_minutes = 0.0

    def cycle(self, output):
        self.conforming[output.cycle["cycle_id"]] = output.truth["conforming"]
        self.record(output.events, output.measurements)

    def record(self, events, measurements):
        for event in events:
            self.tool_changes += event["event_type"] == "tool_change"
            self.offset_corrections += event["event_type"] == "offset_correction"
        for measurement in measurements:
            self.measured += 1
            if gauge_rejects(measurement, self.quality):
                self.rejected.add(measurement["cycle_id"])

    def actions(self, actions):
        for action in actions:
            if action.kind == "stop":
                self.stops += 1
                self.stop_minutes += action.value

    def outcome(self, policy: str, seed: int, routine: int) -> Outcome:
        bad = {cycle for cycle, ok in self.conforming.items() if not ok}
        return Outcome(
            policy=policy,
            seed=seed,
            parts=len(self.conforming),
            nonconforming_produced=len(bad),
            nonconforming_delivered=len(bad - self.rejected),
            scrapped=len(self.rejected),
            conforming_scrapped=len(self.rejected - bad),
            inspections_routine=routine,
            inspections_extra=self.measured - routine,
            tool_changes=self.tool_changes,
            offset_corrections=self.offset_corrections,
            stops=self.stops,
            stop_minutes=self.stop_minutes,
        )


@dataclass
class RunResult:
    outcome: Outcome
    records: list
    reasons: dict


def _run_group(policy: Policy, scenario: Scenario, seeds: Sequence[int]) -> list[RunResult]:
    simulators = [LineSimulator(scenario, seed) for seed in seeds]
    runs = [policy.new_run(scenario) for _ in seeds]
    ledgers = [Ledger(scenario.quality) for _ in seeds]
    pending = [[] for _ in seeds]
    active = list(range(len(seeds)))
    with threadpool_limits(limits=1):  # one-row predictions: threads only add overhead
        while active:
            waiting = []
            for i in list(active):
                outputs = simulators[i].step(pending[i])
                if not outputs:
                    active.remove(i)
                    continue
                for output in outputs:
                    ledgers[i].cycle(output)
                    visible = replace(output, truth={})
                    waiting.append((i, visible, runs[i].observe(visible)))
            rows = [row for _, _, row in waiting if row is not None]
            inferences = iter(policy.models.infer(rows) if rows else ())
            for i, output, row in waiting:
                inference = None if row is None else next(inferences)
                pending[i] = runs[i].act(output, row, inference)
                ledgers[i].actions(pending[i])
    results = []
    for seed, simulator, run, ledger in zip(seeds, simulators, runs, ledgers, strict=True):
        ledger.record(*simulator.drain())
        every = scenario.control.sample_every_n
        routine = sum(machine.seq // every for machine in simulator.machines)
        outcome = ledger.outcome(policy.name, seed, routine)
        results.append(RunResult(outcome, list(run.records), dict(run.reasons or {})))
    return results


def run_closed_loop(
    policy: Policy, scenario: Scenario, seeds: Sequence[int], n_jobs: int = 1
) -> list[RunResult]:
    """One result per seed, in the order of ``seeds``."""
    seeds = list(seeds)
    groups = [seeds[i : i + GROUP_SIZE] for i in range(0, len(seeds), GROUP_SIZE)]
    if n_jobs == 1 or len(groups) == 1:
        done = [_run_group(policy, scenario, group) for group in groups]
    else:
        done = Parallel(n_jobs=n_jobs)(
            delayed(_run_group)(policy, scenario, group) for group in groups
        )
    return [result for group in done for result in group]


def cost_breakdown(outcome: Outcome, costs: Costs) -> dict:
    """Hypothetical cost of each item, the total, and the total per 1000 parts produced."""
    breakdown = {item: getattr(costs, item) * getattr(outcome, count) for item, count in COST_ITEMS}
    total = sum(breakdown.values())
    return {**breakdown, "total": total, "per_1000_parts": 1000.0 * total / outcome.parts}
