"""Incremental machine state: the single implementation of the as-of features.

``LineState`` dispatches to one ``MachineState`` per machine. Feed it in time
order, ``on_event`` and ``on_measurement`` before ``on_cycle`` at equal times
(information with ``ts ≤ end_ts`` is usable). Batch construction (training)
replays the curated tables through it; the online service feeds it as events
arrive. Both therefore compute exactly the same numbers.
"""

from collections import deque
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from forge.features.metadata import FEATURE_GROUPS

K_MEASUREMENTS = 3
EWMA_ALPHA = 0.3
NAN = float("nan")
CONTEXT_FROM_CYCLE = (
    "setpoint_offset_um",
    "material_hrc_cert",
    "spindle_speed_rpm",
    "feed_mm_rev",
    "cycle_time_s",
    "coolant_temp_c",
    "ambient_temp_c",
)


def _minutes(later, earlier) -> float:
    if earlier is None:
        return NAN
    return (later - earlier).total_seconds() / 60.0


def _float(value) -> float:
    return NAN if value is None or pd.isna(value) else float(value)


@dataclass
class _Measured:
    measured_ts: pd.Timestamp
    bore_dev_um: float
    cycle_index: int
    insert_epoch: int
    setpoint_offset_um: float


@dataclass
class MachineState:
    machine_id: str
    cycles_seen: int = 0
    insert_epoch: int = 0
    parts_since_change: int = 0
    tool_change_ts: pd.Timestamp | None = None
    energy_since_change_kj: float = 0.0
    missing_since_change: int = 0
    start_ts: pd.Timestamp | None = None
    warmup_ts: pd.Timestamp | None = None
    offset_ts: pd.Timestamp | None = None
    offset_delta_um: float = NAN
    setpoint_offset_um: float = NAN
    recent: deque = field(default_factory=lambda: deque(maxlen=K_MEASUREMENTS))
    ewma_um: float = NAN

    def on_event(self, event: dict):
        kind, ts = event["event_type"], event["ts"]
        if kind == "tool_change":
            self.insert_epoch += 1
            self.parts_since_change = 0
            self.tool_change_ts = ts
            self.energy_since_change_kj = 0.0
            self.missing_since_change = 0
        elif kind == "warmup_start":
            self.warmup_ts = self.start_ts = ts
        elif kind == "restart":
            self.start_ts = ts
        elif kind == "offset_correction":
            self.offset_ts = ts
            self.offset_delta_um = _float(event.get("value"))

    def on_measurement(self, measurement: dict, produced: tuple[int, int, float]):
        """A valid measurement of a part made by this machine; ``produced`` = its cycle position."""
        if measurement["gauge_status"] != "ok":
            return  # kept in curated, never used as a feature
        cycle_index, insert_epoch, offset = produced
        bore = float(measurement["bore_dev_um"])
        self.recent.append(
            _Measured(measurement["measured_ts"], bore, cycle_index, insert_epoch, offset)
        )
        self.ewma_um = (
            bore if np.isnan(self.ewma_um) else EWMA_ALPHA * bore + (1 - EWMA_ALPHA) * self.ewma_um
        )

    def on_cycle(self, cycle: dict, signal: dict) -> dict:
        """Features of a finished cycle, as known at its ``end_ts``; then update the state."""
        end = cycle["end_ts"]
        self.parts_since_change += 1
        energy = signal.get("power_energy_kj", NAN)
        if np.isnan(energy):
            self.missing_since_change += 1
        else:
            self.energy_since_change_kj += energy
        self.setpoint_offset_um = float(cycle["setpoint_offset_um"])
        features = {name: _float(cycle[name]) for name in CONTEXT_FROM_CYCLE}
        features.update({name: signal[name] for name in FEATURE_GROUPS["signal"]})
        features.update(
            parts_since_tool_change=float(self.parts_since_change),
            minutes_since_tool_change=_minutes(end, self.tool_change_ts),
            energy_since_tool_change_kj=self.energy_since_change_kj,
            missing_signal_cycles_since_tool_change=float(self.missing_since_change),
            minutes_since_start=_minutes(end, self.start_ts),
            minutes_since_warmup=_minutes(end, self.warmup_ts),
            minutes_since_offset_correction=_minutes(end, self.offset_ts),
            last_offset_correction_um=self.offset_delta_um,
        )
        recent = list(self.recent)[::-1]  # newest first
        for i in range(K_MEASUREMENTS):
            features[f"last_meas_bore_um_{i + 1}"] = (
                recent[i].bore_dev_um if i < len(recent) else NAN
            )
        if recent:
            last = recent[0]
            features.update(
                last_meas_age_min=_minutes(end, last.measured_ts),
                last_meas_parts_ago=float(self.cycles_seen - last.cycle_index),
                last_meas_same_insert=float(last.insert_epoch == self.insert_epoch),
                offset_change_since_last_meas_um=self.setpoint_offset_um - last.setpoint_offset_um,
            )
        else:
            features.update(
                last_meas_age_min=NAN,
                last_meas_parts_ago=NAN,
                last_meas_same_insert=NAN,
                offset_change_since_last_meas_um=NAN,
            )
        features["meas_ewma_um"] = self.ewma_um
        self.cycles_seen += 1
        return features


class LineState:
    """One ``MachineState`` per machine, and the registry of produced cycles."""

    def __init__(self):
        self.machines: dict[str, MachineState] = {}
        self.produced: dict[
            str, tuple[str, int, int, float]
        ] = {}  # cycle_id -> machine, index, epoch, offset

    def machine(self, machine_id: str) -> MachineState:
        if machine_id not in self.machines:
            self.machines[machine_id] = MachineState(machine_id)
        return self.machines[machine_id]

    def on_event(self, event: dict):
        self.machine(event["machine_id"]).on_event(event)

    def on_measurement(self, measurement: dict):
        produced = self.produced.get(measurement["cycle_id"])
        if produced is None:
            return  # part not seen yet: cannot be placed in its machine's history
        machine_id, index, epoch, offset = produced
        self.machine(machine_id).on_measurement(measurement, (index, epoch, offset))

    def on_cycle(self, cycle: dict, signal: dict) -> dict:
        state = self.machine(cycle["machine_id"])
        index, epoch = state.cycles_seen, state.insert_epoch
        features = state.on_cycle(cycle, signal)
        self.produced[cycle["cycle_id"]] = (
            cycle["machine_id"],
            index,
            epoch,
            float(cycle["setpoint_offset_um"]),
        )
        return {
            "cycle_id": cycle["cycle_id"],
            "machine_id": cycle["machine_id"],
            "end_ts": cycle["end_ts"],
            "signal_status": cycle["signal_status"],
            **features,
        }
