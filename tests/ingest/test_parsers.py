"""Parser units: daylight-saving ambiguity, reject codes, mapping validation, as-of join."""

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from forge.config import ConfigError
from forge.ingest.config import load_mapping
from forge.ingest.parsers import (
    Reason,
    localize_in_sequence,
    parse_machine_csv,
    parse_mes_jsonl,
    parse_station_csv,
)
from forge.ingest.store import cycles_with_last_available_measurement, open_store

ROOT = Path(__file__).resolve().parents[2]


PARIS = ZoneInfo("Europe/Paris")
MAPPING = load_mapping(ROOT / "configs/ingest/machines.yaml")


def test_repeated_autumn_hour_resolved_by_sequence_order():
    # 25 Oct 2026: 03:00 CEST -> 02:00 CET, the 02:xx hour happens twice.
    naive = [
        datetime(2026, 10, 25, h, m)
        for h, m in ((1, 50), (2, 10), (2, 40), (2, 10), (2, 40), (3, 5))
    ]
    utc = localize_in_sequence(naive, PARIS)
    assert [t.strftime("%H:%M") for t in utc] == [
        "23:50",
        "00:10",
        "00:40",
        "01:10",
        "01:40",
        "02:05",
    ]
    assert utc == sorted(utc)


def test_spring_gap_time_is_nonexistent():
    assert localize_in_sequence([datetime(2026, 3, 29, 2, 30)], PARIS) == [None]


def _m1_csv(tmp_path, rows):
    header = (
        "cycle_no,serial,tool,program,lot,hrc_cert,start_local,end_local,offset_um,"
        "speed_rpm,feed_mm_rev,cycle_s,coolant_c,ambient_c"
    )
    path = tmp_path / "M1_cycles.csv"
    path.write_text(header + "\n" + "\n".join(rows) + "\n", encoding="utf-8")
    return path


def _row(no, start, end, serial=None):
    return (
        f"{no},{serial or f'SN{no}'},M1-I0001,BAGUE-A,LOT-1,60.1,{start},{end},0,2000,0.1,45,20.1,"
    )


def test_machine_log_across_the_dst_change(tmp_path):
    rows = [
        _row(0, "2026-10-25 02:30:00.000", "2026-10-25 02:30:45.000"),
        _row(1, "2026-10-25 02:50:00.000", "2026-10-25 02:50:45.000"),
        _row(2, "2026-10-25 02:10:00.000", "2026-10-25 02:10:45.000"),  # second 02:10 (CET)
        _row(3, "2026-10-25 02:40:00.000", "2026-10-25 02:40:45.000"),
    ]
    frame, tally = parse_machine_csv(_m1_csv(tmp_path, rows), "M1", MAPPING.machines["M1"], PARIS)
    assert tally.ambiguous_times == 8
    starts = frame.sort_values("cycle_id")["start_ts"].dt.strftime("%H:%M").tolist()
    assert starts == ["00:30", "00:50", "01:10", "01:40"]
    assert frame["ambient_temp_c"].isna().all()  # empty cell -> null, never invented


def test_machine_log_reject_codes(tmp_path):
    rows = [
        _row(0, "2026-03-02 06:00:00.000", "2026-03-02 06:00:45.000"),
        _row(0, "2026-03-02 06:00:00.000", "2026-03-02 06:00:45.000"),  # exact duplicate
        "1,SN1,M1-I0001,BAGUE-A,LOT-1,60",  # truncated
        _row(2, "2026-03-02 06:02:00.000", "2026-03-02 06:02:45.000").replace("60.1", "6O.1"),
        _row(3, "2026-03-29 02:30:00.000", "2026-03-29 02:30:45.000"),  # nonexistent local time
        _row(4, "2026-03-02 06:04:00.000", "2026-03-02 06:04:45.000"),
        _row(4, "2026-03-02 06:04:00.000", "2026-03-02 06:04:46.000"),  # same counter, other data
    ]
    frame, tally = parse_machine_csv(_m1_csv(tmp_path, rows), "M1", MAPPING.machines["M1"], PARIS)
    assert tally.read == 7 and tally.duplicates == 1
    assert dict(tally.rejected) == {
        Reason.TRUNCATED_ROW: 1,
        Reason.UNPARSEABLE_ROW: 1,
        Reason.NONEXISTENT_LOCAL_TIME: 1,
        Reason.CONFLICTING_DUPLICATE: 1,
    }
    assert sorted(frame["cycle_id"]) == ["M1-0000000", "M1-0000004"]


