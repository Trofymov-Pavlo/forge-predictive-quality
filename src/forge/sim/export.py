"""``generate(scenario, out_dir)``: run a scenario and write its four outputs.

* ``reference/``: clean contract tables (C02), the oracle for ingestion tests;
* ``truth/``: hidden ground truth, evaluation only;
* ``raw/``: what the shop floor would export, heterogeneous on purpose, with
  duplicates, truncated lines and holes injected **and listed** in the manifest;
* ``manifest.json``: seed, configuration hash, simulator version, split bounds,
  drift start dates, injected fault counts, fingerprints, sizes and timings.

The raw formats are documented in docs/SIMULATOR.md (C04 parses them).
"""

import hashlib
import io
import json
import time
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from forge.config import Scenario
from forge.contracts import Source, fingerprint, validate_table, write_table
from forge.contracts.report import current_git_commit
from forge.sim import physics
from forge.sim.line import SIM_VERSION, RunResult, run, split_bounds, to_timestamp

DUPLICATE_ROW_PROBABILITY = 0.002
TRUNCATED_ROW_PROBABILITY = 0.001
DUPLICATE_EVENT_PROBABILITY = 0.005
HOLE_EVERY_WORKING_DAYS = 5
HOLE_ROWS = (5, 20)
RAW_STREAM = 10_000  # SeedSequence([seed, RAW_STREAM]): export corruption only

# One export dialect per machine position (cycled when there are more machines).
DIALECTS = (
    {
        "name": "csv-en",
        "sep": ",",
        "decimal": ".",
        "time": "naive-local-iso",
        "columns": {
            "cycle_no": "cycle_no",
            "part_id": "serial",
            "tool_id": "tool",
            "program_id": "program",
            "material_lot": "lot",
            "material_hrc_cert": "hrc_cert",
            "start_ts": "start_local",
            "end_ts": "end_local",
            "setpoint_offset_um": "offset_um",
            "spindle_speed_rpm": "speed_rpm",
            "feed_mm_rev": "feed_mm_rev",
            "cycle_time_s": "cycle_s",
            "coolant_temp_c": "coolant_c",
            "ambient_temp_c": "ambient_c",
        },
        "power_unit": "W",
    },
    {
        "name": "csv-fr",
        "sep": ";",
        "decimal": ",",
        "time": "naive-local-fr",
        "columns": {
            "cycle_no": "N_cycle",
            "part_id": "N_serie",
            "tool_id": "Plaquette",
            "program_id": "Programme",
            "material_lot": "Lot_matiere",
            "material_hrc_cert": "Durete_cert_HRC",
            "start_ts": "Debut",
            "end_ts": "Fin",
            "setpoint_offset_um": "Correcteur_um",
            "spindle_speed_rpm": "Vitesse_tr_min",
            "feed_mm_rev": "Avance_mm_tr",
            "cycle_time_s": "Duree_s",
            "coolant_temp_c": "T_liquide_C",
            "ambient_temp_c": "T_ambiante_C",
        },
        "power_unit": "W",
    },
    {
        "name": "csv-iso-offset",
        "sep": ",",
        "decimal": ".",
        "time": "local-iso-offset",
        "columns": {
            "cycle_no": "CycleNo",
            "part_id": "PartSN",
            "tool_id": "ToolID",
            "program_id": "Prog",
            "material_lot": "Lot",
            "material_hrc_cert": "HRC",
            "start_ts": "StartTime",
            "end_ts": "EndTime",
            "setpoint_offset_um": "Offset_mm",  # mm, not µm
            "spindle_speed_rpm": "RPM",
            "feed_mm_rev": "Feed",
            "cycle_time_s": "Duration_ms",  # ms, not s
            "coolant_temp_c": "CoolantTemp",
            "ambient_temp_c": None,  # no ambient sensor on this machine
        },
        "power_unit": "kW",
    },
)

