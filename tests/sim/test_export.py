"""Exports: contracts, hidden truth, raw formats and counted defects, sizes."""

import json
import time
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pytest

from forge import cli
from forge.config import load_scenario
from forge.contracts import TABLES, read_table
from forge.sim.export import DIALECTS, generate

from .helpers import SCENARIOS

TRUTH_VALUES = [c for c in TABLES["truth"].column_names if c != "cycle_id"]


def test_reference_passes_contract_validation(generated):
    out, manifest = generated
    for name in ("cycles", "measurements", "events"):
        frame = read_table(name, out / "reference" / f"{name}.parquet")
        assert len(frame) == manifest["counts"][name]
    parts = sorted((out / "reference" / "signals").rglob("*.parquet"))
    assert parts and all("machine_id=" in str(p) and "date=" in str(p) for p in parts)
    signals = pd.concat([read_table("signals", p) for p in parts])
    assert len(signals) == manifest["counts"]["signal_rows"]
    cycles = read_table("cycles", out / "reference" / "cycles.parquet")
    ok = cycles.loc[cycles["signal_status"] != "missing", "cycle_id"]
    assert set(signals["cycle_id"]) == set(ok)
    read_table("truth", out / "truth" / "truth.parquet")


def test_no_truth_column_outside_truth(generated):
    out, _ = generated
    for path in (out / "reference").rglob("*.parquet"):
        columns = set(pd.read_parquet(path).columns)
        assert not columns & set(TRUTH_VALUES), path
    for path in (out / "raw").rglob("*"):
        if path.suffix in (".csv", ".jsonl"):
            text = path.read_text(encoding="utf-8")
        elif path.suffix == ".npz":
            with np.load(path) as archive:
                text = " ".join(archive.files) + str(archive["header"])
        else:
            continue
        for column in TRUTH_VALUES + ["true_", "thermal", "vb"]:
            assert column not in text, (path, column)


def test_manifest_lists_provenance(generated, test_scenario):
    out, manifest = generated
    assert manifest["source"] == "SIM"
    assert manifest["seed"] == test_scenario.seed
    assert len(manifest["config_sha256"]) == 64
    assert list(manifest["splits"]) == ["train", "validation", "calibration", "test"]
    assert 0 <= manifest["quality"]["nonconforming_rate"] <= 1
    assert manifest["quality"]["label"] == "évaluation sur vérité simulée"
    assert (
        json.loads((out / "manifest.json").read_text())["fingerprints"] == manifest["fingerprints"]
    )


def _parse_machine_csv(path, dialect):
    text = path.read_text(encoding="utf-8").splitlines()
    header = text[0].split(dialect["sep"])
    return header, [line.split(dialect["sep"]) for line in text[1:]]


def test_raw_machine_csvs_are_heterogeneous_and_defects_counted(generated, test_scenario):
    out, manifest = generated
    reference = read_table("cycles", out / "reference" / "cycles.parquet").set_index("cycle_id")
    headers = []
    for index, machine in enumerate(test_scenario.machines):
        dialect = DIALECTS[index]
        defects = manifest["raw_defects"]["machines"][machine.machine_id]
        header, rows = _parse_machine_csv(
            out / "raw/machines" / f"{machine.machine_id}_cycles.csv", dialect
        )
        headers.append(tuple(header))
        assert len(rows) == defects["rows_written"]
        complete = [r for r in rows if len(r) == len(header)]
        assert len(rows) - len(complete) == len(defects["truncated_cycle_ids"])
        seen = [r[0] for r in complete]
        assert len(seen) - len(set(seen)) == defects["duplicated_rows"]
        lost = set(defects["hole_cycle_ids"]) | set(defects["truncated_cycle_ids"])
        own = reference[reference["machine_id"] == machine.machine_id]
        expected = {cid.split("-")[1].lstrip("0") or "0" for cid in own.index if cid not in lost}
        assert set(seen) == expected
        assert defects["hole_cycle_ids"]  # at least one logger outage per machine
    assert len(set(headers)) == len(headers)  # column names differ between machines


