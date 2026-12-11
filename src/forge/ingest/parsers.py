"""Parsers of the raw shop-floor exports: machine CSVs, inspection station, MES.

Each parser returns clean rows plus a ``Tally`` of what it read, kept, removed
as exact duplicates and rejected (with a reason code). Nothing is repaired: a
row that cannot be read is rejected, an absent value stays null.
"""

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from forge.ingest.config import UNIT_FACTORS, MachineMapping, TimeKind


class Reason:
    """Reject reason codes, documented in docs/INGESTION.md."""

    TRUNCATED_ROW = "truncated_row"  # fewer/more fields than the header
    UNPARSEABLE_ROW = "unparseable_row"  # a field cannot be read
    NONEXISTENT_LOCAL_TIME = "nonexistent_local_time"  # inside a spring-forward gap
    CONFLICTING_DUPLICATE = "conflicting_duplicate"  # same key, different content
    UNLINKED_SERIAL = "unlinked_serial"  # measured part with no known cycle
    UNKNOWN_STATUS = "unknown_status"
    UNPARSEABLE_LINE = "unparseable_line"  # invalid JSON
    UNKNOWN_EVENT_TYPE = "unknown_event_type"
    ORPHAN_SIGNAL = "orphan_signal"  # signal of a cycle absent from the machine log


@dataclass
class Tally:
    source: str
    read: int = 0
    kept: int = 0
    duplicates: int = 0
    rejected: Counter = field(default_factory=Counter)
    rejected_keys: dict = field(default_factory=dict)  # reason -> identifiers when known
    ambiguous_times: int = 0
    notes: dict = field(default_factory=dict)

    def reject(self, reason: str, key: str | None = None):
        self.rejected[reason] += 1
        if key is not None:
            self.rejected_keys.setdefault(reason, []).append(key)

    def as_dict(self) -> dict:
        return {
            "read": self.read,
            "kept": self.kept,
            "duplicates_removed": self.duplicates,
            "rejected": dict(sorted(self.rejected.items())),
            "ambiguous_local_times": self.ambiguous_times,
            **self.notes,
        }


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def _decimal(text: str, decimal: str) -> Decimal:
    if decimal == ",":
        text = text.replace(",", ".")
    try:
        return Decimal(text)
    except InvalidOperation:
        raise ValueError(f"nombre illisible {text!r}") from None


# ------------------------------------------------------------------ clock


def localize_in_sequence(naive: list[datetime], zone: ZoneInfo) -> list[datetime | None]:
    """Naive local times, in production order -> UTC; ``None`` for a nonexistent time.

    In the repeated hour of the autumn change, a wall-clock time has two UTC
    instants. The machine counter orders the cycles, so the earliest instant
    that does not go back in time is chosen: first occurrence (summer time)
    while the sequence allows it, second occurrence after.
    """
    result: list[datetime | None] = []
    previous: datetime | None = None
    for moment in naive:
        if not _exists(moment, zone):  # spring-forward gap: this wall-clock time never existed
            result.append(None)
            continue
        first = moment.replace(tzinfo=zone, fold=0).astimezone(UTC)
        second = moment.replace(tzinfo=zone, fold=1).astimezone(UTC)
        low, high = sorted((first, second))
        chosen = low if previous is None or low >= previous else high
        result.append(chosen)
        previous = chosen
    return result


def _exists(moment: datetime, zone: ZoneInfo) -> bool:
    utc = moment.replace(tzinfo=zone).astimezone(UTC)
    return utc.astimezone(zone).replace(tzinfo=None) == moment


def is_ambiguous(moment: datetime, zone: ZoneInfo) -> bool:
    """True in the repeated autumn hour (two valid UTC instants)."""
    return _exists(moment, zone) and (
        moment.replace(tzinfo=zone, fold=0).utcoffset()
        != moment.replace(tzinfo=zone, fold=1).utcoffset()
    )


# ------------------------------------------------------------------ machines


