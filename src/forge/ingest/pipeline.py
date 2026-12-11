"""``ingest(raw_dir, out_dir)``: raw exports -> curated tables + quality report.

Idempotent and incremental:

* ``cycles``, ``measurements`` and ``events`` are small: they are rebuilt from
  every raw file at each run, deterministically, so a rerun writes the same
  rows and a raw file that grew (a new day appended) adds only its new rows;
* ``signals`` are large: one acquisition file gives one partition
  (``signals/machine_id=<M>/date=<D>/``), rewritten only when the file's
  SHA-256 or the set of its cycles present in the machine log changes. The
  state lives in ``_state/signals.json``. A partition whose file disappeared is
  removed.

The ingestion never reads ``reference/`` or ``truth/``.
"""

import hashlib
import json
import shutil
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from forge.contracts import write_table
from forge.ingest.config import DEFAULT_MAPPING, load_mapping
from forge.ingest.parsers import (
    Reason,
    Tally,
    parse_machine_csv,
    parse_mes_jsonl,
    parse_station_csv,
)
from forge.ingest.quality import build_report, write_markdown
from forge.ingest.signals import read_acquisition, rows_frame

STATE_FILE = Path("_state/signals.json")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _empty_cycles() -> pd.DataFrame:
    return pd.DataFrame(columns=["cycle_id"])


def ingest(raw_dir: str | Path, out_dir: str | Path, mapping_path: str | Path = DEFAULT_MAPPING):
    raw, out = Path(raw_dir), Path(out_dir)
    if not raw.is_dir():
        raise FileNotFoundError(f"dossier brut introuvable : {raw}")
    started = time.perf_counter()
    mapping = load_mapping(mapping_path)
    zone = ZoneInfo(mapping.timezone)
    tallies: list[Tally] = []

    frames = []
    for machine_id, machine in sorted(mapping.machines.items()):
        path = raw / machine.file
        if not path.is_file():
            continue  # a machine without export yet: reported by its absence
        frame, tally = parse_machine_csv(path, machine_id, machine, zone)
        frames.append(frame)
        tallies.append(tally)
    cycles = (
        pd.concat([f for f in frames if not f.empty], ignore_index=True)
        if frames
        else _empty_cycles()
    )
    if cycles.empty:
        raise ValueError(f"{raw}: aucun cycle lisible")
    cycles = cycles.sort_values(["start_ts", "cycle_id"], kind="stable").reset_index(drop=True)
    known_cycles = set(cycles["cycle_id"])

    measurements, station_tally = parse_station_csv(
        raw / mapping.station_file, dict(zip(cycles["part_id"], cycles["cycle_id"], strict=True))
    )
    events, mes_tally = parse_mes_jsonl(raw / mapping.mes_file)
    tallies += [station_tally, mes_tally]

    signal_tally, status = _ingest_signals(raw, out, known_cycles)
    tallies.append(signal_tally)
    cycles["signal_status"] = cycles["cycle_id"].map(status).fillna("missing")

    write_table("cycles", cycles, out / "cycles.parquet")
    write_table(
        "measurements",
        measurements.sort_values(["measured_ts", "measurement_id"], kind="stable"),
        out / "measurements.parquet",
    )
    write_table(
        "events", events.sort_values(["ts", "event_id"], kind="stable"), out / "events.parquet"
    )
    elapsed = time.perf_counter() - started

    raw_files = {str(p.relative_to(raw)): _sha256(p) for p in sorted(raw.rglob("*")) if p.is_file()}
    report = build_report(
        raw_files=raw_files,
        mapping=mapping,
        tallies=tallies,
        cycles=cycles,
        measurements=measurements,
        events=events,
        zone=zone,
        elapsed_s=elapsed,
    )
    report.write(out / "data_quality.json")
    write_markdown(report, out / "data_quality.md")
    return report


def _ingest_signals(raw: Path, out: Path, known_cycles: set[str]):
    tally = Tally("signals")
    state_path = out / STATE_FILE
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
    new_state, status = {}, {}
    files = {"read": 0, "unchanged": 0}
    for path in sorted((raw / "signals").rglob("*.npz")):
        relative = str(path.relative_to(raw))
        digest = _sha256(path)
        previous = state.get(relative)
        if previous is not None and previous["sha256"] == digest:
            present = sorted(c for c in previous["cycles"] if c in known_cycles)
            cycles_sha = hashlib.sha256("\n".join(present).encode()).hexdigest()
            partition = out / previous["partition"]
            if previous["cycles_sha"] == cycles_sha and partition.is_file():
                files["unchanged"] += 1
                _account(tally, previous)
                status.update(previous["status"])
                new_state[relative] = previous
                continue
        files["read"] += 1
        acquisition = read_acquisition(path)
        kept_rows = [r for r in acquisition.rows if r["cycle_id"] in known_cycles]
        orphans = sorted({r["cycle_id"] for r in acquisition.rows} - known_cycles)
        present = sorted(c for c in acquisition.cycle_ids if c in known_cycles)
        partition = (
            Path("signals")
            / f"machine_id={acquisition.machine_id}"
            / f"date={acquisition.local_date}"
        )
        target = out / partition / "part-0.parquet"
        if kept_rows:
            write_table("signals", rows_frame(kept_rows), target)
        elif target.exists():
            target.unlink()
        entry = {
            "sha256": digest,
            "partition": str(partition / "part-0.parquet"),
            "cycles": acquisition.cycle_ids,
            "cycles_sha": hashlib.sha256("\n".join(present).encode()).hexdigest(),
            "rows_read": len(acquisition.rows),
            "rows_kept": len(kept_rows),
            "orphans": orphans,
            "status": {c: acquisition.status[c] for c in present},
        }
        _account(tally, entry)
        status.update(entry["status"])
        new_state[relative] = entry
    # Partitions whose acquisition file is gone.
    for relative, entry in state.items():
        if relative not in new_state:
            stale = out / entry["partition"]
            if stale.exists():
                stale.unlink()
    for directory in (
        sorted((out / "signals").glob("*/*"), reverse=True) if (out / "signals").exists() else []
    ):
        if directory.is_dir() and not any(directory.iterdir()):
            shutil.rmtree(directory)
    tally.notes["acquisition_files"] = files
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(new_state, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return tally, status


def _account(tally: Tally, entry: dict):
    tally.read += entry["rows_read"]
    tally.kept += entry["rows_kept"]
    for cycle_id in entry["orphans"]:  # one reject per cycle, all its channels dropped
        tally.reject(Reason.ORPHAN_SIGNAL, cycle_id)