RAW_CHANNELS = {"spindle_power_w": "spindle_power", "vib_accel_g": "vibration"}
FULL_SCALE = {
    "spindle_power_w": physics.POWER_FULL_SCALE_W,
    "vib_accel_g": physics.VIB_FULL_SCALE_G,
}
MES_TYPES = {
    "tool_change": "TOOL_CHANGE",
    "offset_correction": "OFFSET_CORR",
    "warmup_start": "WARMUP",
    "stop": "STOP",
    "restart": "RESTART",
    "alarm": "ALARM",
}
GAUGE_STATUS = {"ok": "OK", "rejected": "REJ"}


def dialect_for(machine_index: int) -> dict:
    return DIALECTS[machine_index % len(DIALECTS)]


# ------------------------------------------------------------------ helpers


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file()) if path.exists() else 0


def config_sha256(scenario: Scenario) -> str:
    canonical = json.dumps(scenario.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _number(value: float, decimal: str) -> str:
    text = repr(float(value))
    if text.endswith(".0"):
        text = text[:-2]
    return text.replace(".", decimal)


def _time(ts: pd.Timestamp, style: str, zone: ZoneInfo) -> str:
    local = ts.tz_convert(zone)
    ms = f"{local.microsecond // 1000:03d}"
    if style == "naive-local-iso":
        return local.strftime("%Y-%m-%d %H:%M:%S.") + ms
    if style == "naive-local-fr":
        return local.strftime("%d/%m/%Y %H:%M:%S,") + ms
    offset = local.strftime("%z")
    return local.strftime("%Y-%m-%dT%H:%M:%S.") + ms + offset[:3] + ":" + offset[3:]


def _utc_text(ts: pd.Timestamp) -> str:
    return ts.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%S.") + f"{ts.microsecond // 1000:03d}Z"


def _write_npz(path: Path, arrays: dict[str, np.ndarray]):
    """Deterministic .npz: fixed zip timestamps, so identical data -> identical bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, array in arrays.items():
            buffer = io.BytesIO()
            np.lib.format.write_array(buffer, np.asanyarray(array), allow_pickle=False)
            info = zipfile.ZipInfo(f"{name}.npy", date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, buffer.getvalue())


# ------------------------------------------------------------------ tables


def build_tables(result: RunResult) -> dict[str, pd.DataFrame]:
    outputs = result.outputs
    cycles = pd.DataFrame([o.cycle for o in outputs])
    truth = pd.DataFrame([o.truth for o in outputs])
    events = [e for o in outputs for e in o.events] + result.late_events
    measurements = [m for o in outputs for m in o.measurements] + result.late_measurements
    signal_rows = [
        {
            "cycle_id": o.cycle["cycle_id"],
            "channel": channel,
            "sample_rate_hz": rate,
            "values": o.signals[channel],
        }
        for o in outputs
        for channel, rate in (
            ("spindle_power_w", result.simulator.physics.sensors.power_rate_hz),
            ("vib_accel_g", result.simulator.physics.sensors.vibration_rate_hz),
        )
        if channel in o.signals
    ]
    events_frame = pd.DataFrame(events).sort_values(["ts", "event_id"], kind="stable")
    events_frame["value"] = events_frame["value"].astype("float64")
    measurements_frame = pd.DataFrame(measurements).sort_values(
        ["measured_ts", "measurement_id"], kind="stable"
    )
    measurements_frame["ra_um"] = measurements_frame["ra_um"].astype("float64")
    cycles["ambient_temp_c"] = cycles["ambient_temp_c"].astype("float64")
    return {
        "cycles": cycles,
        "signals": pd.DataFrame(signal_rows),
        "measurements": measurements_frame,
        "events": events_frame,
        "truth": truth,
    }


def _write_reference(tables, scenario: Scenario, out: Path) -> dict[str, str]:
    zone = ZoneInfo(scenario.calendar.timezone)
    reference = out / "reference"
    prints = {}
    for name in ("cycles", "measurements", "events"):
        frame = validate_table(name, tables[name])
        write_table(name, frame, reference / f"{name}.parquet")
        prints[name] = fingerprint(frame, name)
    signals = validate_table("signals", tables["signals"])
    prints["signals"] = fingerprint(signals, "signals")
    cycles = tables["cycles"].set_index("cycle_id")
    keys = (
        signals["cycle_id"].map(cycles["machine_id"]),
        signals["cycle_id"].map(cycles["start_ts"].dt.tz_convert(zone).dt.strftime("%Y-%m-%d")),
    )
    for (machine, day), part in signals.groupby(list(keys), sort=True):
        path = reference / "signals" / f"machine_id={machine}" / f"date={day}" / "part-0.parquet"
        write_table("signals", part, path)
    truth = validate_table("truth", tables["truth"])
    write_table("truth", truth, out / "truth" / "truth.parquet")
    prints["truth"] = fingerprint(truth, "truth")
    return prints


# ------------------------------------------------------------------ raw exports


def _write_raw(tables, result: RunResult, scenario: Scenario, out: Path) -> dict:
    zone = ZoneInfo(scenario.calendar.timezone)
    rng = np.random.default_rng(np.random.SeedSequence([result.simulator.seed, RAW_STREAM]))
    raw = out / "raw"
    defects: dict = {"machines": {}}
    cycles = tables["cycles"]
    working_days = len({w.local_date for w in result.simulator.windows})

    for index, machine in enumerate(scenario.machines):
        dialect = dialect_for(index)
        names, sep, decimal = dialect["columns"], dialect["sep"], dialect["decimal"]
        own = cycles[cycles["machine_id"] == machine.machine_id]
        header = [names[k] for k in names if names[k] is not None]
        lines, ids = [], []
        for row in own.itertuples(index=False):
            values = []
            for key, column in names.items():
                if column is None:
                    continue
                if key == "cycle_no":
                    values.append(str(int(row.cycle_id.split("-")[1])))
                elif key in ("start_ts", "end_ts"):
                    values.append(_time(getattr(row, key), dialect["time"], zone))
                elif key == "setpoint_offset_um" and column.endswith("_mm"):
                    values.append(f"{row.setpoint_offset_um / 1000:.4f}")
                elif key == "cycle_time_s" and column.endswith("_ms"):
                    values.append(str(int(round(row.cycle_time_s * 1000))))
                elif key in ("part_id", "tool_id", "program_id", "material_lot"):
                    values.append(getattr(row, key))
                else:
                    value = getattr(row, key)
                    values.append("" if pd.isna(value) else _number(value, decimal))
            lines.append(sep.join(values))
            ids.append(row.cycle_id)

        # Holes: logger outages, whole blocks of rows lost.
        lost = np.zeros(len(lines), dtype=bool)
        holes = max(1, working_days // HOLE_EVERY_WORKING_DAYS)
        for _ in range(holes):
            length = int(rng.integers(HOLE_ROWS[0], HOLE_ROWS[1] + 1))
            if len(lines) > length:
                first = int(rng.integers(0, len(lines) - length))
                lost[first : first + length] = True
        hole_ids = [ids[i] for i in np.flatnonzero(lost)]
        body, truncated_ids, duplicated = [], [], 0
        for i, line in enumerate(lines):
            if lost[i]:
                continue
            if rng.random() < TRUNCATED_ROW_PROBABILITY:
                cut = int(rng.integers(1, max(2, int(len(line) * 0.6))))
                body.append(line[:cut])
                truncated_ids.append(ids[i])
                continue
            body.append(line)
            if rng.random() < DUPLICATE_ROW_PROBABILITY:
                body.append(line)
                duplicated += 1
        path = raw / "machines" / f"{machine.machine_id}_cycles.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(sep.join(header) + "\n" + "\n".join(body) + "\n", encoding="utf-8")
        defects["machines"][machine.machine_id] = {
            "dialect": dialect["name"],
            "rows_written": len(body),
            "duplicated_rows": duplicated,
            "truncated_cycle_ids": truncated_ids,
            "hole_cycle_ids": hole_ids,
        }

    # Inspection station: one CSV indexed by part serial number, UTC times.
    measurements = tables["measurements"]
    station_lines, duplicated = [], 0
    for row in measurements.itertuples(index=False):
        line = ",".join(
            [
                row.part_id,
                _utc_text(row.measured_ts),
                row.measurement_id,
                row.station_id,
                _number(row.bore_dev_um, "."),
                _number(row.roundness_um, "."),
                "" if pd.isna(row.ra_um) else _number(row.ra_um, "."),
                GAUGE_STATUS[row.gauge_status],
            ]
        )
        station_lines.append(line)
        if rng.random() < DUPLICATE_ROW_PROBABILITY:
            station_lines.append(line)
            duplicated += 1
    station = raw / "station" / f"{scenario.control.station_id}_measurements.csv"
    station.parent.mkdir(parents=True, exist_ok=True)
    station.write_text(
        "serial,measure_time_utc,meas_no,station,bore_dev_um,roundness_um,ra_um,status\n"
        + "\n".join(station_lines)
        + "\n",
        encoding="utf-8",
    )
    defects["station"] = {"rows_written": len(station_lines), "duplicated_rows": duplicated}

    # MES events: JSON Lines, UTC.
    mes_lines, duplicated = [], 0
    for row in tables["events"].itertuples(index=False):
        record = {
            "id": row.event_id,
            "machine": row.machine_id,
            "utc": _utc_text(row.ts),
            "type": MES_TYPES[row.event_type],
            "tool": None if pd.isna(row.tool_id) else row.tool_id,
            "value": None if pd.isna(row.value) else float(row.value),
            "origin": row.source,
        }
        line = json.dumps(record, ensure_ascii=False, sort_keys=True)
        mes_lines.append(line)
        if rng.random() < DUPLICATE_EVENT_PROBABILITY:
            mes_lines.append(line)
            duplicated += 1
    mes = raw / "mes" / "events.jsonl"
    mes.parent.mkdir(parents=True, exist_ok=True)
    mes.write_text("\n".join(mes_lines) + "\n", encoding="utf-8")
    defects["mes"] = {"lines_written": len(mes_lines), "duplicated_lines": duplicated}

    # Signals: one .npz per machine and local production day, int16 counts.
    sensors = scenario.physics.sensors
    rates = {"spindle_power_w": sensors.power_rate_hz, "vib_accel_g": sensors.vibration_rate_hz}
    grouped: dict = defaultdict(list)
    for output in result.outputs:
        if not output.signals:
            continue
        day = output.cycle["start_ts"].tz_convert(zone).strftime("%Y-%m-%d")
        grouped[(output.machine_id, day)].append(output)
    index_of = {m.machine_id: i for i, m in enumerate(scenario.machines)}
    for (machine_id, day), outputs in sorted(grouped.items()):
        dialect = dialect_for(index_of[machine_id])
        header = {
            "format": "forge-sim-acquisition",
            "format_version": 1,
            "machine": machine_id,
            "local_date": day,
            "timezone": scenario.calendar.timezone,
            "window": "passe de finition seulement",
            "channels": {},
        }
        arrays = {"cycle_no": np.array([int(o.cycle["cycle_id"].split("-")[1]) for o in outputs])}
        for channel, raw_name in RAW_CHANNELS.items():
            step = FULL_SCALE[channel] / physics.ADC_MAX
            unit = "g"
            if channel == "spindle_power_w":
                unit = dialect["power_unit"]
                if unit == "kW":
                    step = step / 1000.0
            counts = [
                np.rint(
                    o.signals[channel].astype(np.float64) / (FULL_SCALE[channel] / physics.ADC_MAX)
                ).astype(np.int16)
                for o in outputs
            ]
            lengths = np.array([c.size for c in counts], dtype=np.int64)
            arrays[f"{raw_name}_counts"] = np.concatenate(counts)
            arrays[f"{raw_name}_offsets"] = np.concatenate([[0], np.cumsum(lengths)])
            header["channels"][raw_name] = {
                "unit": unit,
                "scale_per_count": step,
                "sample_rate_hz": rates[channel],
                "full_scale_counts": physics.ADC_MAX,
            }
        arrays = {"header": np.array(json.dumps(header, sort_keys=True)), **arrays}
        _write_npz(raw / "signals" / machine_id / f"{day}.npz", arrays)
    return defects


# ------------------------------------------------------------------ manifest


def _quality(tables, scenario: Scenario, simulator) -> dict:
    cycles, truth = tables["cycles"], tables["truth"]
    merged = cycles[["cycle_id", "machine_id", "end_ts"]].merge(truth, on="cycle_id")
    days = merged["end_ts"].map(lambda ts: simulator.local_day_index(int(ts.value // 1_000_000)))
    by_split = {}
    for name, bounds in split_bounds(scenario).items():
        mask = (days >= bounds["first_day"]) & (days < bounds["first_day"] + bounds["days"])
        part = merged[mask]
        by_split[name] = {
            "cycles": int(mask.sum()),
            "nonconforming_rate": float(1 - part["conforming"].mean()) if len(part) else None,
        }
    return {
        "label": "évaluation sur vérité simulée",
        "nonconforming_rate": float(1 - merged["conforming"].mean()),
        "by_machine": {
            m: float(1 - g["conforming"].mean()) for m, g in merged.groupby("machine_id")
        },
        "by_split": by_split,
        "measured_fraction": float(len(tables["measurements"]) / len(cycles)),
    }


def generate(scenario: Scenario, out_dir: str | Path, seed: int | None = None) -> dict:
    """Simulate ``scenario`` and write reference/, truth/, raw/ and manifest.json."""
    out = Path(out_dir)
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f"{out} n'est pas vide ; choisir un dossier neuf")
    started = time.perf_counter()
    result = run(scenario, seed=seed)
    simulated = time.perf_counter()
    tables = build_tables(result)
    prints = _write_reference(tables, scenario, out)
    written = time.perf_counter()
    defects = _write_raw(tables, result, scenario, out)
    finished = time.perf_counter()

    zone = ZoneInfo(scenario.calendar.timezone)
    simulator = result.simulator
    drifts = [
        {
            **fault.model_dump(mode="json"),
            "start_utc": pd.Timestamp(
                scenario.calendar.start_date + pd.Timedelta(days=fault.start_day), tz=zone
            )
            .tz_convert("UTC")
            .isoformat(),
        }
        for fault in scenario.faults
    ]
    raw_files = {
        str(path.relative_to(out)): _sha256(path)
        for path in sorted((out / "raw").rglob("*"))
        if path.is_file()
    }
    status = Counter(tables["cycles"]["signal_status"])
    manifest = {
        "source": Source.SIM.value,
        "scenario": scenario.name,
        "seed": simulator.seed,
        "simulator_version": SIM_VERSION,
        "git_commit": current_git_commit(),
        "config_sha256": config_sha256(scenario),
        "config": scenario.model_dump(mode="json"),
        "calendar": {
            "timezone": scenario.calendar.timezone,
            "first_cycle_utc": to_timestamp(
                int(tables["cycles"]["start_ts"].min().value // 1_000_000)
            ).isoformat(),
            "last_cycle_utc": to_timestamp(
                int(tables["cycles"]["end_ts"].max().value // 1_000_000)
            ).isoformat(),
            "working_days": sorted({w.local_date.isoformat() for w in simulator.windows}),
        },
        "splits": split_bounds(scenario),
        "drifts": drifts,
        "counts": {
            "cycles": len(tables["cycles"]),
            "cycles_by_machine": {
                m: int(n)
                for m, n in tables["cycles"]["machine_id"].value_counts().sort_index().items()
            },
            "signal_rows": len(tables["signals"]),
            "measurements": len(tables["measurements"]),
            "events": len(tables["events"]),
            "events_by_type": dict(sorted(Counter(tables["events"]["event_type"]).items())),
        },
        "injected": {
            "fault_cycles": dict(sorted(simulator.fault_cycles.items())),
            "signal_status": {k: int(v) for k, v in sorted(status.items())},
        },
        "quality": _quality(tables, scenario, simulator),
        "fingerprints": prints,
        "raw_files": raw_files,
        "raw_defects": defects,
        "sizes_bytes": {
            "raw": _size(out / "raw"),
            "reference": _size(out / "reference"),
            "truth": _size(out / "truth"),
        },
        "timings_s": {
            "simulate": round(simulated - started, 3),
            "reference_and_truth": round(written - simulated, 3),
            "raw": round(finished - written, 3),
            "total": round(finished - started, 3),
        },
    }
    manifest["sizes_bytes"]["total"] = sum(manifest["sizes_bytes"].values())
    (out / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return manifest