def parse_machine_csv(path: Path, machine_id: str, mapping: MachineMapping, zone: ZoneInfo):
    """One machine log -> rows of ``cycles`` (without ``signal_status``) and a tally."""
    tally = Tally(f"machine:{machine_id}")
    lines = _lines(path)
    header = lines[0].split(mapping.sep)
    columns = mapping.columns
    wanted = {f: c for f, c in columns.items() if c is not None}
    missing = [c for c in wanted.values() if c not in header]
    if missing:
        raise ValueError(f"{path}: colonnes absentes de l'en-tête : {missing}")
    position = {c: header.index(c) for c in wanted.values()}
    seen: set[str] = set()
    records: list[dict] = []
    for line in lines[1:]:
        if not line:
            continue
        tally.read += 1
        if line in seen:
            tally.duplicates += 1
            continue
        seen.add(line)
        fields = line.split(mapping.sep)
        if len(fields) != len(header):
            tally.reject(Reason.TRUNCATED_ROW)
            continue
        try:
            records.append(_machine_record(fields, position, wanted, mapping))
        except ValueError:
            tally.reject(Reason.UNPARSEABLE_ROW)
    records.sort(key=lambda r: r["cycle_no"])

    # Same counter twice with different content: keep the first, reject the others.
    unique, by_no = [], {}
    for record in records:
        if record["cycle_no"] in by_no:
            tally.reject(Reason.CONFLICTING_DUPLICATE, f"{machine_id}-{record['cycle_no']:07d}")
            continue
        by_no[record["cycle_no"]] = record
        unique.append(record)

    if mapping.time.kind == TimeKind.LOCAL:
        sequence = [t for r in unique for t in (r["start_ts"], r["end_ts"])]
        tally.ambiguous_times = sum(is_ambiguous(t, zone) for t in sequence)
        converted = localize_in_sequence(sequence, zone)
        for i, record in enumerate(unique):
            record["start_ts"], record["end_ts"] = converted[2 * i], converted[2 * i + 1]
    rows = []
    for record in unique:
        cycle_id = f"{machine_id}-{record.pop('cycle_no'):07d}"
        if record["start_ts"] is None or record["end_ts"] is None:
            tally.reject(Reason.NONEXISTENT_LOCAL_TIME, cycle_id)
            continue
        rows.append({"cycle_id": cycle_id, "machine_id": machine_id, **record})
    tally.kept = len(rows)
    frame = pd.DataFrame(rows)
    if not frame.empty:
        for column in ("start_ts", "end_ts"):
            frame[column] = pd.to_datetime(frame[column], utc=True).astype("datetime64[us, UTC]")
        for column in ("coolant_temp_c", "ambient_temp_c"):
            frame[column] = frame[column].astype("float64")
    return frame, tally


def _machine_record(fields, position, wanted, mapping: MachineMapping) -> dict:
    record: dict = {"coolant_temp_c": None, "ambient_temp_c": None}
    for name, column in wanted.items():
        text = fields[position[column]].strip()
        if name == "cycle_no":
            record[name] = int(text)
        elif name in ("part_id", "tool_id", "program_id", "material_lot"):
            if not text:
                raise ValueError(f"{name} vide")
            record[name] = text
        elif name in ("start_ts", "end_ts"):
            record[name] = datetime.strptime(text, mapping.time.format)
            if mapping.time.kind == TimeKind.OFFSET:
                record[name] = record[name].astimezone(UTC)
        elif not text:
            if name not in ("coolant_temp_c", "ambient_temp_c"):
                raise ValueError(f"{name} vide")
            record[name] = None
        else:
            value = _decimal(text, mapping.decimal)
            unit = mapping.units.get(name)
            if unit is not None:
                value = value * UNIT_FACTORS[name][unit]
            record[name] = float(value)
    return record


# ------------------------------------------------------------------ station

STATION_COLUMNS = (
    "serial",
    "measure_time_utc",
    "meas_no",
    "station",
    "bore_dev_um",
    "roundness_um",
    "ra_um",
    "status",
)
GAUGE_STATUS = {"OK": "ok", "REJ": "rejected"}


