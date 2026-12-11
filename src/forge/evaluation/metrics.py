"""Metrics and block-bootstrap confidence intervals, in numpy (checked against scikit-learn).

Scores are ranking scores: nothing here assumes they are calibrated
probabilities, except the Brier score, which measures exactly that.
"""

from collections.abc import Callable, Mapping

import numpy as np

from forge.evaluation.thresholds import confusion


def _arrays(*values):
    arrays = [np.asarray(v, dtype=float) for v in values]
    if len({a.shape for a in arrays}) != 1 or arrays[0].ndim != 1 or arrays[0].size == 0:
        raise ValueError("tableaux 1D non vides et de même taille requis")
    if not all(np.isfinite(a).all() for a in arrays):
        raise ValueError("valeurs finies requises")
    return arrays


# ------------------------------------------------------------------ regression


def _regression(y_true, y_pred) -> dict:
    error = y_pred - y_true
    return {
        "n": int(error.size),
        "mae": float(np.mean(np.abs(error))),
        "rmse": float(np.sqrt(np.mean(error**2))),
        "bias": float(np.mean(error)),  # prediction − truth, same unit (µm)
    }


def regression_metrics(y_true, y_pred, groups=None) -> dict:
    """MAE, RMSE, bias (pred − true), overall and per group (machine, case...)."""
    y_true, y_pred = _arrays(y_true, y_pred)
    result = _regression(y_true, y_pred)
    if groups is not None:
        groups = np.asarray(groups)
        result["by_group"] = {
            str(g): _regression(y_true[groups == g], y_pred[groups == g]) for g in np.unique(groups)
        }
    return result


# ------------------------------------------------------------------ classification


def average_precision(y_true, scores) -> float:
    """Area under the precision-recall curve, step-wise (scikit-learn definition)."""
    y_true, scores = _arrays(y_true, scores)
    positives = y_true.sum()
    if positives == 0:
        raise ValueError("aucun positif : PR-AUC indéfinie")
    order = np.argsort(-scores, kind="mergesort")
    y_sorted, s_sorted = y_true[order], scores[order]
    distinct = np.r_[np.flatnonzero(np.diff(s_sorted)), y_sorted.size - 1]
    tp = np.cumsum(y_sorted)[distinct]
    fp = distinct + 1 - tp
    precision = tp / (tp + fp)
    recall = tp / positives
    return float(np.sum(np.diff(np.r_[0.0, recall]) * precision))


def recall_at_fpr(y_true, scores, max_fpr: float) -> dict:
    """Best recall with a false-alarm rate ≤ ``max_fpr``, alerting on ``score ≥ threshold``."""
    y_true, scores = _arrays(y_true, scores)
    best = {"threshold": float("inf"), "recall": 0.0, "false_positive_rate": 0.0}
    negatives, positives = (y_true == 0).sum(), (y_true == 1).sum()
    for threshold in np.unique(scores)[::-1]:
        alert = scores >= threshold
        fpr = (alert & (y_true == 0)).sum() / negatives if negatives else 0.0
        if fpr > max_fpr:
            break
        recall = (alert & (y_true == 1)).sum() / positives if positives else 0.0
        best = {
            "threshold": float(threshold),
            "recall": float(recall),
            "false_positive_rate": float(fpr),
        }
    return best


def recall_at_budget(y_true, scores, alert_fraction: float) -> dict:
    """Recall when at most ``alert_fraction`` of the items may be alerted (ties not split)."""
    y_true, scores = _arrays(y_true, scores)
    budget = int(np.floor(alert_fraction * y_true.size))
    best = {"threshold": float("inf"), "recall": 0.0, "alerts": 0}
    positives = (y_true == 1).sum()
    for threshold in np.unique(scores)[::-1]:
        alert = scores >= threshold
        if alert.sum() > budget:
            break
        recall = (alert & (y_true == 1)).sum() / positives if positives else 0.0
        best = {"threshold": float(threshold), "recall": float(recall), "alerts": int(alert.sum())}
    return best


