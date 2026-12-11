"""DuckDB views over the curated Parquet files, and an as-of join example.

``open_store(curated_dir)`` returns an in-memory DuckDB connection with the
views ``cycles``, ``signals``, ``measurements`` and ``events`` (contract
columns only; the Parquet files are read in place, nothing is copied).
"""

from pathlib import Path

import duckdb
import pandas as pd

from forge.contracts import TABLES


def _columns(name: str) -> str:
    return ", ".join(f'"{c}"' for c in TABLES[name].column_names)


def open_store(curated_dir: str | Path) -> duckdb.DuckDBPyConnection:
    root = Path(curated_dir).resolve()
    connection = duckdb.connect()
    connection.execute("SET TimeZone = 'UTC'")
    for name in ("cycles", "measurements", "events"):
        path = root / f"{name}.parquet"
        if not path.is_file():
            raise FileNotFoundError(f"table curated absente : {path}")
        connection.execute(
            f"CREATE VIEW {name} AS SELECT {_columns(name)} FROM read_parquet('{path.as_posix()}')"
        )
    pattern = (root / "signals" / "*" / "*" / "*.parquet").as_posix()
    if list((root / "signals").glob("*/*/*.parquet")):
        connection.execute(
            f"CREATE VIEW signals AS SELECT {_columns('signals')} "
            f"FROM read_parquet('{pattern}', hive_partitioning = true)"
        )
    else:
        connection.execute(
            "CREATE VIEW signals AS SELECT NULL::VARCHAR AS cycle_id, NULL::VARCHAR AS channel, "
            'NULL::DOUBLE AS sample_rate_hz, NULL::FLOAT[] AS "values" WHERE false'
        )
    return connection


AS_OF_QUERY = """
WITH available AS (
    SELECT m.measurement_id, m.measured_ts, m.bore_dev_um, c.machine_id
    FROM measurements m JOIN cycles c USING (cycle_id)
    WHERE m.gauge_status = 'ok'
)
SELECT c.cycle_id, c.machine_id, c.end_ts,
       a.measurement_id AS last_measurement_id,
       a.measured_ts AS last_measured_ts,
       a.bore_dev_um AS last_bore_dev_um
FROM cycles c
ASOF LEFT JOIN available a
  ON c.machine_id = a.machine_id AND a.measured_ts <= c.end_ts
ORDER BY c.machine_id, c.end_ts, c.cycle_id
"""


def cycles_with_last_available_measurement(connection) -> pd.DataFrame:
    """For each cycle, the last valid measurement of its machine available at ``end_ts``.

    As-of rule: a measurement counts from its availability time ``measured_ts``,
    never from the production time of the measured part.
    """
    return connection.execute(AS_OF_QUERY).df()