def test_station_and_mes_reject_codes(tmp_path):
    station = tmp_path / "G1.csv"
    station.write_text(
        "serial,measure_time_utc,meas_no,station,bore_dev_um,roundness_um,ra_um,status\n"
        "SN0,2026-03-02T05:30:00.000Z,G1-1,G1,1.5,1.2,,OK\n"
        "SN0,2026-03-02T05:30:00.000Z,G1-1,G1,1.5,1.2,,OK\n"
        "SN9,2026-03-02T05:31:00.000Z,G1-2,G1,1.5,1.2,0.3,OK\n"
        "SN0,2026-03-02T05:32:00.000Z,G1-3,G1,25.0,1.2,0.3,REJ\n"
        "SN0,2026-03-02T05:33:00.000Z,G1-4,G1,1.5,1.2,0.3,??\n",
        encoding="utf-8",
    )
    frame, tally = parse_station_csv(station, {"SN0": "M1-0000000"})
    assert tally.duplicates == 1
    assert dict(tally.rejected) == {Reason.UNLINKED_SERIAL: 1, Reason.UNKNOWN_STATUS: 1}
    assert frame["gauge_status"].tolist() == ["ok", "rejected"]  # rejected kept, marked
    assert frame["ra_um"].isna().tolist() == [True, False]

    mes = tmp_path / "events.jsonl"
    mes.write_text(
        '{"id": "E1", "machine": "M1", "utc": "2026-03-02T05:00:00.000Z", "type": "WARMUP", '
        '"tool": null, "value": null, "origin": "operator"}\n'
        '{"id": "E2", "machine": "M1", "utc": "2026-03-02T05:00:01.000Z", "type": "TELEPORT", '
        '"tool": null, "value": null, "origin": "operator"}\n'
        "{not json\n",
        encoding="utf-8",
    )
    frame, tally = parse_mes_jsonl(mes)
    assert dict(tally.rejected) == {Reason.UNKNOWN_EVENT_TYPE: 1, Reason.UNPARSEABLE_LINE: 1}
    assert frame["event_type"].tolist() == ["warmup_start"]


def test_mapping_rejects_unknown_field(tmp_path):
    text = (ROOT / "configs/ingest/machines.yaml").read_text(encoding="utf-8")
    path = tmp_path / "bad.yaml"
    path.write_text(
        text.replace("      tool_id: tool\n", "      tool_idd: tool\n", 1), encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="tool_idd"):
        load_mapping(path)


def test_store_views_match_parquet(curated):
    out, report = curated
    store = open_store(out)
    for name in ("cycles", "measurements", "events"):
        assert (
            store.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
            == report.metrics["tables"][name]
        )
    assert store.execute("SELECT count(DISTINCT cycle_id) FROM signals").fetchone()[0] > 0


def test_asof_join_matches_pandas_reference(curated):
    out, _ = curated
    store = open_store(out)
    got = cycles_with_last_available_measurement(store)

    cycles = store.execute("SELECT cycle_id, machine_id, end_ts FROM cycles").df()
    measurements = store.execute(
        "SELECT m.measurement_id, m.measured_ts, m.bore_dev_um, c.machine_id "
        "FROM measurements m JOIN cycles c USING (cycle_id) WHERE m.gauge_status = 'ok'"
    ).df()
    expected = pd.merge_asof(
        cycles.sort_values("end_ts"),
        measurements.sort_values("measured_ts"),
        left_on="end_ts",
        right_on="measured_ts",
        by="machine_id",
        direction="backward",
        allow_exact_matches=True,
    ).rename(
        columns={
            "measurement_id": "last_measurement_id",
            "measured_ts": "last_measured_ts",
            "bore_dev_um": "last_bore_dev_um",
        }
    )
    expected = expected.sort_values(["machine_id", "end_ts", "cycle_id"]).reset_index(drop=True)
    got = got.reset_index(drop=True)
    assert got["last_measurement_id"].notna().any() and got["last_measurement_id"].isna().any()
    pd.testing.assert_frame_equal(got[expected.columns], expected, check_dtype=False)
    available = got.dropna(subset=["last_measured_ts"])
    assert (available["last_measured_ts"] <= available["end_ts"]).all()
    assert all(ts.tzinfo is not None for ts in available["last_measured_ts"].head())
