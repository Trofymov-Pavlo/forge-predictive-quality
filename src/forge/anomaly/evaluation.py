"""Thresholds from validation normals only, then metrics on test. Shared by BOSCH and SIM."""

import numpy as np

from forge.evaluation.metrics import average_precision, block_bootstrap_ci, recall_at_fpr

FALSE_ALARM_LEVELS = (0.01, 0.05)


def thresholds_from_normals(scores, levels=FALSE_ALARM_LEVELS) -> dict[float, float]:
    """``{false-alarm level: threshold}``: alert when the score is above it."""
    scores = np.asarray(scores, dtype=float)
    scores = scores[np.isfinite(scores)]
    if scores.size < 20:
        raise ValueError("au moins 20 scores normaux requis pour fixer un seuil")
    return {level: float(np.quantile(scores, 1 - level, method="higher")) for level in levels}


def _ci(statistic, arrays, blocks, n_boot, seed) -> dict:
    def safe(**drawn):
        try:
            return statistic(**drawn)
        except (ValueError, ZeroDivisionError):
            return np.nan

    result = block_bootstrap_ci(safe, arrays, blocks, n_boot=n_boot, seed=seed)
    return {k: result[k] for k in ("estimate", "low", "high")}


def _share(alert, mask) -> float:
    if not mask.sum():
        raise ZeroDivisionError
    return float(alert[mask].mean())


def evaluate_scores(y, scores, thresholds, blocks, n_boot: int = 1000, seed: int = 0) -> dict:
    """PR-AUC, then recall and realised false-alarm rate at each fixed threshold.

    ``recall_at_test_fpr`` picks its threshold on the evaluated rows: it describes
    the ranking, it is not an operating point one could have set in advance.
    """
    y, scores, blocks = np.asarray(y, int), np.asarray(scores, float), np.asarray(blocks)
    known = np.isfinite(scores)
    y, scores, blocks = y[known], scores[known], blocks[known]
    result = {
        "n": int(y.size),
        "positives": int(y.sum()),
        "prevalence": float(y.mean()),
        "unscored": int((~known).sum()),
    }
    if not y.sum() or y.sum() == y.size:
        return result
    arrays = {"y": y, "s": scores}
    result["pr_auc"] = _ci(lambda y, s: average_precision(y, s), arrays, blocks, n_boot, seed)
    result["at_thresholds"] = {
        f"{level:.0%}": {
            "threshold": threshold,
            "recall": _ci(
                lambda y, s, t=threshold: _share(s > t, y == 1), arrays, blocks, n_boot, seed
            ),
            "false_alarm_rate": _ci(
                lambda y, s, t=threshold: _share(s > t, y == 0), arrays, blocks, n_boot, seed
            ),
        }
        for level, threshold in thresholds.items()
    }
    result["recall_at_test_fpr"] = {
        f"{level:.0%}": recall_at_fpr(y, scores, level)["recall"] for level in thresholds
    }
    return result


def table_row(label: str, result: dict) -> dict:
    """One flat line of the comparison table."""

    def cell(ci):
        return f"{ci['estimate']:.2f} [{ci['low']:.2f} ; {ci['high']:.2f}]"

    row = {"méthode": label, "n": result["n"], "anomalies": result["positives"]}
    row["hasard (PR-AUC)"] = f"{result['prevalence']:.2f}"
    if "pr_auc" in result:
        row["PR-AUC"] = cell(result["pr_auc"])
        for level, point in result["at_thresholds"].items():
            row[f"rappel (seuil {level} FA)"] = cell(point["recall"])
            row[f"FA réalisées (seuil {level})"] = cell(point["false_alarm_rate"])
    return row
