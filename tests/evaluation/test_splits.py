"""Splits: manifest blocks, embargo, groups, refusal of overlaps."""

import pandas as pd
import pytest

from forge.config import load_scenario
from forge.evaluation.splits import (
    EMBARGO,
    SplitError,
    assert_disjoint,
    bounds_from_manifest,
    group_split,
    split_frame,
    temporal_split,
)
from forge.sim.line import split_bounds

from .synthetic import ROOT, cycles_frame


@pytest.fixture
def manifest():
    scenario = load_scenario(ROOT / "configs/scenarios/demo.yaml")
    return {"splits": split_bounds(scenario)}


def test_manifest_blocks_follow_protocol_order(manifest):
    bounds = bounds_from_manifest(manifest)
    assert list(bounds) == ["train", "validation", "calibration", "test"]
    # demo crosses the October DST change: blocks start at local midnight.
    assert bounds["calibration"][0] == pd.Timestamp("2026-10-25T23:00:00Z")
    assert bounds["train"][0] == pd.Timestamp("2026-10-18T22:00:00Z")


def test_temporal_split_assigns_every_cycle_once(manifest):
    cycles = cycles_frame(start="2026-10-19T04:00:00Z", days=10)
    labels = temporal_split(cycles["end_ts"], bounds_from_manifest(manifest))
    parts = split_frame(cycles, labels)
    assert set(parts) == {"train", "validation", "calibration", "test"}
    assert sum(len(p) for p in parts.values()) == len(cycles)
    assert_disjoint(parts, time_column="end_ts")


def test_embargo_drops_rows_after_each_boundary(manifest):
    cycles = cycles_frame(start="2026-10-19T04:00:00Z", days=10)
    bounds = bounds_from_manifest(manifest)
    labels = temporal_split(cycles["end_ts"], bounds, embargo=pd.Timedelta(hours=7))
    embargoed = cycles.loc[labels == EMBARGO, "end_ts"]
    assert len(embargoed) > 0
    for name in ("validation", "calibration", "test"):
        start = bounds[name][0]
        part = cycles.loc[labels == name, "end_ts"]
        assert part.empty or part.min() >= start + pd.Timedelta(hours=7)
    assert (labels[cycles["end_ts"] < bounds["validation"][0]] == "train").all()


def test_overlapping_or_naive_bounds_refused():
    t = pd.Timestamp
    with pytest.raises(SplitError, match="avant la fin"):
        temporal_split(
            pd.Series([t("2026-01-01T10:00Z")]),
            {
                "train": (t("2026-01-01T00:00Z"), t("2026-01-03T00:00Z")),
                "test": (t("2026-01-02T00:00Z"), t("2026-01-04T00:00Z")),
            },
        )
    with pytest.raises(SplitError, match="fuseau"):
        temporal_split(
            pd.Series([t("2026-01-01T10:00Z")]),
            {"train": (t("2026-01-01"), t("2026-01-02"))},
        )


def test_assert_disjoint_refuses_shared_keys_groups_and_times():
    cycles = cycles_frame(start="2026-03-02T05:00:00Z", days=2)
    first, second = cycles.iloc[:100], cycles.iloc[100:200]
    assert_disjoint({"train": first, "test": second}, time_column="end_ts")
    with pytest.raises(SplitError, match="cycle_id"):
        assert_disjoint({"train": first, "test": cycles.iloc[99:200]})
    with pytest.raises(SplitError, match="avant la fin"):
        assert_disjoint({"train": second, "test": first}, keys=(), time_column="end_ts")
    with pytest.raises(SplitError, match="machine_id"):
        assert_disjoint({"train": first, "test": second}, keys=(), group_column="machine_id")


def test_group_split_keeps_groups_whole_and_is_deterministic():
    groups = pd.Series([f"case-{i // 7}" for i in range(16 * 7)])
    labels = group_split(groups, fractions={"train": 0.5, "validation": 0.25, "test": 0.25}, seed=3)
    again = group_split(groups, fractions={"train": 0.5, "validation": 0.25, "test": 0.25}, seed=3)
    assert labels.equals(again)
    assert (
        groups.groupby(labels).nunique() == pd.Series({"test": 4, "train": 8, "validation": 4})
    ).all()
    frame = pd.DataFrame({"case": groups})
    assert_disjoint(split_frame(frame, labels), keys=(), group_column="case")
    explicit = group_split(
        groups, assignment={g: "test" if g == "case-0" else "train" for g in groups.unique()}
    )
    assert set(explicit[groups == "case-0"]) == {"test"}
    with pytest.raises(SplitError, match="sans partition"):
        group_split(groups, assignment={"case-0": "train"})