def test_french_csv_round_trips_to_reference(generated, test_scenario):
    out, _ = generated
    dialect = DIALECTS[1]
    machine = test_scenario.machines[1].machine_id
    header, rows = _parse_machine_csv(out / "raw/machines" / f"{machine}_cycles.csv", dialect)
    frame = pd.DataFrame([r for r in rows if len(r) == len(header)], columns=header)
    frame = frame.drop_duplicates()
    reference = read_table("cycles", out / "reference" / "cycles.parquet").set_index("cycle_id")
    for row in frame.head(50).itertuples(index=False):
        cycle_id = f"{machine}-{int(row.N_cycle):07d}"
        expected = reference.loc[cycle_id]
        assert row.N_serie == expected["part_id"]
        assert float(row.Correcteur_um.replace(",", ".")) == expected["setpoint_offset_um"]
        assert float(row.Duree_s.replace(",", ".")) == expected["cycle_time_s"]
        start = pd.to_datetime(row.Debut, format="%d/%m/%Y %H:%M:%S,%f").tz_localize(
            test_scenario.calendar.timezone
        )
        assert start.tz_convert("UTC") == expected["start_ts"]


def test_npz_counts_times_scale_equal_reference_signals(generated):
    out, _ = generated
    path = sorted((out / "raw/signals/M1").glob("*.npz"))[0]
    with np.load(path) as archive:
        header = json.loads(str(archive["header"]))
        power = header["channels"]["spindle_power"]
        offsets, counts = archive["spindle_power_offsets"], archive["spindle_power_counts"]
        first_cycle = int(archive["cycle_no"][0])
    assert counts.dtype == np.int16 and header["machine"] == "M1"
    values = (counts[offsets[0] : offsets[1]].astype(np.float64) * power["scale_per_count"]).astype(
        np.float32
    )
    parts = sorted((out / "reference/signals/machine_id=M1").rglob("*.parquet"))
    reference = pd.concat([read_table("signals", p) for p in parts]).set_index(
        ["cycle_id", "channel"]
    )
    expected = reference.loc[(f"M1-{first_cycle:07d}", "spindle_power_w"), "values"]
    np.testing.assert_array_equal(values, expected)
    with ZipFile(path) as archive:  # fixed zip timestamps: byte-for-byte reproducible
        assert {info.date_time for info in archive.infolist()} == {(1980, 1, 1, 0, 0, 0)}


def test_station_and_mes_duplicates_counted(generated):
    out, manifest = generated
    station = (out / "raw/station/G1_measurements.csv").read_text(encoding="utf-8").splitlines()[1:]
    assert len(station) == manifest["raw_defects"]["station"]["rows_written"]
    assert len(station) - len(set(station)) == manifest["raw_defects"]["station"]["duplicated_rows"]
    mes = (out / "raw/mes/events.jsonl").read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in mes]
    assert all(r["tool"] is None or isinstance(r["tool"], str) for r in records)
    assert len(mes) - len(set(mes)) == manifest["raw_defects"]["mes"]["duplicated_lines"]


def test_test_scenario_small_and_fast(tmp_path, test_scenario):
    started = time.perf_counter()
    manifest = generate(test_scenario, tmp_path / "small")
    assert time.perf_counter() - started < 10
    assert manifest["sizes_bytes"]["total"] < 2 * 1024 * 1024


def test_cli_generate_and_refuse_non_empty_dir(tmp_path, capsys):
    out = tmp_path / "cli"
    scenario = str(SCENARIOS / "test.yaml")
    assert cli.main(["sim", "generate", "--scenario", scenario, "--out", str(out)]) == 0
    assert '"source": "SIM"' in capsys.readouterr().out
    assert cli.main(["sim", "generate", "--scenario", scenario, "--out", str(out)]) == 2
    assert "n'est pas vide" in capsys.readouterr().err


@pytest.mark.slow
def test_demo_scenario_size_time_and_rate(tmp_path):
    scenario = load_scenario(SCENARIOS / "demo.yaml")
    started = time.perf_counter()
    manifest = generate(scenario, tmp_path / "demo")
    elapsed = time.perf_counter() - started
    assert elapsed < 180
    assert manifest["sizes_bytes"]["total"] <= 150 * 1024 * 1024
    assert len(manifest["calendar"]["working_days"]) == 9
    assert 0 < manifest["quality"]["nonconforming_rate"] < 1
