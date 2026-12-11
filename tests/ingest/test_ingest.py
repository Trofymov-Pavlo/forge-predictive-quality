"""Ingestion against the simulator's oracle: equality, counted rejects, idempotence."""

import json
import shutil
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from forge import cli
from forge.contracts import fingerprint, read_table
from forge.ingest.pipeline import ingest

ROOT = Path(__file__).resolve().parents[2]


MAPPING = ROOT / "configs/ingest/machines.yaml"
KW_TOLERANCE = 1e-6  # relative, float32 rounding of counts × (kW scale × 1000)


def _signals(directory):
    parts = sorted((directory / "signals").rglob("*.parquet"))
    return pd.concat([read_table("signals", p) for p in parts], ignore_index=True)


def _lost(manifest) -> set[str]:
    lost = set()
    for defects in manifest["raw_defects"]["machines"].values():
        lost |= set(defects["hole_cycle_ids"]) | set(defects["truncated_cycle_ids"])
    return lost


def _sorted(frame, key):
    return frame.sort_values(list(key)).reset_index(drop=True)


def test_curated_equals_reference_for_recoverable_rows(simulated, curated):
    sim_dir, manifest = simulated
    out, _ = curated
    lost = _lost(manifest)
    assert lost  # the scenario does inject unrecoverable rows

    reference = read_table("cycles", sim_dir / "reference/cycles.parquet")
    expected = reference[~reference["cycle_id"].isin(lost)]
    got = read_table("cycles", out / "cycles.parquet")
    pd.testing.assert_frame_equal(_sorted(got, ["cycle_id"]), _sorted(expected, ["cycle_id"]))
    assert set(got["signal_status"]) == {"ok", "degraded", "missing"}
    assert got.loc[got["machine_id"] == "M3", "ambient_temp_c"].isna().all()

    reference = read_table("measurements", sim_dir / "reference/measurements.parquet")
    expected = reference[~reference["cycle_id"].isin(lost)]
    got = read_table("measurements", out / "measurements.parquet")
    pd.testing.assert_frame_equal(
        _sorted(got, ["measurement_id"]), _sorted(expected, ["measurement_id"])
    )
    assert (got["gauge_status"] == "rejected").sum() == (
        expected["gauge_status"] == "rejected"
    ).sum()

    reference = read_table("events", sim_dir / "reference/events.parquet")
    got = read_table("events", out / "events.parquet")
    pd.testing.assert_frame_equal(_sorted(got, ["event_id"]), _sorted(reference, ["event_id"]))


def test_signals_equal_reference_exact_in_w_and_g_tolerance_for_kw(simulated, curated):
    sim_dir, manifest = simulated
    out, _ = curated
    reference = _signals(sim_dir / "reference")
    reference = reference[~reference["cycle_id"].isin(_lost(manifest))]
    got = _signals(out)
    reference, got = (
        _sorted(reference, ["cycle_id", "channel"]),
        _sorted(got, ["cycle_id", "channel"]),
    )
    assert got[["cycle_id", "channel", "sample_rate_hz"]].equals(
        reference[["cycle_id", "channel", "sample_rate_hz"]]
    )
    kw = (got["cycle_id"].str.startswith("M3-")) & (got["channel"] == "spindle_power_w")
    assert kw.any()
    for (a, b), is_kw in zip(zip(got["values"], reference["values"], strict=True), kw, strict=True):
        if is_kw:
            np.testing.assert_allclose(a, b, rtol=KW_TOLERANCE)
        else:
            np.testing.assert_array_equal(a, b)


def test_rejects_match_injected_defects(simulated, curated):
    sim_dir, manifest = simulated
    _, report = curated
    sources = report.metrics["sources"]
    defects = manifest["raw_defects"]
    truncated = 0
    for machine, injected in defects["machines"].items():
        stats = sources[f"machine:{machine}"]
        assert stats["duplicates_removed"] == injected["duplicated_rows"]
        assert stats["rejected"].get("truncated_row", 0) == len(injected["truncated_cycle_ids"])
        truncated += len(injected["truncated_cycle_ids"])
        checks = report.metrics["machines"][machine]
        numbers = sorted(
            int(c.split("-")[1])
            for c in injected["hole_cycle_ids"] + injected["truncated_cycle_ids"]
        )
        inside = [n for n in numbers if checks["first_counter"] < n < checks["last_counter"]]
        assert checks["missing_counters"] == len(inside)
        assert all(v == 0 for v in checks["clock_anomalies"].values())
    assert report.metrics["rejected_by_reason"].get("truncated_row", 0) == truncated
    assert sources["station"]["duplicates_removed"] == defects["station"]["duplicated_rows"]
    assert sources["mes"]["duplicates_removed"] == defects["mes"]["duplicated_lines"]

    lost = _lost(manifest)
    measurements = read_table("measurements", sim_dir / "reference/measurements.parquet")
    assert (
        sources["station"]["rejected"].get("unlinked_serial", 0)
        == measurements["cycle_id"].isin(lost).sum()
    )
    cycles = read_table("cycles", sim_dir / "reference/cycles.parquet")
    with_signal = cycles[cycles["cycle_id"].isin(lost) & (cycles["signal_status"] != "missing")]
    assert sources["signals"]["rejected"].get("orphan_signal", 0) == len(with_signal)


def test_report_files_and_provenance(curated):
    out, report = curated
    data = json.loads((out / "data_quality.json").read_text(encoding="utf-8"))
    assert data["source"] == "SIM" and len(data["data_sha256"]) == 64
    assert data["metrics"]["measurement_delay"]["negative"] == 0
    assert data["metrics"]["measurement_delay"]["min"] >= 5.0
    markdown = (out / "data_quality.md").read_text(encoding="utf-8")
    assert "Source : **SIM**" in markdown and "## Rejets par raison" in markdown