def parse_station_csv(path: Path, cycle_of_part: dict[str, str]):
    """Inspection station export (keyed by serial) -> ``measurements`` rows."""
    tally = Tally("station")
    lines = _lines(path)
    header = lines[0].split(",")
    if tuple(header) != STATION_COLUMNS:
        raise ValueError(f"{path}: en-tête inattendu {header}")
    seen: set[str] = set()
    rows, ids = [], set()
    for line in lines[1:]:
        if not line:
            continue
        tally.read += 1
        if line in seen:
            tally.duplicates += 1
            continue
        seen.add(line)
        fields = line.split(",")
        if len(fields) != len(STATION_COLUMNS):
            tally.reject(Reason.TRUNCATED_ROW)
            continue
        record = dict(zip(STATION_COLUMNS, fields, strict=True))
        if record["status"] not in GAUGE_STATUS:
            tally.reject(Reason.UNKNOWN_STATUS, record["meas_no"])
            continue
        try:
            row = {
                "measurement_id": record["meas_no"],
                "part_id": record["serial"],
                "station_id": record["station"],
                "measured_ts": datetime.strptime(
                    record["measure_time_utc"], "%Y-%m-%dT%H:%M:%S.%fZ"
                ).replace(tzinfo=UTC),
                "bore_dev_um": float(record["bore_dev_um"]),
                "roundness_um": float(record["roundness_um"]) if record["roundness_um"] else None,
                "ra_um": float(record["ra_um"]) if record["ra_um"] else None,
                "gauge_status": GAUGE_STATUS[record["status"]],
            }
        except ValueError:
            tally.reject(Reason.UNPARSEABLE_ROW, record["meas_no"])
            continue
        if row["measurement_id"] in ids:
            tally.reject(Reason.CONFLICTING_DUPLICATE, row["measurement_id"])
            continue
        cycle_id = cycle_of_part.get(row["part_id"])
        if cycle_id is None:
            tally.reject(Reason.UNLINKED_SERIAL, row["part_id"])
            continue
        ids.add(row["measurement_id"])
        rows.append({**row, "cycle_id": cycle_id})
    tally.kept = len(rows)
    frame = pd.DataFrame(rows)
    if not frame.empty:
        frame["measured_ts"] = pd.to_datetime(frame["measured_ts"], utc=True).astype(
            "datetime64[us, UTC]"
        )
        frame["roundness_um"] = frame["roundness_um"].astype("float64")
        frame["ra_um"] = frame["ra_um"].astype("float64")
    return frame, tally


# ------------------------------------------------------------------ MES

MES_TYPES = {
    "TOOL_CHANGE": "tool_change",
    "OFFSET_CORR": "offset_correction",
    "WARMUP": "warmup_start",
    "STOP": "stop",
    "RESTART": "restart",
    "ALARM": "alarm",
}


def parse_mes_jsonl(path: Path):
    """MES events (JSON Lines, UTC) -> ``events`` rows."""
    tally = Tally("mes")
    seen: set[str] = set()
    rows, ids = [], set()
    for line in _lines(path):
        if not line:
            continue
        tally.read += 1
        if line in seen:
            tally.duplicates += 1
            continue
        seen.add(line)
        try:
            record = json.loads(line)
            event_type = MES_TYPES.get(record["type"])
            if event_type is None:
                tally.reject(Reason.UNKNOWN_EVENT_TYPE, str(record.get("id")))
                continue
            row = {
                "event_id": str(record["id"]),
                "machine_id": str(record["machine"]),
                "ts": datetime.strptime(record["utc"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC),
                "event_type": event_type,
                "tool_id": record.get("tool"),
                "value": None if record.get("value") is None else float(record["value"]),
                "source": str(record["origin"]),
            }
        except (ValueError, KeyError, TypeError):
            tally.reject(Reason.UNPARSEABLE_LINE)
            continue
        if row["event_id"] in ids:
            tally.reject(Reason.CONFLICTING_DUPLICATE, row["event_id"])
            continue
        ids.add(row["event_id"])
        rows.append(row)
    tally.kept = len(rows)
    frame = pd.DataFrame(rows)
    if not frame.empty:
        frame["ts"] = pd.to_datetime(frame["ts"], utc=True).astype("datetime64[us, UTC]")
        frame["value"] = frame["value"].astype("float64")
    return frame, tally