def classification_metrics(
    y_true,
    scores,
    *,
    max_fpr: float = 0.05,
    alert_fraction: float = 0.10,
    threshold: float | None = None,
    costs: Mapping[str, float] | None = None,
) -> dict:
    """PR-AUC, recall at a fixed false-alarm rate and at a fixed alert budget, Brier.

    With ``threshold`` (chosen on validation): confusion counts from
    ``thresholds.confusion`` and, with ``costs`` (``false_negative``,
    ``false_positive``), the hypothetical cost of that policy.
    """
    y_true, scores = _arrays(y_true, scores)
    if not set(np.unique(y_true)) <= {0.0, 1.0}:
        raise ValueError("étiquettes binaires requises")
    result = {
        "n": int(y_true.size),
        "positives": int(y_true.sum()),
        "prevalence": float(y_true.mean()),
        "pr_auc": average_precision(y_true, scores),
        "recall_at_fpr": {"max_fpr": max_fpr, **recall_at_fpr(y_true, scores, max_fpr)},
        "recall_at_budget": {
            "alert_fraction": alert_fraction,
            **recall_at_budget(y_true, scores, alert_fraction),
        },
    }
    if ((scores >= 0) & (scores <= 1)).all():
        result["brier"] = float(np.mean((scores - y_true) ** 2))
    if threshold is not None:
        counts = confusion(y_true.astype(int).tolist(), scores.tolist(), threshold)
        result["at_threshold"] = {"threshold": threshold, **counts}
        if costs is not None:
            result["at_threshold"]["hypothetical_cost"] = float(
                counts["fn"] * costs["false_negative"] + counts["fp"] * costs["false_positive"]
            )
    return result


# ------------------------------------------------------------------ bootstrap


def block_bootstrap_ci(
    statistic: Callable[..., float],
    arrays: Mapping[str, np.ndarray],
    blocks,
    n_boot: int = 1000,
    level: float = 0.95,
    seed: int = 0,
) -> dict:
    """Percentile interval of ``statistic(**arrays)`` resampling whole blocks.

    ``blocks`` gives each row its block: a day or a shift for time series
    (rows of one block stay together, so autocorrelation is kept), a file for
    BOSCH, a case for NASA. Blocks are drawn with replacement until as many
    blocks as observed. With one row per block it is the ordinary bootstrap.
    """
    blocks = np.asarray(blocks)
    columns = {k: np.asarray(v) for k, v in arrays.items()}
    if any(c.shape[0] != blocks.shape[0] for c in columns.values()):
        raise ValueError("arrays et blocks doivent avoir la même longueur")
    labels, inverse = np.unique(blocks, return_inverse=True)
    if labels.size < 2:
        raise ValueError("au moins deux blocs requis")
    order = np.argsort(inverse, kind="stable")  # rows grouped by block
    sizes = np.bincount(inverse, minlength=labels.size)
    starts = np.r_[0, np.cumsum(sizes)[:-1]]
    rng = np.random.default_rng(seed)
    estimate = float(statistic(**columns))
    replicates = np.empty(n_boot)
    for i in range(n_boot):
        drawn = rng.integers(0, labels.size, labels.size)
        lengths = sizes[drawn]
        offsets = np.arange(lengths.sum()) - np.repeat(np.cumsum(lengths) - lengths, lengths)
        rows = order[np.repeat(starts[drawn], lengths) + offsets]
        replicates[i] = statistic(**{k: v[rows] for k, v in columns.items()})
    alpha = (1 - level) / 2
    low, high = np.nanquantile(replicates, [alpha, 1 - alpha])
    return {
        "estimate": estimate,
        "low": float(low),
        "high": float(high),
        "level": level,
        "n_boot": n_boot,
        "blocks": int(labels.size),
        "seed": seed,
    }