def _fingerprints(directory) -> dict:
    prints = {
        name: fingerprint(read_table(name, directory / f"{name}.parquet"), name)
        for name in ("cycles", "measurements", "events")
    }
    prints["signals"] = fingerprint(_signals(directory), "signals")
    return prints


def test_rerun_is_idempotent(tmp_path, raw_only, curated):
    out, first = curated
    again = tmp_path / "curated"
    shutil.copytree(out, again)
    report = ingest(raw_only, again, MAPPING)
    assert _fingerprints(again) == _fingerprints(out)
    files = report.metrics["sources"]["signals"]["acquisition_files"]
    assert files["read"] == 0 and files["unchanged"] > 0  # nothing re-read
    assert report.metrics["rejected_by_reason"] == first.metrics["rejected_by_reason"]


def _cut_raw(raw, target, last_day: str, cutoff_utc: pd.Timestamp, sim_dir):
    """A copy of raw/ holding only the first days, as the line had exported them then."""
    shutil.copytree(raw, target)
    reference = read_table("cycles", sim_dir / "reference/cycles.parquet")
    local_day = reference["start_ts"].dt.tz_convert("Europe/Paris").dt.strftime("%Y-%m-%d")
    early = set(reference.loc[local_day <= last_day, "cycle_id"])
    for path in (target / "machines").glob("*_cycles.csv"):
        machine = path.name.split("_")[0]
        sep = ";" if machine == "M2" else ","
        lines = path.read_text(encoding="utf-8").splitlines()
        kept = [lines[0]]
        for line in lines[1:]:
            head = line.split(sep)[0]
            if head.isdigit() and f"{machine}-{int(head):07d}" in early:
                kept.append(line)
        path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    station = target / "station/G1_measurements.csv"
    lines = station.read_text(encoding="utf-8").splitlines()
    kept = [lines[0]] + [ln for ln in lines[1:] if pd.Timestamp(ln.split(",")[1]) <= cutoff_utc]
    station.write_text("\n".join(kept) + "\n", encoding="utf-8")
    mes = target / "mes/events.jsonl"
    lines = [
        ln
        for ln in mes.read_text(encoding="utf-8").splitlines()
        if pd.Timestamp(json.loads(ln)["utc"]) <= cutoff_utc
    ]
    mes.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for path in (target / "signals").rglob("*.npz"):
        if path.stem > last_day:
            path.unlink()


def test_adding_days_is_incremental_without_duplicates(tmp_path, simulated, raw_only, curated):
    sim_dir, _ = simulated
    out, _ = curated
    partial = tmp_path / "raw-partial"
    _cut_raw(raw_only, partial, "2026-03-03", pd.Timestamp("2026-03-03T23:00:00Z"), sim_dir)
    target = tmp_path / "curated"
    first = ingest(partial, target, MAPPING)
    assert first.metrics["tables"]["cycles"] < read_table("cycles", out / "cycles.parquet").shape[0]
    second = ingest(raw_only, target, MAPPING)
    files = second.metrics["sources"]["signals"]["acquisition_files"]
    new_files = len(list((raw_only / "signals").rglob("*.npz"))) - len(
        list((partial / "signals").rglob("*.npz"))
    )
    assert files["read"] == new_files and files["unchanged"] > 0
    assert _fingerprints(target) == _fingerprints(out)


def test_removed_acquisition_file_drops_its_partition(tmp_path, raw_only):
    raw = tmp_path / "raw"
    shutil.copytree(raw_only, raw)
    out = tmp_path / "curated"
    ingest(raw, out, MAPPING)
    victim = sorted((raw / "signals" / "M1").glob("*.npz"))[-1]
    victim.unlink()
    report = ingest(raw, out, MAPPING)
    assert not (out / "signals" / "machine_id=M1" / f"date={victim.stem}").exists()
    cycles = read_table("cycles", out / "cycles.parquet")
    day = cycles["start_ts"].dt.tz_convert("Europe/Paris").dt.strftime("%Y-%m-%d")
    lost = cycles[(cycles["machine_id"] == "M1") & (day == victim.stem)]
    assert (lost["signal_status"] == "missing").all()  # never invented
    assert report.metrics["tables"]["signal_status"]["missing"] >= len(lost)


def test_cli_ingest(tmp_path, raw_only, capsys):
    assert cli.main(["ingest", "--raw", str(raw_only), "--out", str(tmp_path / "c")]) == 0
    assert '"source": "SIM"' in capsys.readouterr().out
    assert (
        cli.main(["ingest", "--raw", str(tmp_path / "absent"), "--out", str(tmp_path / "d")]) == 2
    )


@pytest.mark.slow
def test_demo_ingestion_under_a_minute(tmp_path):
    from forge.config import load_scenario
    from forge.sim.export import generate

    sim_dir = tmp_path / "demo"
    manifest = generate(load_scenario(ROOT / "configs/scenarios/demo.yaml"), sim_dir)
    raw = tmp_path / "raw"
    shutil.copytree(sim_dir / "raw", raw)
    started = time.perf_counter()
    report = ingest(raw, tmp_path / "curated", MAPPING)
    assert time.perf_counter() - started < 60
    # Same oracle checks as on the small scenario, on demo where every defect kind occurs.
    simulated, curated = (sim_dir, manifest), (tmp_path / "curated", report)
    assert sum(len(d["truncated_cycle_ids"]) for d in manifest["raw_defects"]["machines"].values())
    test_curated_equals_reference_for_recoverable_rows(simulated, curated)
    test_signals_equal_reference_exact_in_w_and_g_tolerance_for_kw(simulated, curated)
    test_rejects_match_injected_defects(simulated, curated)
