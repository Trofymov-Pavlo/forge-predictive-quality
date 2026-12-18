"""Public HTTP inputs. Nullable fields must be explicit, including absent sensors."""

from datetime import timedelta
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictFloat,
    model_validator,
)

from forge.sim.physics import POWER_FULL_SCALE_W, VIB_FULL_SCALE_G


def utc(value):
    if value.utcoffset() != timedelta(0):
        raise ValueError("horodatage UTC requis")
    return value


def iso_datetime(value):
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("horodatage ISO 8601 requis")
    return value


Timestamp = Annotated[AwareDatetime, BeforeValidator(iso_datetime), AfterValidator(utc)]
Identifier = Annotated[str, Field(strict=True, min_length=1, max_length=128, pattern=r"^\S+$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Signals(Input):
    spindle_power_w: (
        list[Annotated[StrictFloat, Field(ge=-POWER_FULL_SCALE_W, le=POWER_FULL_SCALE_W)]] | None
    ) = Field(default=None, min_length=4, max_length=4096)
    vib_accel_g: (
        list[Annotated[StrictFloat, Field(ge=-VIB_FULL_SCALE_G, le=VIB_FULL_SCALE_G)]] | None
    ) = Field(default=None, min_length=4, max_length=4096)


class Cycle(Input):
    cycle_id: Identifier
    machine_id: Identifier
    part_id: Identifier
    program_id: Identifier
    tool_id: Identifier
    material_lot: Identifier
    material_hrc_cert: StrictFloat = Field(ge=20, le=75)
    start_ts: Timestamp
    end_ts: Timestamp
    setpoint_offset_um: StrictFloat = Field(ge=-500, le=500)
    spindle_speed_rpm: StrictFloat = Field(ge=0, le=100000)
    feed_mm_rev: StrictFloat = Field(ge=0, le=100)
    cycle_time_s: StrictFloat = Field(gt=0, le=86400)
    coolant_temp_c: Annotated[StrictFloat, Field(ge=-20, le=100)] | None
    ambient_temp_c: Annotated[StrictFloat, Field(ge=-20, le=60)] | None
    signal_status: Literal["ok", "missing", "degraded"]
    signals: Signals | None

    @model_validator(mode="after")
    def check_cycle(self):
        if self.end_ts < self.start_ts:
            raise ValueError("end_ts antérieur à start_ts")
        if (
            not self.signals
            or self.signals.spindle_power_w is None
            or self.signals.vib_accel_g is None
        ):
            self.signal_status = "missing"
        return self


class Measurement(Input):
    measurement_id: Identifier
    cycle_id: Identifier
    part_id: Identifier
    station_id: Identifier
    measured_ts: Timestamp
    bore_dev_um: StrictFloat = Field(ge=-1000, le=1000)
    roundness_um: Annotated[StrictFloat, Field(ge=0, le=1000)] | None
    ra_um: Annotated[StrictFloat, Field(ge=0, le=100)] | None
    gauge_status: Literal["ok", "rejected"]


class Event(Input):
    event_id: Identifier
    machine_id: Identifier
    ts: Timestamp
    event_type: Literal[
        "tool_change", "offset_correction", "warmup_start", "stop", "restart", "alarm"
    ]
    tool_id: Identifier | None
    value: StrictFloat | None
    source: Literal["operator", "automatic", "policy"]

    @model_validator(mode="after")
    def check_offset(self):
        if self.event_type == "offset_correction" and (
            self.value is None or abs(self.value) > 1000
        ):
            raise ValueError("correction d'offset hors limites ou absente")
        return self


class Acknowledgement(Input):
    accepted: bool = Field(strict=True)
    operator: Identifier
