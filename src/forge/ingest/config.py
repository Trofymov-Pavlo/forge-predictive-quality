"""Ingestion mapping (``configs/ingest/machines.yaml``), validated by Pydantic."""

from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from forge.config import ConfigError

DEFAULT_MAPPING = Path("configs/ingest/machines.yaml")

CYCLE_FIELDS = (
    "cycle_no",
    "part_id",
    "tool_id",
    "program_id",
    "material_lot",
    "material_hrc_cert",
    "start_ts",
    "end_ts",
    "setpoint_offset_um",
    "spindle_speed_rpm",
    "feed_mm_rev",
    "cycle_time_s",
    "coolant_temp_c",
    "ambient_temp_c",
)
REQUIRED_FIELDS = set(CYCLE_FIELDS) - {"coolant_temp_c", "ambient_temp_c"}

# Unit of the raw column -> exact decimal factor to the contract unit.
UNIT_FACTORS = {
    "setpoint_offset_um": {"mm": Decimal(1000), "um": Decimal(1)},
    "cycle_time_s": {"ms": Decimal("0.001"), "s": Decimal(1)},
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TimeKind(StrEnum):
    LOCAL = "local"  # naive wall-clock time in the site timezone
    OFFSET = "offset"  # ISO 8601 with UTC offset


class TimeSpec(Strict):
    kind: TimeKind
    format: str = Field(min_length=2)


class MachineMapping(Strict):
    file: str
    sep: str = Field(min_length=1, max_length=1)
    decimal: str = Field(pattern=r"^[.,]$")
    time: TimeSpec
    columns: dict[str, str | None]
    units: dict[str, str] = {}

    @field_validator("columns")
    @classmethod
    def _complete(cls, value):
        unknown = set(value) - set(CYCLE_FIELDS)
        missing = set(CYCLE_FIELDS) - set(value)
        if unknown or missing:
            raise ValueError(f"champs inconnus {sorted(unknown)}, manquants {sorted(missing)}")
        absent = sorted(f for f in REQUIRED_FIELDS if value[f] is None)
        if absent:
            raise ValueError(f"champs obligatoires sans colonne : {absent}")
        return value

    @field_validator("units")
    @classmethod
    def _known_units(cls, value):
        for field, unit in value.items():
            if unit not in UNIT_FACTORS.get(field, {}):
                raise ValueError(f"unité {unit!r} non gérée pour {field}")
        return value


class IngestMapping(Strict):
    timezone: str
    station_file: str
    mes_file: str
    machines: dict[str, MachineMapping] = Field(min_length=1)

    @field_validator("timezone")
    @classmethod
    def _zone(cls, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"fuseau inconnu {value!r}") from None
        return value


def load_mapping(path: str | Path = DEFAULT_MAPPING) -> IngestMapping:
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return IngestMapping.model_validate(data)
    except (OSError, yaml.YAMLError) as error:
        raise ConfigError(f"{path}: lecture impossible : {error}") from error
    except ValidationError as error:
        problems = [
            f"{'.'.join(str(p) for p in item['loc']) or '<racine>'}: {item['msg']}"
            for item in error.errors()
        ]
        raise ConfigError(f"{path}: " + " ; ".join(problems)) from error
