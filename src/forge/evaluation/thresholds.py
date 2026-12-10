"""Metrics and threshold policy independent of model libraries."""

import math

NO_ALERT_THRESHOLD = math.nextafter(1.0, math.inf)


def confusion(y_true, scores, threshold):
    if not 0 <= threshold <= NO_ALERT_THRESHOLD:
        raise ValueError("Seuil invalide : [0, 1] ou sentinelle de désactivation requise.")
    if len(y_true) != len(scores) or not len(y_true):
        raise ValueError("Tailles invalides.")
    tn = fp = fn = tp = 0
    for actual, score in zip(y_true, scores, strict=True):
        if actual not in (0, 1) or not math.isfinite(float(score)) or not 0 <= score <= 1:
            raise ValueError("Labels binaires et scores finis dans [0, 1] requis.")
        predicted = score >= threshold
        tp += int(actual == 1 and predicted)
        fn += int(actual == 1 and not predicted)
        fp += int(actual == 0 and predicted)
        tn += int(actual == 0 and not predicted)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {
        "tn": tn,
        "fp": fp,
        "fn": fn,
        "tp": tp,
        "precision": precision,
        "recall": recall,
        "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
        "false_positive_rate": fp / (fp + tn) if fp + tn else 0.0,
        "alert_rate": (tp + fp) / len(y_true),
    }


def choose_threshold(y_true, scores, false_negative_cost=10.0, false_positive_cost=1.0):
    """Minimize a hypothetical cost on VALIDATION, never on held-out test labels."""
    if (
        not math.isfinite(false_negative_cost)
        or not math.isfinite(false_positive_cost)
        or false_negative_cost <= 0
        or false_positive_cost <= 0
    ):
        raise ValueError("Les coûts doivent être finis et strictement positifs.")
    initial = confusion(y_true, scores, 0.0)  # Validate inputs once, before sorting.
    candidates = sorted({0.0, 1.0, NO_ALERT_THRESHOLD, *(float(s) for s in scores)})
    ordered = sorted(zip(scores, y_true, strict=True))
    false_positives, false_negatives, cursor = initial["fp"], 0, 0
    best = None
    for threshold in candidates:
        while cursor < len(ordered) and ordered[cursor][0] < threshold:
            label = ordered[cursor][1]
            false_positives -= int(label == 0)
            false_negatives += int(label == 1)
            cursor += 1
        cost = false_negatives * false_negative_cost + false_positives * false_positive_cost
        key = (cost, false_positives, -threshold)
        if best is None or key < best[0]:
            best = (key, threshold)
    return best[1]
