"""Small synthetic contract-like tables for protocol tests (no simulator needed)."""

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]


def cycles_frame(start: str, days: int, machines=("M1", "M2"), per_day: int = 120) -> pd.DataFrame:
    """Cycles every 4 minutes from ``start`` (UTC) for ``per_day`` cycles per day."""
    rng = np.random.default_rng(0)
    rows = []
    for m, machine in enumerate(machines):
        for day in range(days):
            for i in range(per_day):
                begin = pd.Timestamp(start) + pd.Timedelta(days=day, minutes=4 * i, seconds=m)
                seq = day * per_day + i
                rows.append(
                    {
                        "cycle_id": f"{machine}-{seq:07d}",
                        "part_id": f"SN-{machine}-{seq:07d}",
                        "machine_id": machine,
                        "start_ts": begin,
                        "end_ts": begin + pd.Timedelta(seconds=45),
                        "coolant_temp_c": 20 + rng.normal(0, 0.3),
                    }
                )
    return pd.DataFrame(rows)


def contract_data(seed: int = 0) -> dict[str, pd.DataFrame]:
    """Cycles, measurements (1 in 10, available 20 min later), events and signals."""
    rng = np.random.default_rng(seed)
    cycles = cycles_frame("2026-03-02T05:00:00Z", days=2)
    measured = cycles.iloc[::10]
    measurements = pd.DataFrame(
        {
            "measurement_id": [f"G1-{i:05d}" for i in range(len(measured))],
            "part_id": measured["part_id"].to_numpy(),
            "cycle_id": measured["cycle_id"].to_numpy(),
            "measured_ts": (measured["end_ts"] + pd.Timedelta(minutes=20)).to_numpy(),
            "bore_dev_um": rng.normal(0, 3, len(measured)),
        }
    )
    measurements["measured_ts"] = pd.to_datetime(measurements["measured_ts"], utc=True)
    events = pd.DataFrame(
        {
            "event_id": [f"E{i}" for i in range(20)],
            "machine_id": rng.choice(["M1", "M2"], 20),
            "ts": pd.Timestamp("2026-03-02T05:00:00Z")
            + pd.to_timedelta(rng.integers(0, 2 * 86400, 20), unit="s"),
            "event_type": "tool_change",
            "value": np.nan,
        }
    )
    signals = pd.DataFrame(
        {
            "cycle_id": cycles["cycle_id"],
            "channel": "vib_accel_g",
            "sample_rate_hz": 1000.0,
            "values": [rng.normal(0, 0.05, 64).astype(np.float32) for _ in range(len(cycles))],
        }
    )
    return {"cycles": cycles, "measurements": measurements, "events": events, "signals": signals}
