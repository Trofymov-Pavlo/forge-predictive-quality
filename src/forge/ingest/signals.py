"""Acquisition files (.npz, int16 counts) -> ``signals`` rows and per-cycle status.

Value = ``counts × scale_per_count`` converted to the contract unit (kW -> W),
then float32. A channel whose samples are all equal (frozen sensor) or that
reaches ± full scale (saturating spike) makes the cycle ``degraded``; a cycle
absent from every acquisition file is ``missing``.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

CHANNELS = {"spindle_power": ("spindle_power_w", "W"), "vibration": ("vib_accel_g", "g")}
UNIT_TO_CONTRACT = {("W", "W"): 1.0, ("kW", "W"): 1000.0, ("g", "g"): 1.0}


@dataclass
class AcquisitionFile:
    machine_id: str
    local_date: str
    cycle_ids: list[str]
    rows: list[dict]  # signals rows, one per cycle and channel
    status: dict[str, str]  # cycle_id -> ok | degraded


def read_acquisition(path: Path) -> AcquisitionFile:
    with np.load(path, allow_pickle=False) as archive:
        header = json.loads(str(archive["header"]))
        if header.get("format") != "forge-sim-acquisition" or header.get("format_version") != 1:
            raise ValueError(f"{path}: format d'acquisition non géré {header.get('format')!r}")
        machine = header["machine"]
        numbers = archive["cycle_no"].astype(np.int64)
        cycle_ids = [f"{machine}-{int(n):07d}" for n in numbers]
        rows, degraded = [], set()
        for raw_name, spec in header["channels"].items():
            if raw_name not in CHANNELS:
                raise ValueError(f"{path}: voie inconnue {raw_name!r}")
            channel, contract_unit = CHANNELS[raw_name]
            factor = UNIT_TO_CONTRACT.get((spec["unit"], contract_unit))
            if factor is None:
                raise ValueError(
                    f"{path}: unité {spec['unit']!r} non convertible en {contract_unit}"
                )
            scale = spec["scale_per_count"] * factor
            counts = archive[f"{raw_name}_counts"]
            offsets = archive[f"{raw_name}_offsets"]
            full = spec["full_scale_counts"]
            for i, cycle_id in enumerate(cycle_ids):
                chunk = counts[offsets[i] : offsets[i + 1]]
                if chunk.size == 0:
                    continue
                if (chunk == chunk[0]).all() or (np.abs(chunk.astype(np.int32)) >= full).any():
                    degraded.add(cycle_id)
                rows.append(
                    {
                        "cycle_id": cycle_id,
                        "channel": channel,
                        "sample_rate_hz": float(spec["sample_rate_hz"]),
                        "values": (chunk.astype(np.float64) * scale).astype(np.float32),
                    }
                )
    status = {c: ("degraded" if c in degraded else "ok") for c in cycle_ids}
    return AcquisitionFile(machine, header["local_date"], cycle_ids, rows, status)


def rows_frame(rows: list[dict]) -> pd.DataFrame:
    frame = pd.DataFrame(rows, columns=["cycle_id", "channel", "sample_rate_hz", "values"])
    return frame.sort_values(["cycle_id", "channel"], kind="stable").reset_index(drop=True)
