"""Valid frames for every table, built from the contract itself."""

import numpy as np
import pandas as pd
from hypothesis import strategies as st

from forge.contracts import TABLES


def _value(column, row: int):
    if column.enum:
        return column.enum[row % len(column.enum)]
    if column.dtype == "string":
        return f"{column.name}-{row:04d}"
    if column.dtype == "bool":
        return row % 2 == 0
    if column.dtype == "timestamp":
        offset = 60 if column.name == "end_ts" else 0
        return pd.Timestamp("2026-03-02T05:00:00Z") + pd.Timedelta(seconds=120 * row + offset)
    if column.dtype == "list_float32":
        return np.linspace(0, 1, 5 + row, dtype="float32")
    low = column.min if column.min is not None else -10.0
    high = column.max if column.max is not None else 10.0
    return low + (high - low) * ((row % 7) + 1) / 9


def valid_frame(name: str, rows: int = 4) -> pd.DataFrame:
    table = TABLES[name]
    return pd.DataFrame(
        {c.name: [_value(c, row) for row in range(rows)] for c in table.columns}
    ).astype({c.name: "datetime64[us, UTC]" for c in table.columns if c.dtype == "timestamp"})


def _column_strategy(column, rows: int, key_like: bool):
    if key_like:
        return st.just([f"{column.name}-{row:04d}" for row in range(rows)])
    if column.enum:
        element = st.sampled_from(column.enum)
    elif column.dtype == "string":
        element = st.text(min_size=0, max_size=12)
    elif column.dtype == "bool":
        element = st.booleans()
    elif column.dtype == "timestamp":
        element = st.integers(1_700_000_000_000_000, 1_900_000_000_000_000)
    elif column.dtype == "list_float32":
        element = st.lists(st.floats(-1e6, 1e6, width=32, allow_nan=False), min_size=1, max_size=8)
    else:
        element = st.floats(
            column.min if column.min is not None else -1e6,
            column.max if column.max is not None else 1e6,
            allow_nan=False,
        )
    if column.nullable:
        element = st.one_of(st.none(), element)
    return st.lists(element, min_size=rows, max_size=rows)


@st.composite
def frames(draw, name: str):
    table = TABLES[name]
    rows = draw(st.integers(1, 6))
    unique = set(table.key) | set(table.unique)
    data = {}
    for column in table.columns:
        values = draw(
            _column_strategy(
                column, rows, column.name in unique and column.dtype == "string" and not column.enum
            )
        )
        if column.dtype == "timestamp":
            values = pd.to_datetime(values, unit="us", utc=True)
        elif column.dtype == "float64":
            values = pd.array([np.nan if v is None else v for v in values], dtype="float64")
        elif column.dtype == "list_float32":
            values = [np.asarray(v, dtype="float32") for v in values]
        data[column.name] = values
    frame = pd.DataFrame(data)
    for before, after in table.ordered_pairs:
        frame[after] = frame[[before, after]].max(axis=1)
    return frame
