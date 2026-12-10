"""Validation, Parquet I/O and fingerprint of the curated tables.

``validate_table`` is strict: unknown columns, naive or non-UTC timestamps,
duplicated keys, out-of-range values, unknown enum values and NaN in a
non-nullable column are all rejected, every problem named by column. It
returns the canonical frame (contract column order, Arrow-normalised types),
the same frame that ``read_table`` returns after a Parquet round trip.
"""

import hashlib
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from forge.contracts.schema import DTYPES, SCHEMA_VERSION, Column, Table, get_table


class ContractError(ValueError):
    """A frame violates its table contract; ``errors`` lists every problem."""

    def __init__(self, table: str, errors: list[str]):
        self.table = table
        self.errors = errors
        super().__init__(f"Table {table!r} non conforme :\n" + "\n".join(f"- {e}" for e in errors))


def to_arrow_schema(name: str) -> pa.Schema:
    table = get_table(name)
    return pa.schema(
        [pa.field(c.name, DTYPES[c.dtype], nullable=c.nullable) for c in table.columns],
        metadata={"forge_table": name, "forge_schema_version": str(SCHEMA_VERSION)},
    )


def _is_missing(value) -> bool:
    if value is None or value is pd.NA or value is pd.NaT:
        return True
    return isinstance(value, float) and math.isnan(value)


def _check_column(column: Column, series: pd.Series) -> list[str]:
    name, dtype = column.name, series.dtype
    errors = []
    if column.dtype == "timestamp":
        if pd.api.types.is_datetime64_dtype(dtype) and not isinstance(dtype, pd.DatetimeTZDtype):
            return [f"{name}: horodatage sans fuseau ; UTC explicite requis"]
        if not isinstance(dtype, pd.DatetimeTZDtype):
            return [f"{name}: type {dtype} au lieu d'un horodatage UTC"]
        if str(dtype.tz) != "UTC":
            return [f"{name}: fuseau {dtype.tz} au lieu de UTC ; convertir avant validation"]
        missing = series.isna()
    elif column.dtype == "float64":
        if pd.api.types.is_bool_dtype(dtype) or not pd.api.types.is_numeric_dtype(dtype):
            return [f"{name}: type {dtype} au lieu de float64"]
        values = series.astype("float64")
        missing = values.isna()
        if not column.nullable and missing.any():
            errors.append(f"{name}: {int(missing.sum())} NaN/null interdit(s)")
        finite = values[~missing]
        if np.isinf(finite).any():
            errors.append(f"{name}: valeur infinie")
        finite = finite[np.isfinite(finite)]
        if column.min is not None and (finite < column.min).any():
            errors.append(f"{name}: valeur {finite.min()} hors bornes [{column.min}, {column.max}]")
        if column.max is not None and (finite > column.max).any():
            errors.append(f"{name}: valeur {finite.max()} hors bornes [{column.min}, {column.max}]")
        return errors
    elif column.dtype == "bool":
        if not pd.api.types.is_bool_dtype(dtype):
            return [f"{name}: type {dtype} au lieu de bool"]
        missing = series.isna()
    elif column.dtype == "string":
        missing = series.map(_is_missing).astype(bool)
        wrong = series[~missing].map(lambda v: not isinstance(v, str))
        if wrong.any():
            sample = series[~missing][wrong].iloc[0]
            return [f"{name}: valeur {sample!r} ({type(sample).__name__}) au lieu de str"]
        if column.enum is not None:
            unknown = sorted(set(series[~missing]) - set(column.enum))
            if unknown:
                errors.append(f"{name}: valeur(s) inconnue(s) {unknown} ; attendues {column.enum}")
    else:  # list_float32
        missing = series.map(_is_missing).astype(bool)
        for position, value in series[~missing].items():
            array = np.asarray(value)
            if array.ndim != 1 or array.size == 0 or not np.issubdtype(array.dtype, np.number):
                errors.append(f"{name}: ligne {position}, liste numérique non vide requise")
                break
            if not np.isfinite(array.astype("float64")).all():
                errors.append(f"{name}: ligne {position}, échantillon non fini")
                break
    if not column.nullable and missing.any():
        errors.append(f"{name}: {int(missing.sum())} valeur(s) nulle(s) interdite(s)")
    return errors


