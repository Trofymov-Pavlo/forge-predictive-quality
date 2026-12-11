"""Batch construction: parity with online replay and independent queries, as-of, no truth."""

import heapq
import inspect
import time

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import pytest

from forge import cli
from forge.evaluation.leakage import assert_asof_invariant
from forge.features.build import FeatureStream, _signals_by_cycle, build_features, load_tables
from forge.features.cli import render
from forge.features.metadata import FEATURE_GROUPS, FEATURE_NAMES, FeatureMetadata
from forge.ingest.store import cycles_with_last_available_measurement, open_store

from .helpers import ROOT

KEYS_AND_TIMES = inspect.signature(assert_asof_invariant).parameters["protected"].default


def _assert_equal(left: pd.DataFrame, right: pd.DataFrame):
    assert list(left["cycle_id"]) == list(right["cycle_id"])
    a, b = left[list(FEATURE_NAMES)].to_numpy(float), right[list(FEATURE_NAMES)].to_numpy(float)
    assert (np.isnan(a) == np.isnan(b)).all()
    assert np.nanmax(np.abs(a - b)) <= 1e-9


def test_batch_equals_online_replay(reference, built):
    """Online: messages merged by a heap as they would arrive, fed one by one."""
    features, _ = built
    tables = load_tables(reference)
    signals = _signals_by_cycle(tables["signals"])
    streams = [
        ((m["measured_ts"], 0, i), "measurement", m)
        for i, m in enumerate(tables["measurements"].to_dict("records"))
    ]
    streams += [
        ((c["end_ts"], 1, i), "cycle", c) for i, c in enumerate(tables["cycles"].to_dict("records"))
    ]
    streams += [
        ((e["ts"], 2, i), "event", e) for i, e in enumerate(tables["events"].to_dict("records"))
    ]
    stream, rows = FeatureStream(), []
    heap = [(key, n, kind) for n, (key, kind, _) in enumerate(streams)]
    heapq.heapify(heap)
    while heap:
        _, n, kind = heapq.heappop(heap)
        message = streams[n][2]
        if kind == "cycle":
            rows.append(stream.on_cycle(message, signals.get(message["cycle_id"], {})))
        elif kind == "event":
            stream.on_event(message)
        else:
            stream.on_measurement(message)
    _assert_equal(features, pd.DataFrame(rows))


def test_state_matches_independent_computations(reference, built):
    features, _ = built
    by_id = features.set_index("cycle_id")
    asof = cycles_with_last_available_measurement(open_store(reference)).set_index("cycle_id")
    assert np.allclose(
        by_id.loc[asof.index, "last_meas_bore_um_1"], asof["last_bore_dev_um"], equal_nan=True
    )
    age = (by_id.loc[asof.index, "end_ts"] - asof["last_measured_ts"]).dt.total_seconds() / 60
    assert np.allclose(by_id.loc[asof.index, "last_meas_age_min"], age, equal_nan=True, atol=1e-9)

    tables = load_tables(reference)
    changes = tables["events"].query("event_type == 'tool_change'")
    cycles = tables["cycles"].sort_values("end_ts")
    epoch = [
        np.searchsorted(
            np.sort(changes.loc[changes.machine_id == m, "ts"].to_numpy()), t, side="left"
        )
        for m, t in zip(cycles["machine_id"], cycles["end_ts"].to_numpy(), strict=True)
    ]
    expected = cycles.assign(epoch=epoch).groupby(["machine_id", "epoch"]).cumcount() + 1
    assert len(changes) >= 4  # tool changes really happened in the fixture
    assert (
        by_id.loc[cycles["cycle_id"], "parts_since_tool_change"].to_numpy() == expected.to_numpy()
    ).all()


@pytest.mark.parametrize("day,hour", [(1, "05:15"), (2, "13:12"), (3, "05:05")])
def test_asof_invariance(reference, day, hour):
    data = load_tables(reference)
    cutoff = pd.Timestamp(f"2026-03-0{2 + day}T{hour}:00Z")
    # The sampling rate is acquisition metadata: a negative rate is invalid data, not a value.
    protected = (*KEYS_AND_TIMES, "sample_rate_hz")
    result = assert_asof_invariant(
        lambda d: build_features(d)[0], data, cutoff, protected=protected
    )
    assert result["perturbed_rows"]["measurements"] > 0


def test_output_has_no_truth_column_and_every_status(simulated, built):
    features, metadata = built
    truth_columns = set(pq.read_schema(simulated / "truth" / "truth.parquet").names) - {"cycle_id"}
    assert truth_columns.isdisjoint(features.columns)
    assert list(features.columns[4:]) == metadata.names() == list(FEATURE_NAMES)
    assert set(features["signal_status"]) == {"ok", "degraded", "missing"}
    degraded = features["signal_status"] != "ok"
    assert features.loc[degraded, list(FEATURE_GROUPS["signal"][:-2])].isna().all().all()


def test_feature_groups_partition_the_features():
    groups = [name for names in FEATURE_GROUPS.values() for name in names]
    assert sorted(groups) == sorted(FEATURE_NAMES) and len(groups) == len(set(groups))
    assert all(spec.rationale and spec.unit and spec.availability for spec in FeatureMetadata())


def test_cli_build_and_doc_are_current(reference, tmp_path):
    out = tmp_path / "features.parquet"
    assert cli.main(["features", "build", "--data", str(reference), "--out", str(out)]) == 0
    assert len(pd.read_parquet(out)) > 0 and out.with_suffix(".metadata.csv").is_file()
    assert (
        cli.main(["features", "build", "--data", str(tmp_path / "absent"), "--out", str(out)]) == 2
    )
    doc = ROOT / "docs" / "FEATURES.md"
    assert render(doc.read_text(encoding="utf-8")) == doc.read_text(encoding="utf-8")
    assert cli.main(["features", "doc", "--check", "--path", str(doc)]) == 0


@pytest.mark.slow
def test_demo_build_under_60_seconds(tmp_path):
    from forge.config import load_scenario
    from forge.ingest.pipeline import ingest
    from forge.sim.export import generate

    sim = tmp_path / "demo"
    generate(load_scenario(ROOT / "configs/scenarios/demo.yaml"), sim)
    ingest(sim / "raw", sim / "curated", ROOT / "configs/ingest/machines.yaml")
    started = time.perf_counter()
    features, _ = build_features(sim / "curated")
    elapsed = time.perf_counter() - started
    print(f"demo: {len(features)} cycles en {elapsed:.1f} s")
    assert elapsed < 60 and len(features) > 20000
