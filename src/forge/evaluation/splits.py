"""Partitions that cannot leak: temporal blocks (SIM) and groups (NASA cases, BOSCH files).

Order of use, fixed by docs/PROTOCOL.md: ``train`` fits, ``validation`` chooses
models, hyper-parameters and thresholds, ``calibration`` sets conformal
quantiles, ``test`` is evaluated once.
"""

from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd

PARTITIONS = ("train", "validation", "calibration", "test")
EMBARGO = "embargo"  # rows dropped at a boundary
NO_EMBARGO = pd.Timedelta(0)


class SplitError(ValueError):
    """Partitions overlap, are out of order or cannot be built."""


def bounds_from_manifest(manifest: Mapping) -> dict[str, tuple[pd.Timestamp, pd.Timestamp]]:
    """``manifest["splits"]`` (C03) -> ``{name: (start_utc, end_utc)}``, half-open, in order."""
    splits = manifest["splits"]
    bounds = {}
    for name in PARTITIONS:
        if name not in splits:
            raise SplitError(f"partition {name!r} absente du manifeste")
        bounds[name] = (
            pd.Timestamp(splits[name]["start_utc"]),
            pd.Timestamp(splits[name]["end_utc"]),
        )
    _check_ordered(bounds)
    return bounds


def _check_ordered(bounds: Mapping[str, tuple]):
    previous_end = None
    for name, (start, end) in bounds.items():
        if start.tzinfo is None or end.tzinfo is None:
            raise SplitError(f"{name} : bornes sans fuseau ; UTC explicite requis")
        if end <= start:
            raise SplitError(f"{name} : fin {end} avant début {start}")
        if previous_end is not None and start < previous_end:
            raise SplitError(f"{name} commence avant la fin de la partition précédente")
        previous_end = end


def temporal_split(
    times: pd.Series,
    bounds: Mapping[str, tuple[pd.Timestamp, pd.Timestamp]],
    embargo: pd.Timedelta = NO_EMBARGO,
) -> pd.Series:
    """Partition label of each timestamp (``end_ts`` for cycles).

    A row belongs to the half-open block ``[start, end)`` that contains it.
    ``embargo`` drops the rows of the first ``embargo`` of every block after
    the first one (label ``"embargo"``), so that labels made available late
    (a measurement arriving after the boundary) cannot link two partitions.
    Rows outside every block get ``None``.
    """
    _check_ordered(bounds)
    if times.dt.tz is None:
        raise SplitError("horodatages sans fuseau ; UTC explicite requis")
    labels = pd.Series(None, index=times.index, dtype="object")
    for position, (name, (start, end)) in enumerate(bounds.items()):
        inside = (times >= start) & (times < end)
        labels[inside] = name
        if position > 0 and embargo > NO_EMBARGO:
            labels[inside & (times < start + embargo)] = EMBARGO
    return labels


def group_split(
    groups: pd.Series,
    fractions: Mapping[str, float] | None = None,
    assignment: Mapping[object, str] | None = None,
    seed: int = 0,
) -> pd.Series:
    """Partition label of each row from its group (NASA case, BOSCH file or machine).

    Either an explicit ``assignment`` (group -> partition), or ``fractions`` of
    the distinct groups, shuffled with ``seed``. A group never spans two
    partitions.
    """
    unique = pd.Index(groups.unique()).sort_values()
    if (fractions is None) == (assignment is None):
        raise SplitError("donner fractions ou assignment, pas les deux")
    if assignment is not None:
        missing = [g for g in unique if g not in assignment]
        if missing:
            raise SplitError(f"groupes sans partition : {missing[:5]}")
        mapping = dict(assignment)
    else:
        total = sum(fractions.values())
        if not np.isclose(total, 1.0) or any(f < 0 for f in fractions.values()):
            raise SplitError(f"fractions invalides (somme {total})")
        order = np.random.default_rng(seed).permutation(len(unique))
        counts = np.floor(np.array(list(fractions.values())) * len(unique)).astype(int)
        counts[np.argmax(list(fractions.values()))] += len(unique) - counts.sum()
        mapping, cursor = {}, 0
        for name, count in zip(fractions, counts, strict=True):
            for index in order[cursor : cursor + count]:
                mapping[unique[index]] = name
            cursor += count
    return groups.map(mapping)


def assert_disjoint(
    partitions: Mapping[str, pd.DataFrame],
    keys: Sequence[str] = ("cycle_id", "part_id"),
    time_column: str | None = None,
    group_column: str | None = None,
):
    """Raise ``SplitError`` if partitions share a key, a group or a time interval.

    With ``time_column``, partitions are taken in the given order and each one
    must start strictly after the previous one ends.
    """
    names = list(partitions)
    problems = []
    for column in [*keys, *([group_column] if group_column else [])]:
        seen: dict = {}
        for name in names:
            frame = partitions[name]
            if column not in frame.columns:
                continue
            for value in pd.unique(frame[column].dropna()):
                if value in seen and seen[value] != name:
                    problems.append(f"{column}={value!r} dans {seen[value]} et {name}")
                    break
                seen.setdefault(value, name)
    if time_column:
        previous = None
        for name in names:
            frame = partitions[name]
            if frame.empty:
                continue
            start, end = frame[time_column].min(), frame[time_column].max()
            if previous is not None and start <= previous[1]:
                problems.append(
                    f"{name} commence ({start}) avant la fin de {previous[0]} ({previous[1]})"
                )
            previous = (name, end)
    if problems:
        raise SplitError("partitions non disjointes : " + " ; ".join(problems[:10]))


def split_frame(frame: pd.DataFrame, labels: pd.Series) -> dict[str, pd.DataFrame]:
    """``{partition: rows}`` in protocol order, embargo and unassigned rows dropped."""
    present = [p for p in PARTITIONS if (labels == p).any()]
    others = sorted(set(labels.dropna()) - set(PARTITIONS) - {EMBARGO})
    return {name: frame[labels == name] for name in [*present, *others]}