def _check_frame(table: Table, frame: pd.DataFrame) -> list[str]:
    errors = []
    expected = table.column_names
    missing = [c for c in expected if c not in frame.columns]
    unknown = [c for c in frame.columns if c not in expected]
    if missing:
        errors.append(f"colonne(s) manquante(s) : {missing}")
    if unknown:
        errors.append(f"colonne(s) inconnue(s) refusée(s) : {unknown}")
    if frame.columns.duplicated().any():
        errors.append(
            f"colonne(s) en double : {sorted(set(frame.columns[frame.columns.duplicated()]))}"
        )
        return errors
    for column in table.columns:
        if column.name in frame.columns:
            errors += _check_column(column, frame[column.name])
    if errors:
        return errors
    for columns, label in [(table.key, "clé"), *(((c,), "unicité") for c in table.unique)]:
        duplicated = frame.duplicated(subset=list(columns), keep=False)
        if duplicated.any():
            sample = frame.loc[duplicated, list(columns)].iloc[0].tolist()
            errors.append(f"{label} {list(columns)} dupliquée : {sample}")
    for before, after in table.ordered_pairs:
        bad = frame[before] > frame[after]
        if bad.any():
            errors.append(f"{before} > {after} sur {int(bad.sum())} ligne(s)")
    return errors


def _to_arrow(table: Table, frame: pd.DataFrame) -> pa.Table:
    try:
        return pa.Table.from_pandas(
            frame[table.column_names], schema=to_arrow_schema(table.name), preserve_index=False
        )
    except (pa.ArrowInvalid, pa.ArrowTypeError) as error:
        raise ContractError(table.name, [f"conversion Arrow impossible : {error}"]) from error


def _canonical(arrow: pa.Table) -> pd.DataFrame:
    return arrow.to_pandas()


def validate_table(name: str, frame: pd.DataFrame) -> pd.DataFrame:
    """Return the canonical frame or raise ``ContractError`` naming every problem."""
    table = get_table(name)
    errors = _check_frame(table, frame)
    if errors:
        raise ContractError(name, errors)
    return _canonical(_to_arrow(table, frame.reset_index(drop=True)))


def write_table(name: str, frame: pd.DataFrame, path: str | Path) -> Path:
    table = get_table(name)
    arrow = _to_arrow(table, validate_table(name, frame))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(arrow, path)
    return path


def read_table(name: str, path: str | Path) -> pd.DataFrame:
    """Read a Parquet file and validate it against its contract."""
    frame = pq.read_table(path).to_pandas()
    return validate_table(name, frame)


def _column_bytes(column: Column, array: pa.ChunkedArray) -> bytes:
    array = array.combine_chunks()
    valid = np.asarray(array.is_valid(), dtype=np.uint8).tobytes()
    if column.dtype == "string":
        parts = [
            b"\x00" if value is None else b"\x01" + len(raw).to_bytes(8, "little") + raw
            for value in array.to_pylist()
            for raw in [b"" if value is None else value.encode("utf-8")]
        ]
        return b"".join(parts)
    if column.dtype == "list_float32":
        lengths = np.asarray(pc.list_value_length(array).fill_null(0), dtype="<i8")
        values = np.asarray(array.flatten(), dtype="<f4")
        return valid + lengths.tobytes() + values.tobytes()
    numpy_type = {"float64": "<f8", "timestamp": "<i8", "bool": "u1"}[column.dtype]
    if column.dtype == "timestamp":
        array = array.cast(pa.int64())
    elif column.dtype == "bool":
        array = array.cast(pa.uint8())
    filled = np.asarray(array.fill_null(0), dtype=numpy_type)
    return valid + filled.tobytes()


def fingerprint(frame: pd.DataFrame, name: str) -> str:
    """SHA-256 of a canonical serialisation: rows sorted by key, contract column order."""
    table = get_table(name)
    arrow = _to_arrow(table, validate_table(name, frame))
    arrow = arrow.sort_by([(column, "ascending") for column in table.key])
    digest = hashlib.sha256(f"forge-contract:{name}:v{SCHEMA_VERSION}\n".encode())
    digest.update(arrow.num_rows.to_bytes(8, "little"))
    for column in table.columns:
        digest.update(f"{column.name}:{column.dtype}\n".encode())
        payload = _column_bytes(column, arrow.column(column.name))
        digest.update(len(payload).to_bytes(8, "little"))
        digest.update(payload)
    return digest.hexdigest()
