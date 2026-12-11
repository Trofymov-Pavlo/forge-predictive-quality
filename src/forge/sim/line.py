"""Step-by-step simulator of a hard-turning line, deterministic for a seed.

``LineSimulator(scenario, seed).step(actions)`` applies the actions at the
current decision instant (``end_ts`` of the last returned cycle), then runs the
next cycle of the line and returns it as a ``CycleOutput``. Batch generation
(``run``) is the same loop driven by ``CurrentPracticePolicy``, so the batch
data and a step-by-step replay with that policy are identical by construction.

Randomness: every machine owns independent generators derived from the seed
(``SeedSequence([seed, machine_index])``), one per concern: cycle timing,
process noise, inserts, material lots and gauge. Each cycle draws the same
number of process values whatever happens, so two policies replayed on one
seed see the same wear rates, lots and noise (common random numbers) and differ
only through their actions.

Time is kept in integer milliseconds since the Unix epoch (UTC); exported
timestamps therefore have millisecond resolution.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from forge.config import FaultType, Scenario
from forge.sim import physics
from forge.sim.calendar import working_windows

SIM_VERSION = "1.0.0"

HANDLING_S = 15.0  # unload / load between two parts
CYCLE_TIME_SD_S = 0.3
TOOL_CHANGE_S = 120.0
MIN_MEASUREMENT_DELAY_MIN = 5.0
GAUGE_REJECT_PROBABILITY = 0.005
GAUGE_REJECT_ERROR_UM = 20.0
GAUGE_ROUNDNESS_NOISE_UM = 0.1
GAUGE_RA_NOISE_UM = 0.01
RA_EVERY_N_MEASUREMENTS = 5  # the profilometer measures Ra on one gauged part in five
SPIKES_PER_FAULTY_CYCLE = 3
# The third machine of a scenario has no ambient temperature sensor: its
# ambient_temp_c is null, never invented.
MACHINES_WITHOUT_AMBIENT_SENSOR = frozenset({2})

CHANNELS = ("spindle_power_w", "vib_accel_g")
SENSOR_FAULTS = (FaultType.SENSOR_DROPOUT, FaultType.SENSOR_FROZEN, FaultType.SENSOR_SPIKES)


def to_timestamp(ms: int) -> pd.Timestamp:
    return pd.Timestamp(ms, unit="ms", tz="UTC")


def _ms(moment) -> int:
    return int(round(moment.timestamp() * 1000))


# ------------------------------------------------------------------ actions


@dataclass(frozen=True)
class Action:
    kind: str  # offset_correction | tool_change | stop | inspect
    machine_id: str | None = None
    value: float | None = None
    part_id: str | None = None
    source: str = "policy"  # operator | automatic | policy (events.source)


def offset_correction(machine_id: str, delta_um: float, source: str = "policy") -> Action:
    return Action("offset_correction", machine_id, float(delta_um), source=source)


def tool_change(machine_id: str, source: str = "policy") -> Action:
    return Action("tool_change", machine_id, source=source)


def stop(machine_id: str, minutes: float, source: str = "policy") -> Action:
    if minutes <= 0:
        raise ValueError("stop : durée > 0 requise")
    return Action("stop", machine_id, float(minutes), source=source)


def inspect(part_id: str, source: str = "policy") -> Action:
    return Action("inspect", part_id=part_id, source=source)


# ------------------------------------------------------------------ outputs


@dataclass(frozen=True)
class CycleOutput:
    """One finished cycle and what became known on its machine by ``end_ts``.

    ``cycle`` is a row of the ``cycles`` table; ``signals`` maps each recorded
    channel to its float32 samples (empty when the acquisition is missing);
    ``events`` and ``measurements`` hold the rows of this machine whose ``ts`` /
    ``measured_ts`` is at most ``end_ts`` and were not delivered before.
    ``truth`` is hidden ground truth: evaluation only, never a model input.
    """

    machine_id: str
    cycle: dict
    signals: dict[str, np.ndarray]
    events: tuple[dict, ...]
    measurements: tuple[dict, ...]
    truth: dict


@dataclass
class _Insert:
    index: int
    tool_id: str
    rate_mm_per_cycle: float
    offset_um: float
    chatter_hz: float
    vb_mm: float = 0.0
    parts: int = 0
    chipped: bool = False


@dataclass
class _Part:
    machine: "_Machine"
    part_id: str
    cycle_id: str
    true_bore_dev_um: float
    true_roundness_um: float
    true_ra_um: float
    measured: bool = False


@dataclass
class _Machine:
    index: int
    machine_id: str
    program_id: str
    spindle_speed_rpm: float
    feed_mm_rev: float
    cycle_time_s: float
    timing: np.random.Generator
    process: np.random.Generator
    tools: np.random.Generator
    material: np.random.Generator
    gauge: np.random.Generator
    seq: int = 0
    durations: dict = field(default_factory=dict)
    plan: tuple | None = None  # (start_ms, end_ms, window_index)
    plan_valid: bool = False
    last_end_ms: int | None = None
    busy_until_ms: int = 0
    resume_ms: int | None = None
    resume_source: str = "operator"
    window: int | None = None
    window_closed: bool = True
    running: bool = False
    clock_ms: int | None = None
    thermal_um: float = 0.0
    setpoint_offset_um: float = 0.0
    insert: _Insert | None = None
    inserts_used: int = 0
    lots_used: int = 0
    lot_id: str = ""
    lot_parts_left: int = 0
    lot_true_hrc: float = 0.0
    lot_cert_hrc: float = 0.0
    day_key: str = ""
    day_count: int = 0
    measured_count: int = 0
    pending_events: list = field(default_factory=list)
    pending_measurements: list = field(default_factory=list)
    deferred: list = field(default_factory=list)
    event_count: int = 0


class LineSimulator:
    """Deterministic line simulator; see the module docstring."""

    def __init__(self, scenario: Scenario, seed: int | None = None):
        self.scenario = scenario
        self.seed = scenario.seed if seed is None else int(seed)
        self.zone = ZoneInfo(scenario.calendar.timezone)
        self.windows = working_windows(scenario.calendar)
        self.window_ms = [(_ms(w.start), _ms(w.end)) for w in self.windows]
        self.physics = scenario.physics
        self.machines: list[_Machine] = []
        for index, config in enumerate(scenario.machines):
            streams = [
                np.random.default_rng(child)
                for child in np.random.SeedSequence([self.seed, index]).spawn(5)
            ]
            self.machines.append(
                _Machine(
                    index=index,
                    machine_id=config.machine_id,
                    program_id=config.program_id,
                    spindle_speed_rpm=config.spindle_speed_rpm,
                    feed_mm_rev=config.feed_mm_rev,
                    cycle_time_s=config.cycle_time_s,
                    timing=streams[0],
                    process=streams[1],
                    tools=streams[2],
                    material=streams[3],
                    gauge=streams[4],
                )
            )
        self.by_id = {m.machine_id: m for m in self.machines}
        self.faults = defaultdict(list)  # machine_id -> [InjectedFault]
        for fault in scenario.faults:
            self.faults[fault.machine_id].append(fault)
        self.parts: dict[str, _Part] = {}
        self.measurement_count = 0
        self.now_ms = self.window_ms[0][0] if self.windows else 0
        self.done = not self.windows
        self.fault_cycles: dict[str, int] = defaultdict(int)
        for machine in self.machines:
            self._new_insert(machine)

    # -------------------------------------------------------------- public

    def step(self, actions=None) -> list[CycleOutput]:
        """Apply ``actions`` now, run the next cycle of the line, return it."""
        for action in actions or ():
            self._apply(action, self.now_ms)
        candidates = []
        for machine in self.machines:
            plan = self._plan(machine)
            if plan is not None:
                candidates.append((plan[1], machine.index, machine))
        if not candidates:
            self.done = True
            return []
        _, _, machine = min(candidates)
        output = self._run_cycle(machine)
        self.now_ms = machine.last_end_ms
        return [output]

    def drain(self) -> tuple[list[dict], list[dict]]:
        """After the last cycle: close the calendar and return what is still pending."""
        if not self.done:
            raise RuntimeError("drain() seulement après la fin de la simulation")
        events, measurements = [], []
        for machine in self.machines:
            if machine.window is not None and self.window_ms:
                self._sync(machine, self.window_ms[-1][1])
            events += machine.pending_events
            measurements += machine.pending_measurements
            machine.pending_events, machine.pending_measurements = [], []
        events.sort(key=lambda e: (e["ts"], e["event_id"]))
        measurements.sort(key=lambda m: (m["measured_ts"], m["measurement_id"]))
        return events, measurements

    def local_day_index(self, ms: int) -> int:
        local = to_timestamp(ms).tz_convert(self.zone).date()
        return (local - self.scenario.calendar.start_date).days

    # -------------------------------------------------------------- faults

    def _fault(self, machine: _Machine, kind: FaultType, day: int) -> float:
        """Intensity of the active fault of this kind (0 when none)."""
        intensity = 0.0
        for fault in self.faults.get(machine.machine_id, ()):
            if fault.type != kind or day < fault.start_day:
                continue
            if fault.end_day is not None and day >= fault.end_day:
                continue
            intensity = max(intensity, fault.intensity)
        return intensity

    # -------------------------------------------------------------- planning

    def _duration_ms(self, machine: _Machine, seq: int) -> int:
        if seq not in machine.durations:
            seconds = machine.cycle_time_s + CYCLE_TIME_SD_S * machine.timing.standard_normal()
            machine.durations[seq] = int(round(max(1.0, seconds) * 1000))
        return machine.durations[seq]

    def _plan(self, machine: _Machine):
        if machine.plan_valid:
            return machine.plan
        duration = self._duration_ms(machine, machine.seq)
        earliest = self.window_ms[0][0]
        if machine.last_end_ms is not None:
            earliest = machine.last_end_ms + int(HANDLING_S * 1000)
        earliest = max(earliest, machine.busy_until_ms)
        if machine.resume_ms is not None:
            earliest = max(earliest, machine.resume_ms)
        plan = None
        first = machine.window if machine.window is not None else 0
        for index in range(first, len(self.window_ms)):
            start, end = self.window_ms[index]
            begin = max(earliest, start)
            if begin + duration <= end:
                plan = (begin, begin + duration, index)
                break
        machine.plan, machine.plan_valid = plan, True
        return plan

    # -------------------------------------------------------------- state

    def _event(self, machine, ms, event_type, source, tool_id=None, value=None):
        machine.event_count += 1
        machine.pending_events.append(
            {
                "event_id": f"{machine.machine_id}-E{machine.event_count:07d}",
                "machine_id": machine.machine_id,
                "ts": to_timestamp(ms),
                "event_type": event_type,
                "tool_id": tool_id,
                "value": value,
                "source": source,
            }
        )

    def _thermal(self, machine: _Machine, ms: int):
        if machine.clock_ms is None:
            machine.clock_ms = ms
            return
        dt_s = (ms - machine.clock_ms) / 1000.0
        params = self.physics.thermal
        if machine.running:
            day = self.windows[machine.window].day_index
            coolant_fault = self._fault(machine, FaultType.THERMAL_DRIFT, day)
            target = params.amplitude_um * (1.0 + coolant_fault)
            tau = params.warmup_tau_min
        else:
            target, tau = 0.0, params.cooldown_tau_min
        machine.thermal_um = physics.thermal_update_um(machine.thermal_um, target, dt_s, tau)
        machine.clock_ms = max(machine.clock_ms, ms)

    def _sync(self, machine: _Machine, ms: int):
        """Bring the machine's thermal state and calendar events up to ``ms``."""
        while machine.window is not None and not machine.window_closed:
            end = self.window_ms[machine.window][1]
            if machine.running and end <= ms:
                self._thermal(machine, end)
                self._event(machine, end, "stop", "automatic")
                machine.running, machine.window_closed = False, True
            elif not machine.running and machine.resume_ms is not None:
                if machine.resume_ms >= end:
                    if end <= ms:
                        self._thermal(machine, end)
                        machine.window_closed = True
                        continue
                    break
                if machine.resume_ms > ms:
                    break
                self._thermal(machine, machine.resume_ms)
                self._event(machine, machine.resume_ms, "restart", machine.resume_source)
                machine.running, machine.resume_ms = True, None
            else:
                break
        if machine.clock_ms is None or ms > machine.clock_ms:
            self._thermal(machine, ms)

    def _open_window(self, machine: _Machine, index: int):
        start = self.window_ms[index][0]
        self._sync(machine, start)
        if machine.window is not None and not machine.window_closed and not machine.running:
            machine.window_closed = True  # stopped by a policy until past the window end
        self._thermal(machine, start)
        kind = "warmup_start" if self.windows[index].first_of_day else "restart"
        machine.window, machine.window_closed = index, False
        machine.running, machine.resume_ms = True, None
        self._event(machine, start, kind, "operator")

    def _new_insert(self, machine: _Machine):
        wear = self.physics.wear
        rate_factor, offset, jitter = machine.tools.standard_normal(3)
        sigma = np.sqrt(np.log1p(wear.rate_cv**2))
        machine.inserts_used += 1
        machine.insert = _Insert(
            index=machine.inserts_used,
            tool_id=f"{machine.machine_id}-I{machine.inserts_used:04d}",
            rate_mm_per_cycle=wear.rate_mm_per_cycle
            * float(np.exp(sigma * rate_factor - sigma**2 / 2)),
            offset_um=float(self.physics.insert_change.position_sd_um * offset),
            chatter_hz=float(self.physics.chatter.frequency_hz + 5.0 * jitter),
        )

    def _new_lot(self, machine: _Machine, day: int):
        params = self.physics.material
        hardness, noise = machine.material.standard_normal(2)
        shift = self._fault(machine, FaultType.HARDNESS_SHIFT, day)
        machine.lots_used += 1
        machine.lot_id = f"LOT-{machine.machine_id}-{machine.lots_used:04d}"
        machine.lot_true_hrc = float(params.hrc_mean + params.hrc_sd * hardness + shift)
        machine.lot_cert_hrc = round(machine.lot_true_hrc + params.cert_noise_sd * noise, 1)
        machine.lot_parts_left = params.lot_size_parts

    # -------------------------------------------------------------- actions

    def _apply(self, action: Action, now_ms: int):
        if action.kind == "inspect":
            part = self.parts.get(action.part_id)
            if part is None:
                raise KeyError(f"inspect : pièce inconnue {action.part_id!r}")
            if not part.measured:
                self._schedule_measurement(part, now_ms)
            return
        if action.machine_id not in self.by_id:
            raise KeyError(f"action {action.kind} : machine inconnue {action.machine_id!r}")
        machine = self.by_id[action.machine_id]
        plan = self._plan(machine)
        if plan is not None and plan[0] < now_ms:
            machine.deferred.append(action)  # its next cycle has started: apply after it
            return
        self._act(machine, action, max(now_ms, machine.last_end_ms or now_ms))

    def _act(self, machine: _Machine, action: Action, ms: int):
        self._sync(machine, ms)
        insert = machine.insert
        if action.kind == "offset_correction":
            delta = round(action.value, 1)
            machine.setpoint_offset_um = round(machine.setpoint_offset_um + delta, 1)
            self._event(machine, ms, "offset_correction", action.source, insert.tool_id, delta)
        elif action.kind == "tool_change":
            self._new_insert(machine)
            machine.busy_until_ms = max(machine.busy_until_ms, ms + int(TOOL_CHANGE_S * 1000))
            self._event(machine, ms, "tool_change", action.source, machine.insert.tool_id, None)
        elif action.kind == "stop":
            resume = ms + int(round(action.value * 60_000))
            if machine.running:
                self._event(machine, ms, "stop", action.source)
                machine.running = False
            machine.resume_ms = max(machine.resume_ms or 0, resume)
            machine.resume_source = action.source
        else:
            raise ValueError(f"action inconnue {action.kind!r}")
        machine.plan_valid = False

    # -------------------------------------------------------------- measurement

    def _schedule_measurement(self, part: _Part, request_ms: int):
        machine, control = part.machine, self.scenario.control
        delay, bore, roundness, ra, error = machine.gauge.standard_normal(5)
        reject_u = machine.gauge.random()
        delay_min = max(
            MIN_MEASUREMENT_DELAY_MIN, control.delay_min_mean + control.delay_min_sd * delay
        )
        rejected = reject_u < GAUGE_REJECT_PROBABILITY
        bore_value = part.true_bore_dev_um + control.gauge_noise_um * bore
        if rejected:
            bore_value += GAUGE_REJECT_ERROR_UM * error
        machine.measured_count += 1
        self.measurement_count += 1
        has_ra = (machine.measured_count - 1) % RA_EVERY_N_MEASUREMENTS == 0
        part.measured = True
        machine.pending_measurements.append(
            {
                "measurement_id": f"{control.station_id}-{self.measurement_count:07d}",
                "part_id": part.part_id,
                "cycle_id": part.cycle_id,
                "station_id": control.station_id,
                "measured_ts": to_timestamp(request_ms + int(round(delay_min * 60_000))),
                "bore_dev_um": round(float(bore_value), 1),
                "roundness_um": round(
                    max(0.0, part.true_roundness_um + GAUGE_ROUNDNESS_NOISE_UM * roundness), 2
                ),
                "ra_um": round(max(0.0, part.true_ra_um + GAUGE_RA_NOISE_UM * ra), 3)
                if has_ra
                else None,
                "gauge_status": "rejected" if rejected else "ok",
            }
        )

    # -------------------------------------------------------------- one cycle

    def _run_cycle(self, machine: _Machine) -> CycleOutput:
        start_ms, end_ms, window = machine.plan
        if machine.window != window or machine.window_closed:
            self._open_window(machine, window)
        self._sync(machine, start_ms)
        machine.running = True
        day = self.windows[window].day_index
        p = self.physics
        if machine.lot_parts_left == 0:
            self._new_lot(machine, day)
        machine.lot_parts_left -= 1
        hrc = machine.lot_true_hrc
        thermal = machine.thermal_um
        insert = machine.insert

        # Fixed number of process draws per cycle (common random numbers).
        rng = machine.process
        u_chip, u_drop, u_frozen, u_spike = rng.random(4)
        eps_bore, eps_round, eps_ra, eps_coolant, eps_ambient = rng.standard_normal(5)
        phase = float(rng.uniform(0, 2 * np.pi))
        n_power = int(round(physics.POWER_WINDOW_S * p.sensors.power_rate_hz))
        n_vib = int(round(physics.VIB_WINDOW_S * p.sensors.vibration_rate_hz))
        noise_power = rng.standard_normal(n_power)
        noise_vib = rng.standard_normal(n_vib)
        spike_at = rng.integers(0, n_vib, SPIKES_PER_FAULTY_CYCLE)
        spike_sign = rng.choice([-1, 1], SPIKES_PER_FAULTY_CYCLE)

        faults = []
        chipping = self._fault(machine, FaultType.CHIPPING, day)
        p_chip = p.chipping.probability_per_cycle * (chipping if chipping else 1.0)
        chip_event = u_chip < min(1.0, p_chip)
        if chip_event:
            insert.vb_mm += p.chipping.wear_jump_mm
            insert.chipped = True
        accelerated = self._fault(machine, FaultType.ACCELERATED_WEAR, day)
        rate = insert.rate_mm_per_cycle * (accelerated if accelerated else 1.0)
        hardness_factor = physics.wear_rate_factor(
            hrc, p.material.hrc_mean, p.wear.hardness_sensitivity
        )
        insert.vb_mm += physics.wear_increment_mm(
            insert.vb_mm, insert.parts, rate, hardness_factor, p.wear.vb_limit_mm
        )
        insert.parts += 1
        vb = insert.vb_mm

        chatter = physics.chatter_severity(
            vb, hrc, p.chatter.vb_threshold_mm, p.chatter.hrc_threshold
        )
        forced = self._fault(machine, FaultType.CHATTER, day)
        chatter = max(chatter, min(1.0, forced))

        true_bore = physics.bore_dev_um(
            machine.setpoint_offset_um,
            insert.offset_um,
            vb,
            p.wear.bore_um_per_mm,
            thermal,
            hrc,
            p.material.hrc_mean,
            insert.chipped,
            physics.BORE_NOISE_UM * eps_bore,
        )
        true_round = physics.roundness_um(
            vb,
            p.wear.vb_limit_mm,
            chatter,
            p.chatter.roundness_gain_um,
            insert.chipped,
            physics.ROUNDNESS_NOISE_UM * eps_round,
        )
        true_ra = physics.ra_um(
            machine.feed_mm_rev,
            vb,
            p.wear.vb_limit_mm,
            chatter,
            insert.chipped,
            physics.RA_NOISE_UM * eps_ra,
        )
        quality = self.scenario.quality
        conforming = (
            abs(true_bore) <= quality.bore_tolerance_um
            and true_round <= quality.roundness_max_um
            and true_ra <= quality.ra_max_um
        )

        # Signals: generated in physical units, digitised to int16, then faults.
        mean_power = physics.spindle_power_w(
            machine.spindle_speed_rpm,
            machine.feed_mm_rev,
            vb,
            p.wear.vb_limit_mm,
            hrc,
            p.material.hrc_mean,
        )
        power = physics.power_signal(
            mean_power, machine.spindle_speed_rpm, p.sensors.power_rate_hz, noise_power
        )
        vib = physics.vibration_signal(
            vb,
            p.wear.vb_limit_mm,
            machine.spindle_speed_rpm,
            p.sensors.vibration_rate_hz,
            chatter,
            insert.chatter_hz,
            phase,
            insert.chipped,
            chip_event,
            noise_vib,
        )
        power_counts = physics.quantize(power, physics.POWER_FULL_SCALE_W)
        vib_counts = physics.quantize(vib, physics.VIB_FULL_SCALE_G)
        p_drop = max(
            p.sensors.dropout_probability,
            min(1.0, self._fault(machine, FaultType.SENSOR_DROPOUT, day)),
        )
        p_frozen = max(
            p.sensors.frozen_probability,
            min(1.0, self._fault(machine, FaultType.SENSOR_FROZEN, day)),
        )
        p_spike = max(
            p.sensors.spike_probability,
            min(1.0, self._fault(machine, FaultType.SENSOR_SPIKES, day)),
        )
        dropout, frozen, spikes = u_drop < p_drop, u_frozen < p_frozen, u_spike < p_spike
        signals: dict[str, np.ndarray] = {}
        if dropout:
            status = "missing"
            faults.append("sensor_dropout")
        else:
            if frozen:
                vib_counts = np.full_like(vib_counts, vib_counts[0])
                faults.append("sensor_frozen")
            if spikes:
                vib_counts = vib_counts.copy()
                vib_counts[spike_at] = (spike_sign * physics.ADC_MAX).astype(np.int16)
                faults.append("sensor_spikes")
            status = "degraded" if (frozen or spikes) else "ok"
            signals = {
                "spindle_power_w": physics.dequantize(power_counts, physics.POWER_FULL_SCALE_W),
                "vib_accel_g": physics.dequantize(vib_counts, physics.VIB_FULL_SCALE_G),
            }

        if chip_event or insert.chipped:
            faults.append("chipping")
        if chatter > 0:
            faults.append("chatter")
        for kind, label in (
            (FaultType.THERMAL_DRIFT, "coolant"),
            (FaultType.HARDNESS_SHIFT, "hardness_shift"),
            (FaultType.ACCELERATED_WEAR, "accelerated_wear"),
        ):
            if self._fault(machine, kind, day):
                faults.append(label)
        fault = "+".join(sorted(set(faults))) or "none"
        for label in set(faults):
            self.fault_cycles[label] += 1

        local_start = to_timestamp(start_ms).tz_convert(self.zone)
        day_key = local_start.strftime("%Y%m%d")
        if day_key != machine.day_key:
            machine.day_key, machine.day_count = day_key, 0
        machine.day_count += 1
        part_id = f"SN{day_key}{machine.machine_id}{machine.day_count:04d}"
        cycle_id = f"{machine.machine_id}-{machine.seq:07d}"
        coolant_fault = self._fault(machine, FaultType.THERMAL_DRIFT, day)
        coolant = (
            physics.coolant_temp_c(thermal, p.thermal.amplitude_um, coolant_fault)
            + 0.05 * eps_coolant
        )
        local_hour = local_start.hour + local_start.minute / 60.0
        ambient = None
        if machine.index not in MACHINES_WITHOUT_AMBIENT_SENSOR:
            ambient = round(physics.ambient_temp_c(local_hour) + 0.1 * eps_ambient, 1)
        cycle = {
            "cycle_id": cycle_id,
            "part_id": part_id,
            "machine_id": machine.machine_id,
            "tool_id": insert.tool_id,
            "program_id": machine.program_id,
            "material_lot": machine.lot_id,
            "material_hrc_cert": machine.lot_cert_hrc,
            "start_ts": to_timestamp(start_ms),
            "end_ts": to_timestamp(end_ms),
            "setpoint_offset_um": machine.setpoint_offset_um,
            "spindle_speed_rpm": machine.spindle_speed_rpm,
            "feed_mm_rev": machine.feed_mm_rev,
            "cycle_time_s": (end_ms - start_ms) / 1000.0,
            "coolant_temp_c": round(coolant, 1),
            "ambient_temp_c": ambient,
            "signal_status": status,
        }
        truth = {
            "cycle_id": cycle_id,
            "vb_mm": vb,
            "thermal_um": thermal,
            "insert_offset_um": insert.offset_um,
            "true_bore_dev_um": true_bore,
            "true_roundness_um": true_round,
            "true_ra_um": true_ra,
            "fault": fault,
            "conforming": bool(conforming),
        }

        # Advance: the cycle runs, the machine heats; then plan the next one.
        self._sync(machine, end_ms)
        machine.last_end_ms = end_ms
        machine.seq += 1
        machine.plan_valid = False
        part = _Part(machine, part_id, cycle_id, true_bore, true_round, true_ra)
        self.parts[part_id] = part
        if machine.seq % self.scenario.control.sample_every_n == 0:
            self._schedule_measurement(part, end_ms)
        for action in machine.deferred:
            self._act(machine, action, end_ms)
        machine.deferred = []

        events = [e for e in machine.pending_events if e["ts"] <= cycle["end_ts"]]
        machine.pending_events = [e for e in machine.pending_events if e["ts"] > cycle["end_ts"]]
        ready = [m for m in machine.pending_measurements if m["measured_ts"] <= cycle["end_ts"]]
        machine.pending_measurements = [
            m for m in machine.pending_measurements if m["measured_ts"] > cycle["end_ts"]
        ]
        return CycleOutput(
            machine_id=machine.machine_id,
            cycle=cycle,
            signals=signals,
            events=tuple(events),
            measurements=tuple(sorted(ready, key=lambda m: m["measured_ts"])),
            truth=truth,
        )


