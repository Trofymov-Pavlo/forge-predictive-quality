"""MachineState semantics on hand-made sequences."""

import math

import pandas as pd

from forge.features.build import FeatureStream

T0 = pd.Timestamp("2026-03-02T05:00:00Z")


def _cycle(i, machine="M1", offset=0.0, status="missing"):
    end = T0 + pd.Timedelta(minutes=i + 1)
    return {
        "cycle_id": f"{machine}-{i:07d}",
        "machine_id": machine,
        "end_ts": end,
        "signal_status": status,
        "setpoint_offset_um": offset,
        "material_hrc_cert": 60.0,
        "spindle_speed_rpm": 2000.0,
        "feed_mm_rev": 0.1,
        "cycle_time_s": 45.0,
        "coolant_temp_c": 20.0,
        "ambient_temp_c": None,
    }


def _event(kind, minutes, value=None, machine="M1"):
    return {
        "machine_id": machine,
        "event_type": kind,
        "ts": T0 + pd.Timedelta(minutes=minutes),
        "value": value,
    }


def test_tool_change_resets_counters_and_counts_missing_energy():
    stream = FeatureStream()
    stream.on_event(_event("warmup_start", 0))
    rows = [stream.on_cycle(_cycle(i), {}) for i in range(3)]
    assert [r["parts_since_tool_change"] for r in rows] == [1, 2, 3]
    assert math.isnan(rows[0]["minutes_since_tool_change"])  # no change seen yet
    assert rows[2]["missing_signal_cycles_since_tool_change"] == 3
    assert rows[2]["minutes_since_warmup"] == 3.0
    stream.on_event(_event("tool_change", 3))  # at end_ts of cycle 2: applies to cycle 3
    row = stream.on_cycle(_cycle(3), {})
    assert row["parts_since_tool_change"] == 1 and row["minutes_since_tool_change"] == 1.0
    assert row["energy_since_tool_change_kj"] == 0.0 and math.isnan(row["ambient_temp_c"])


def test_measurements_count_from_measured_ts_and_rejected_are_ignored():
    stream = FeatureStream()
    for i in range(5):
        stream.on_cycle(_cycle(i, offset=-1.0 if i < 2 else -3.0), {})
    measurement = {
        "cycle_id": "M1-0000001",
        "measured_ts": T0 + pd.Timedelta(minutes=5.5),
        "gauge_status": "ok",
        "bore_dev_um": 2.0,
    }
    stream.on_measurement({**measurement, "gauge_status": "rejected", "bore_dev_um": 99.0})
    stream.on_measurement(measurement)
    row = stream.on_cycle(_cycle(5, offset=-3.0), {})
    assert row["last_meas_bore_um_1"] == 2.0 and math.isnan(row["last_meas_bore_um_2"])
    assert row["last_meas_age_min"] == 0.5
    assert row["last_meas_parts_ago"] == 4  # cycles 2..5 made since the measured part
    assert row["offset_change_since_last_meas_um"] == -2.0
    assert row["last_meas_same_insert"] == 1.0 and row["meas_ewma_um"] == 2.0


def test_unknown_part_measurement_and_other_machines_are_isolated():
    stream = FeatureStream()
    stream.on_measurement(
        {"cycle_id": "M9-0000000", "measured_ts": T0, "gauge_status": "ok", "bore_dev_um": 1.0}
    )
    stream.on_event(_event("tool_change", 0, machine="M2"))
    row = stream.on_cycle(_cycle(0), {})
    assert math.isnan(row["last_meas_bore_um_1"]) and math.isnan(row["minutes_since_tool_change"])
