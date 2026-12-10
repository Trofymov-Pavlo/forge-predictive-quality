"""YAML configuration: simulated scenarios and hypothetical decision costs.

The structure is fixed here; physical values may be refined by the simulator
(C03). Every model forbids unknown keys, so that a typo cannot silently fall
back to a default. Loading errors name the file and the field.
"""

from datetime import date, time
from enum import StrEnum
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

PositiveFloat = Annotated[float, Field(gt=0, allow_inf_nan=False)]
NonNegativeFloat = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Probability = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


def _quoted_time(value):
    # YAML 1.1 reads an unquoted 14:00 as the base-60 integer 840.
    if isinstance(value, int | float):
        raise ValueError('heure à écrire entre guillemets, par exemple "06:00"')
    return value


ClockTime = Annotated[time, BeforeValidator(_quoted_time)]


class ConfigError(ValueError):
    """Invalid configuration file; the message names the file and the field."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------- scenario


class Machine(Strict):
    machine_id: str = Field(min_length=1)
    program_id: str = Field(min_length=1)
    spindle_speed_rpm: PositiveFloat
    feed_mm_rev: PositiveFloat
    cycle_time_s: PositiveFloat


class Shift(Strict):
    name: str
    start: ClockTime
    end: ClockTime

    @model_validator(mode="after")
    def _ordered(self):
        if self.end <= self.start:
            raise ValueError("end doit suivre start (équipes de nuit non gérées)")
        return self


class Pause(Strict):
    start: ClockTime
    end: ClockTime

    @model_validator(mode="after")
    def _ordered(self):
        if self.end <= self.start:
            raise ValueError("end doit suivre start")
        return self


class Calendar(Strict):
    timezone: str = "Europe/Paris"
    start_date: date
    days: int = Field(gt=0)
    working_weekdays: list[Annotated[int, Field(ge=0, le=6)]] = Field(
        default=[0, 1, 2, 3, 4], min_length=1
    )
    shifts: list[Shift] = Field(min_length=1)
    pauses: list[Pause] = []

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"fuseau inconnu {value!r}") from None
        return value


class QualitySpec(Strict):
    bore_tolerance_um: PositiveFloat  # conforming if |bore_dev_um| <= tolerance
    roundness_max_um: PositiveFloat
    ra_max_um: PositiveFloat


class WearParams(Strict):
    rate_mm_per_cycle: PositiveFloat
    rate_cv: NonNegativeFloat
    hardness_sensitivity: NonNegativeFloat
    bore_um_per_mm: float = Field(allow_inf_nan=False)
    vb_limit_mm: PositiveFloat


class ThermalParams(Strict):
    amplitude_um: float = Field(allow_inf_nan=False)
    warmup_tau_min: PositiveFloat
    cooldown_tau_min: PositiveFloat


class MaterialParams(Strict):
    hrc_mean: Annotated[float, Field(ge=20, le=75)]
    hrc_sd: NonNegativeFloat
    cert_noise_sd: NonNegativeFloat
    lot_size_parts: int = Field(gt=0)


class InsertChangeParams(Strict):
    position_sd_um: NonNegativeFloat


class ChatterParams(Strict):
    vb_threshold_mm: PositiveFloat
    hrc_threshold: Annotated[float, Field(ge=20, le=75)]
    frequency_hz: PositiveFloat
    roundness_gain_um: NonNegativeFloat


class ChippingParams(Strict):
    probability_per_cycle: Probability
    wear_jump_mm: NonNegativeFloat


class SensorParams(Strict):
    power_rate_hz: PositiveFloat = 250
    vibration_rate_hz: PositiveFloat = 1000
    dropout_probability: Probability
    frozen_probability: Probability
    spike_probability: Probability


class OperatorParams(Strict):
    """Current practice: offset correction from the last measured parts."""

    window_parts: int = Field(gt=0)
    correction_threshold_um: PositiveFloat
    tool_life_parts: int = Field(gt=0)


class Physics(Strict):
    wear: WearParams
    thermal: ThermalParams
    material: MaterialParams
    insert_change: InsertChangeParams
    chatter: ChatterParams
    chipping: ChippingParams
    sensors: SensorParams
    operator: OperatorParams


class FaultType(StrEnum):
    HARDNESS_SHIFT = "hardness_shift"
    ACCELERATED_WEAR = "accelerated_wear"
    THERMAL_DRIFT = "thermal_drift"
    CHATTER = "chatter"
    CHIPPING = "chipping"
    SENSOR_DROPOUT = "sensor_dropout"
    SENSOR_FROZEN = "sensor_frozen"
    SENSOR_SPIKES = "sensor_spikes"


class InjectedFault(Strict):
    type: FaultType
    machine_id: str
    start_day: int = Field(ge=0)
    end_day: int | None = None  # exclusive; None = until the end
    intensity: PositiveFloat

    @model_validator(mode="after")
    def _ordered(self):
        if self.end_day is not None and self.end_day <= self.start_day:
            raise ValueError("end_day doit être > start_day")
        return self


class Control(Strict):
    station_id: str = Field(min_length=1)
    sample_every_n: int = Field(default=10, gt=0)
    delay_min_mean: NonNegativeFloat
    delay_min_sd: NonNegativeFloat
    gauge_noise_um: NonNegativeFloat


class Splits(Strict):
    """Consecutive day blocks, in this order: train, validation, calibration, test."""

    train_days: int = Field(gt=0)
    validation_days: int = Field(gt=0)
    calibration_days: int = Field(gt=0)
    test_days: int = Field(gt=0)

    @property
    def total(self) -> int:
        return self.train_days + self.validation_days + self.calibration_days + self.test_days


class Scenario(Strict):
    name: str = Field(min_length=1)
    seed: int
    calendar: Calendar
    machines: list[Machine] = Field(min_length=1)
    quality: QualitySpec
    physics: Physics
    faults: list[InjectedFault] = []
    control: Control
    splits: Splits

    @model_validator(mode="after")
    def _consistent(self):
        ids = [m.machine_id for m in self.machines]
        if len(set(ids)) != len(ids):
            raise ValueError(f"machine_id en double : {ids}")
        for fault in self.faults:
            if fault.machine_id not in ids:
                raise ValueError(f"faults : machine inconnue {fault.machine_id!r}")
            if fault.start_day >= self.calendar.days:
                raise ValueError(f"faults : start_day {fault.start_day} ≥ days")
        if self.splits.total != self.calendar.days:
            raise ValueError(
                f"splits : {self.splits.total} jours au total, calendar.days = {self.calendar.days}"
            )
        return self


# ---------------------------------------------------------------- costs


class Costs(Strict):
    """Hypothetical decision costs; no figure here comes from a real plant."""

    label: str
    currency: str = "EUR"
    escaped_nonconforming: NonNegativeFloat  # non-conforming part delivered
    scrap: NonNegativeFloat
    inspection: NonNegativeFloat
    tool_change: NonNegativeFloat
    stop_per_min: NonNegativeFloat
    offset_correction: NonNegativeFloat

    @field_validator("label")
    @classmethod
    def _hypothetical(cls, value: str) -> str:
        if "hypoth" not in value.lower():
            raise ValueError("le libellé doit indiquer que les coûts sont hypothétiques")
        return value


# ---------------------------------------------------------------- loading


def _load(model: type[BaseModel], path: str | Path):
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise ConfigError(f"{path}: lecture impossible : {error}") from error
    try:
        return model.model_validate(data)
    except ValidationError as error:
        problems = [
            f"{'.'.join(str(part) for part in item['loc']) or '<racine>'}: {item['msg']}"
            for item in error.errors()
        ]
        raise ConfigError(f"{path}: " + " ; ".join(problems)) from error


def load_scenario(path: str | Path) -> Scenario:
    return _load(Scenario, path)


def load_costs(path: str | Path) -> Costs:
    return _load(Costs, path)