# ------------------------------------------------------------------ current practice


class CurrentPracticePolicy:
    """Current shop-floor practice, used for batch data and as C16 baseline.

    * Insert change every ``tool_life_parts`` parts (counted on the active insert).
    * Insert change when a measured part fails roundness or Ra (the operator
      reads the whole gauge report, not only the bore).
    * Offset correction when a measured part deviates by more than
      ``correction_threshold_um`` (half the tolerance in the scenarios): the
      operator applies minus the mean of the last ``window_parts`` valid
      measurements, ignoring parts produced before the last adjustment.
    """

    def __init__(self, scenario: Scenario):
        operator = scenario.physics.operator
        self.window = operator.window_parts
        self.threshold = operator.correction_threshold_um
        self.tool_life = operator.tool_life_parts
        self.roundness_max = scenario.quality.roundness_max_um
        self.ra_max = scenario.quality.ra_max_um
        self.parts_on_tool: dict[str, int] = defaultdict(int)
        self.active_tool: dict[str, str] = {}
        self.last_adjust: dict[str, pd.Timestamp] = {}
        self.produced_at: dict[str, pd.Timestamp] = {}
        self.history: dict[str, list[float]] = defaultdict(list)

    def decide(self, outputs: list[CycleOutput]) -> list[Action]:
        actions: list[Action] = []
        for output in outputs:
            machine, cycle = output.machine_id, output.cycle
            end = cycle["end_ts"]
            self.produced_at[cycle["cycle_id"]] = end
            if self.active_tool.get(machine) != cycle["tool_id"]:
                self.active_tool[machine] = cycle["tool_id"]
                self.parts_on_tool[machine] = 0
            self.parts_on_tool[machine] += 1
            for event in output.events:
                if event["event_type"] in ("tool_change", "offset_correction"):
                    previous = self.last_adjust.get(machine)
                    if previous is None or event["ts"] > previous:
                        self.last_adjust[machine] = event["ts"]
                        self.history[machine].clear()
            for measurement in output.measurements:
                if measurement["gauge_status"] != "ok":
                    continue
                produced = self.produced_at.get(measurement["cycle_id"])
                adjusted = self.last_adjust.get(machine)
                if produced is None or (adjusted is not None and produced <= adjusted):
                    continue
                ra = measurement["ra_um"]
                if measurement["roundness_um"] > self.roundness_max or (
                    ra is not None and ra > self.ra_max
                ):
                    self.parts_on_tool[machine] = self.tool_life  # change below
                    break
                history = self.history[machine]
                history.append(measurement["bore_dev_um"])
                if abs(measurement["bore_dev_um"]) > self.threshold:
                    recent = history[-self.window :]
                    delta = -round(sum(recent) / len(recent), 1)
                    actions.append(offset_correction(machine, delta, source="operator"))
                    self.last_adjust[machine] = end
                    history.clear()
            if self.parts_on_tool[machine] >= self.tool_life:
                actions.append(tool_change(machine, source="operator"))
                self.parts_on_tool[machine] = 0
                self.last_adjust[machine] = end
                self.history[machine].clear()
        return actions


