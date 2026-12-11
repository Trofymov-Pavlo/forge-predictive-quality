"""Evaluation protocol: splits, metrics, block bootstrap, leakage guards, reports."""

from forge.evaluation.leakage import (
    LeakageError,
    assert_asof_invariant,
    label_shuffle_check,
    optimism_report,
)
from forge.evaluation.metrics import (
    block_bootstrap_ci,
    classification_metrics,
    regression_metrics,
)
from forge.evaluation.reports import read_report, report_table, write_report
from forge.evaluation.splits import (
    SplitError,
    assert_disjoint,
    bounds_from_manifest,
    group_split,
    temporal_split,
)

__all__ = [
    "LeakageError",
    "SplitError",
    "assert_asof_invariant",
    "assert_disjoint",
    "block_bootstrap_ci",
    "bounds_from_manifest",
    "classification_metrics",
    "group_split",
    "label_shuffle_check",
    "optimism_report",
    "read_report",
    "regression_metrics",
    "report_table",
    "temporal_split",
    "write_report",
]
