"""Offline metrics. This module alone uses injection labels for evaluation."""

from statistics import mean

from . import engine


def _round_mean(values):
    return round(mean(values), 1) if values else None


def severe_event_times(scenario, seed):
    """Independent first severe-event anchors, for retrospective labels only."""
    return {battery: label["severe_seq"] for battery, label in engine.truth(scenario, seed).items()}


def scenario_labels(scenario, seed):
    """Read simulation labels solely for the retrospective rule experiment."""
    return engine.truth(scenario, seed)


def run_metrics(scenario, seed, rule_version):
    labels = engine.truth(scenario, seed)
    alerts = {}
    for pack in engine.packs(scenario):
        battery_id = pack["battery_id"]
        prior = None
        for index in range(engine.TOTAL_WINDOWS):
            window, _, prior, severity = engine.evaluate_window(
                scenario, seed, battery_id, index, prior, rule_version
            )
            if severity:
                alerts.setdefault(battery_id, {"first": window["end_seq"], "red": None})
            if severity == "red" and alerts[battery_id]["red"] is None:
                alerts[battery_id]["red"] = window["end_seq"]
    found = {key for key, label in labels.items()
             if alerts.get(key, {}).get("red") is not None and alerts[key]["red"] >= label["onset_seq"]}
    delays = [alerts[key]["red"] - labels[key]["onset_seq"] for key in found]
    leads = [labels[key]["severe_seq"] - alerts[key]["first"]
             for key in found if labels[key].get("severe_seq") is not None]
    false_packs = {key for key, alert in alerts.items()
                   if alert["red"] is not None and (key not in labels or alert["red"] < labels[key]["onset_seq"])}
    return {
        "seed": seed, "rule_version": rule_version, "expected": len(labels), "detected": len(found),
        "missed": len(labels) - len(found), "false_alarms": len(false_packs),
        "mean_delay_seconds": _round_mean(delays), "mean_lead_seconds": _round_mean(leads),
    }


def compare(scenario, seed):
    return [run_metrics(scenario, run_seed, rule)
            for run_seed in (seed, seed ^ 0x5A17)
            for rule in (engine.DEFAULT_RULE, engine.CANDIDATE_RULE)]
