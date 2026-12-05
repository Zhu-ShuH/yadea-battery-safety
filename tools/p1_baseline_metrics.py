"""Offline P1 forecast metrics for label-eligible, 30-second fleet windows.

Each event needs at least one labeled positive window to enter the event
denominator. Lead time is measured at the first true-positive score boundary.
Rule ranking metrics use the rule's binary alert flag as a two-level score.
Undefined metrics are represented by JSON null.
"""

from collections import Counter
from math import floor, isfinite, sqrt
from statistics import fmean, median

SCORING_STEP_SECONDS = 30


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _ranking(labels, scores):
    """AUC with half credit for ties; AP integrates precision at recall steps."""
    groups = {}
    for label, score in zip(labels, scores):
        counts = groups.setdefault(score, [0, 0])
        counts[label] += 1

    positives = sum(labels)
    negatives = len(labels) - positives
    tp, fp = 0, 0
    concordant, ap_sum = 0.0, 0.0
    for score in sorted(groups, reverse=True):
        new_fp, new_tp = groups[score]
        concordant += new_fp * (tp + new_tp / 2)
        tp += new_tp
        fp += new_fp
        ap_sum += new_tp * (tp / (tp + fp))
    return _ratio(concordant, positives * negatives), _ratio(ap_sum, positives)


def _window_metrics(labels, predictions, scores):
    counts = Counter(zip(labels, predictions))
    tn, fp = counts[(0, 0)], counts[(0, 1)]
    fn, tp = counts[(1, 0)], counts[(1, 1)]
    auc, ap = _ranking(labels, scores)
    return {
        "n": len(labels), "positives": tp + fn, "negatives": tn + fp,
        "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "precision": _ratio(tp, tp + fp), "recall": _ratio(tp, tp + fn),
        "f1": _ratio(2 * tp, 2 * tp + fp + fn),
        "accuracy": _ratio(tp + tn, len(labels)),
        "no_skill_positive_rate": _ratio(tp + fn, len(labels)),
        "roc_auc": auc, "average_precision": ap,
    }


def _wilson95(hits, total):
    if not total:
        return None
    z = 1.959963984540054
    p = hits / total
    center = p + z * z / (2 * total)
    radius = z * sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return [max(0.0, (center - radius) / scale), min(1.0, (center + radius) / scale)]


def _event_metrics(rows, prediction_field):
    eligible, sessions = set(), set()
    earliest_hit = {}
    false_ends_by_session = {}
    for row in rows:
        session = row["replay_key"], row["battery_id"]
        sessions.add(session)
        if row["label_120s"]:
            key = (*session, int(row["event_seq"]))
            eligible.add(key)
            if row[prediction_field]:
                end = int(row["end_seq_excl"])
                earliest_hit[key] = min(end, earliest_hit.get(key, end))
        elif row[prediction_field]:
            false_ends_by_session.setdefault(session, set()).add(int(row["end_seq_excl"]))

    # A false-positive step begins an episode if its immediate predecessor
    # is missing or not a false positive in the same replay and battery.
    false_episodes = sum(
        (end - SCORING_STEP_SECONDS) not in ends
        for ends in false_ends_by_session.values()
        for end in ends
    )
    # Count the scoring stride exactly once per eligible row. Overlapping
    # feature history, forecast horizons and unevaluable time are excluded.
    scoring_hours = len(rows) * SCORING_STEP_SECONDS / 3600
    leads = sorted(key[-1] - end for key, end in earliest_hit.items())
    p10 = None
    if leads:
        # Linear interpolation between order statistics, matching NumPy's default.
        position = (len(leads) - 1) * 0.1
        lower = floor(position)
        upper = min(lower + 1, len(leads) - 1)
        p10 = leads[lower] + (position - lower) * (leads[upper] - leads[lower])
    return {
        "eligible_events": len(eligible), "hit_events": len(leads),
        "missed_events": len(eligible) - len(leads),
        "event_recall": _ratio(len(leads), len(eligible)),
        "event_recall_wilson95": _wilson95(len(leads), len(eligible)),
        "lead_median_s": median(leads) if leads else None, "lead_p10_s": p10,
        "false_positive_windows": sum(len(ends) for ends in false_ends_by_session.values()),
        "false_positive_sessions": len(false_ends_by_session), "evaluable_sessions": len(sessions),
        "evaluable_scoring_hours": scoring_hours, "false_alert_episodes": false_episodes,
        "false_alert_episodes_per_1000_evaluable_hours": _ratio(1000 * false_episodes, scoring_hours),
    }


def evaluate(rows):
    """Evaluate one split without joining rows from other splits or using future scores."""
    rows = list(rows)
    seen = set()
    for row in rows:
        key = (row["replay_key"], row["battery_id"], row["end_seq_excl"])
        if key in seen:
            raise ValueError(f"duplicate score window {key!r}")
        seen.add(key)
        for field in ("label_120s", "predicted", "rule_predicted"):
            if row[field] not in (0, 1):
                raise ValueError(f"{key!r}: {field} must be 0 or 1")
        for field in ("probability", "raw_probability"):
            value = row[field]
            if not isfinite(value) or not 0 <= value <= 1:
                raise ValueError(f"{key!r}: {field} must be a finite probability")
        if row["label_120s"] and (
            row["event_seq"] is None or not 0 < row["event_seq"] - row["end_seq_excl"] <= 120
        ):
            raise ValueError(f"{key!r}: positive label requires an anchor in the next 120 seconds")

    labels = [int(r["label_120s"]) for r in rows]
    predictions = [int(r["predicted"]) for r in rows]
    rules = [int(r["rule_predicted"]) for r in rows]
    calibrated = [float(r["probability"]) for r in rows]
    window = _window_metrics(labels, predictions, calibrated)
    for metric, field in (("brier", "probability"), ("raw_brier", "raw_probability")):
        window[metric] = fmean((float(r[field]) - r["label_120s"]) ** 2 for r in rows) if rows else None
    return {
        "window": window, "event": _event_metrics(rows, "predicted"),
        "rule_window": _window_metrics(labels, rules, rules),
        "rule_event": _event_metrics(rows, "rule_predicted"),
    }