@dataclass
class RunResult:
    outputs: list[CycleOutput]
    late_events: list[dict]
    late_measurements: list[dict]
    simulator: LineSimulator


def run(scenario: Scenario, seed: int | None = None, policy=None) -> RunResult:
    """Batch run: the step loop driven by ``policy`` (default: current practice)."""
    simulator = LineSimulator(scenario, seed)
    policy = policy if policy is not None else CurrentPracticePolicy(scenario)
    outputs: list[CycleOutput] = []
    actions: list[Action] = []
    while True:
        step = simulator.step(actions)
        if not step:
            break
        outputs += step
        actions = policy.decide(step)
    events, measurements = simulator.drain()
    return RunResult(outputs, events, measurements, simulator)


def split_bounds(scenario: Scenario) -> dict[str, dict]:
    """Day blocks of the splits, with their UTC bounds (local midnight)."""
    zone = ZoneInfo(scenario.calendar.timezone)
    splits = scenario.splits
    bounds, first = {}, 0
    for name, days in (
        ("train", splits.train_days),
        ("validation", splits.validation_days),
        ("calibration", splits.calibration_days),
        ("test", splits.test_days),
    ):
        start_day = scenario.calendar.start_date + timedelta(days=first)
        end_day = scenario.calendar.start_date + timedelta(days=first + days)
        bounds[name] = {
            "first_day": first,
            "days": days,
            "start_local": start_day.isoformat(),
            "start_utc": pd.Timestamp(start_day, tz=zone).tz_convert("UTC").isoformat(),
            "end_utc": pd.Timestamp(end_day, tz=zone).tz_convert("UTC").isoformat(),
        }
        first += days
    return bounds
