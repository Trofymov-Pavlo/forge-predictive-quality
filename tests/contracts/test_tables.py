import numpy as np
import pandas as pd
import pytest
from hypothesis import HealthCheck, given, settings

from forge.contracts import (
    TABLES,
    ContractError,
    fingerprint,
    read_table,
    to_arrow_schema,
    validate_table,
    write_table,
)

from .factories import frames, valid_frame


@pytest.mark.parametrize("name", list(TABLES))
def test_valid_frame_passes_and_keeps_contract_order(name):
    frame = valid_frame(name)
    shuffled = frame[list(reversed(frame.columns))]
    result = validate_table(name, shuffled)
    assert list(result.columns) == TABLES[name].column_names
    assert len(result) == len(frame)


def _reject(name, frame, *fragments):
    with pytest.raises(ContractError) as caught:
        validate_table(name, frame)
    message = str(caught.value)
    for fragment in fragments:
        assert fragment in message, message
    return caught.value


def test_missing_column():
    _reject("cycles", valid_frame("cycles").drop(columns="tool_id"), "manquante", "tool_id")


def test_unknown_column_refused():
    frame = valid_frame("cycles").assign(vb_mm=0.1)
    _reject("cycles", frame, "inconnue", "vb_mm")


def test_wrong_type():
    frame = valid_frame("cycles").assign(cycle_time_s="45")
    _reject("cycles", frame, "cycle_time_s", "au lieu de float64")


def test_string_column_with_number():
    frame = valid_frame("cycles")
    frame["tool_id"] = [1, 2, 3, 4]
    _reject("cycles", frame, "tool_id", "au lieu de str")


def test_naive_timestamp():
    frame = valid_frame("cycles")
    frame["start_ts"] = frame["start_ts"].dt.tz_localize(None)
    _reject("cycles", frame, "start_ts", "sans fuseau")


def test_non_utc_timestamp():
    frame = valid_frame("measurements")
    frame["measured_ts"] = frame["measured_ts"].dt.tz_convert("Europe/Paris")
    _reject("measurements", frame, "measured_ts", "Europe/Paris", "au lieu de UTC")


def test_timestamp_as_text():
    frame = valid_frame("events").assign(ts="2026-03-02T06:00:00Z")
    _reject("events", frame, "ts:", "au lieu d'un horodatage UTC")


def test_duplicate_key():
    frame = valid_frame("cycles")
    frame.loc[1, "cycle_id"] = frame.loc[0, "cycle_id"]
    _reject("cycles", frame, "clé ['cycle_id'] dupliquée", "cycle_id-0000")


def test_duplicate_composite_key():
    frame = valid_frame("signals")
    frame.loc[1, ["cycle_id", "channel"]] = frame.loc[0, ["cycle_id", "channel"]].values
    _reject("signals", frame, "clé ['cycle_id', 'channel'] dupliquée")


def test_duplicate_unique_column():
    frame = valid_frame("cycles")
    frame.loc[2, "part_id"] = frame.loc[0, "part_id"]
    _reject("cycles", frame, "unicité ['part_id'] dupliquée")


def test_out_of_bounds():
    frame = valid_frame("cycles")
    frame.loc[0, "material_hrc_cert"] = 90.0
    _reject("cycles", frame, "material_hrc_cert", "90.0 hors bornes [20, 75]")


def test_unknown_enum():
    frame = valid_frame("cycles")
    frame.loc[0, "signal_status"] = "broken"
    _reject("cycles", frame, "signal_status", "'broken'", "attendues")


def test_nan_forbidden_in_non_nullable():
    frame = valid_frame("measurements")
    frame.loc[0, "bore_dev_um"] = np.nan
    _reject("measurements", frame, "bore_dev_um", "NaN/null interdit")


def test_nan_allowed_in_nullable_and_stored_as_null(tmp_path):
    frame = valid_frame("measurements")
    frame.loc[0, "roundness_um"] = np.nan
    path = write_table("measurements", frame, tmp_path / "m.parquet")
    import pyarrow.parquet as pq

    assert pq.read_table(path).column("roundness_um").null_count == 1


def test_infinite_value():
    frame = valid_frame("truth")
    frame.loc[0, "thermal_um"] = np.inf
    _reject("truth", frame, "thermal_um", "infinie")


