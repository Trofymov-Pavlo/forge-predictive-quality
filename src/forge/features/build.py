"""Feature construction: one row per cycle, batch and online through the same code.

``FeatureStream`` is the online entry point: feed it events, measurements and
finished cycles (with their signals) in arrival order; ``on_cycle`` returns the
feature row of that cycle. ``build_features`` (training) replays the curated
tables through a ``FeatureStream`` in availability order:

* at equal timestamps, measurements first, then the cycle, then events: a
  measurement with ``measured_ts ≤ end_ts`` is usable; a tool change or an
  offset correction stamped at a cycle's ``end_ts`` is the operator's reaction
  to that cycle and applies to the next one;
* rejected gauge readings are ignored; ``truth/`` is never read.
"""

from collections.abc import Mapping
from pathlib import Path

import numpy as np
import pandas as pd

from forge.features.metadata import FEATURE_NAMES, ID_COLUMNS, FeatureMetadata
from forge.features.signal import cycle_signal_features
from forge.features.state import LineState

MEASUREMENT, CYCLE, EVENT = 0, 1, 2  # processing order at equal timestamps
TABLE_NAMES = ("cycles", "measurements", "events", "signals")


class FeatureStream:
    """Online feature computation; ``build_features`` uses exactly this class."""

    def __init__(self):
        self.state = LineState()

    def on_event(self, event: Mapping):
        self.state.on_event(event)

    def on_measurement(self, measurement: Mapping):
        self.state.on_measurement(measurement)

    def on_cycle(self, cycle: Mapping, signals: Mapping[str, tuple[np.ndarray, float]]) -> dict:
        return self.state.on_cycle(cycle, cycle_signal_features(signals, cycle["signal_status"]))


def load_tables(data: str | Path | Mapping[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Tables from a ``curated/`` (or ``reference/``) directory, or a dict of frames."""
    if isinstance(data, Mapping):
        return {name: data[name] for name in TABLE_NAMES}
    from forge.ingest.store import open_store

    connection = open_store(data)
    try:
        return {name: connection.execute(f"SELECT * FROM {name}").df() for name in TABLE_NAMES}
    finally:
        connection.close()


def _signals_by_cycle(signals: pd.DataFrame) -> dict[str, dict[str, tuple[np.ndarray, float]]]:
    grouped: dict[str, dict[str, tuple[np.ndarray, float]]] = {}
    for cycle_id, channel, rate, values in zip(
        signals["cycle_id"],
        signals["channel"],
        signals["sample_rate_hz"],
        signals["values"],
        strict=True,
    ):
        grouped.setdefault(cycle_id, {})[channel] = (
            np.asarray(values, dtype=np.float64),
            float(rate),
        )
    return grouped


def message_order(tables: Mapping[str, pd.DataFrame]) -> list[tuple[int, int]]:
    """``(kind, row)`` pairs in availability order (time, then kind, then row)."""
    parts = [
        (tables["measurements"]["measured_ts"], MEASUREMENT),
        (tables["cycles"]["end_ts"], CYCLE),
        (tables["events"]["ts"], EVENT),
    ]
    frame = pd.concat(
        [
            pd.DataFrame({"ts": ts.to_numpy(), "kind": kind, "row": np.arange(len(ts))})
            for ts, kind in parts
        ],
        ignore_index=True,
    )
    frame = frame.sort_values(["ts", "kind", "row"], kind="stable")
    return list(zip(frame["kind"].tolist(), frame["row"].tolist(), strict=True))


def build_features(data) -> tuple[pd.DataFrame, FeatureMetadata]:
    """One row per cycle (identifiers + ``FEATURE_NAMES``), and the feature metadata."""
    tables = load_tables(data)
    records = {
        name: tables[name].to_dict("records") for name in ("cycles", "measurements", "events")
    }
    signals = _signals_by_cycle(tables["signals"])
    stream = FeatureStream()
    rows = []
    for kind, row in message_order(tables):
        if kind == MEASUREMENT:
            stream.on_measurement(records["measurements"][row])
        elif kind == EVENT:
            stream.on_event(records["events"][row])
        else:
            cycle = records["cycles"][row]
            rows.append(stream.on_cycle(cycle, signals.get(cycle["cycle_id"], {})))
    columns = [*ID_COLUMNS, *FEATURE_NAMES]
    features = pd.DataFrame(rows, columns=columns)
    if not features.empty:
        features["end_ts"] = pd.to_datetime(features["end_ts"], utc=True)
    features[list(FEATURE_NAMES)] = features[list(FEATURE_NAMES)].astype("float64")
    return features, FeatureMetadata()