def test_null_identifier():
    frame = valid_frame("events")
    frame.loc[0, "machine_id"] = None
    _reject("events", frame, "machine_id", "nulle(s) interdite(s)")


def test_end_before_start():
    frame = valid_frame("cycles")
    frame.loc[0, "end_ts"] = frame.loc[0, "start_ts"] - pd.Timedelta(seconds=1)
    _reject("cycles", frame, "start_ts > end_ts")


@pytest.mark.parametrize("bad", [[], [np.nan, 1.0], "abc"])
def test_bad_signal_values(bad):
    frame = valid_frame("signals")
    frame.at[0, "values"] = bad
    _reject("signals", frame, "values", "ligne 0")


def test_every_problem_reported_at_once():
    frame = valid_frame("cycles").drop(columns="tool_id").assign(extra=1)
    error = _reject("cycles", frame)
    assert len(error.errors) == 2


def test_truth_columns_never_in_another_table():
    truth = set(TABLES["truth"].column_names) - set(TABLES["truth"].key)
    for name, table in TABLES.items():
        if name != "truth":
            assert not truth & set(table.column_names), (name, truth & set(table.column_names))


def test_truth_frame_refused_as_cycles():
    frame = valid_frame("cycles").assign(true_bore_dev_um=1.0)
    _reject("cycles", frame, "inconnue", "true_bore_dev_um")


def test_arrow_schema_matches_contract():
    schema = to_arrow_schema("signals")
    assert schema.names == TABLES["signals"].column_names
    assert str(schema.field("values").type) == "list<item: float>"
    assert str(to_arrow_schema("cycles").field("end_ts").type) == "timestamp[us, tz=UTC]"


def test_read_rejects_foreign_parquet(tmp_path):
    path = tmp_path / "bad.parquet"
    valid_frame("cycles").drop(columns="tool_id").to_parquet(path)
    with pytest.raises(ContractError, match="tool_id"):
        read_table("cycles", path)


SETTINGS = settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@pytest.mark.parametrize("name", list(TABLES))
def test_parquet_round_trip_is_identity(name, tmp_path_factory):
    @SETTINGS
    @given(frames(name))
    def check(frame):
        path = tmp_path_factory.mktemp(name) / "t.parquet"
        canonical = validate_table(name, frame)
        back = read_table(name, write_table(name, frame, path))
        pd.testing.assert_frame_equal(back, canonical)
        assert fingerprint(back, name) == fingerprint(frame, name)

    check()


@pytest.mark.parametrize("name", list(TABLES))
def test_fingerprint_ignores_row_order(name):
    @SETTINGS
    @given(frames(name))
    def check(frame):
        reversed_rows = frame.iloc[::-1].reset_index(drop=True)
        assert fingerprint(reversed_rows, name) == fingerprint(frame, name)

    check()


def test_fingerprint_is_stable_across_runs():
    # Pinned value: if it changes, the canonical serialisation changed and every
    # recorded data_sha256 becomes incomparable; bump SCHEMA_VERSION deliberately.
    expected = "869969516c1d68cccabb6ce11e446e4d90d189d5ba5c28a2838b9e1b211ce936"
    assert fingerprint(valid_frame("cycles"), "cycles") == expected


@pytest.mark.parametrize("name", list(TABLES))
def test_fingerprint_sensitive_to_any_value(name):
    frame = valid_frame(name)
    reference = fingerprint(frame, name)
    for column in TABLES[name].columns:
        changed = frame.copy()
        if column.dtype == "list_float32":
            changed.at[1, column.name] = changed.at[1, column.name] + np.float32(0.5)
        elif column.dtype == "timestamp":
            changed[column.name] = changed[column.name] + pd.Timedelta(microseconds=1)
        elif column.dtype == "bool":
            changed.loc[1, column.name] = not changed.loc[1, column.name]
        elif column.enum:
            others = [v for v in column.enum if v != changed.loc[1, column.name]]
            changed.loc[1, column.name] = others[0]
        elif column.dtype == "string":
            changed.loc[1, column.name] = changed.loc[1, column.name] + "x"
        else:
            changed.loc[1, column.name] = np.nextafter(changed.loc[1, column.name], np.inf)
        assert fingerprint(changed, name) != reference, column.name
