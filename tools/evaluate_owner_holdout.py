"""Offline frozen-model acceptance run. Reproduce with python -B -m tools.evaluate_owner_holdout."""
import hashlib
import json
from pathlib import Path
from collections import Counter, defaultdict

from battery_demo import aging, aging_sim, engine, extended, forecast_models, prediction, riding
from battery_demo.quality_cases import REPORT, digest


# Declared independently of the previous training, calibration and regression pools.
SCENARIOS = ("early_frozen", "early_missing_cell", "weak_noisy", "hot_normal", "reference")
SEED_START = 81006101
N_PER_FAMILY = 6
WINDOW = engine.WINDOW_SECONDS


def definitions():
    directory = prediction.TREE_MODEL_PATH.parent
    paths = [prediction.MODEL_PATH, prediction.LINEAR_MODEL_PATH, prediction.TREE_MODEL_PATH,
             *(directory / ("跨工况候选_" + name + ".json") for name in ("逻辑回归", "线性回归", "梯度提升树"))]
    scorers = [forecast_models.logistic_probability, forecast_models.linear_risk_score, forecast_models.tree_probability] * 2
    out = []
    for path, score in zip(paths, scorers, strict=True):
        raw = path.read_bytes()
        model = json.loads(raw)
        assert model["features"] == prediction.FEATURES
        out.append((model, score, hashlib.sha256(raw).hexdigest()))
    return out


def percentile(values, q):
    if not values:
        return None
    xs = sorted(values)
    i = (len(xs) - 1) * q
    lo = int(i)
    return round(xs[lo] + (xs[min(lo + 1, len(xs) - 1)] - xs[lo]) * (i - lo), 3)


def observe(name, seed, models):
    family = "hot_normal" if name == "hot_normal" else "cross"
    profile = dict(extended.DEFAULT_PROFILE)
    if name == "weak_noisy":
        profile.update(fault_scale=0.6, noise_scale=4.0)
    if name == "hot_normal":
        profile["ambient_temp_c"] = 41.0
    samples = extended.generate_samples(family, profile, seed)
    # Set a physical sensor channel early, before onset. Inference sees only frame values.
    first, last = 12, 18
    stuck = samples[first * WINDOW]["temperatures"][1]
    if name in ("early_frozen", "early_missing_cell"):
        for frame in samples[first * WINDOW:last * WINDOW]:
            if name == "early_frozen":
                frame["temperatures"][1] = stuck
            else:
                frame["cell_voltages"][6] = None
    input_hash = digest(samples)
    # Evaluate the deployed feature contract on observed windows first, and join labels afterwards.
    slope_limit, spread_limit = extended._calibrated_limits()
    red_count, seen_red = 0, None
    evidence, output = [], []
    for idx in range(profile["window_count"]):
        frames = samples[idx * WINDOW:(idx + 1) * WINDOW]
        mode = frames[-1]["mode"]
        slope, spread, temp, _ = extended._measure(frames)
        hot = mode in extended.CHARGE_LIKE and slope > slope_limit and spread > spread_limit
        red_count = red_count + 1 if hot else 0
        if red_count >= engine._RED_WINDOWS and seen_red is None:
            seen_red = idx
        reason = prediction.sensor_quality(frames)
        evidence.append({"valid": len(frames) >= prediction.MIN_VALID_FRAMES, "present": True,
                         "mode": "charge" if mode == "cc" else mode, "slope": slope, "spread": spread,
                         "temp_max": temp, "sensor_quality_reason": reason})
        sample = frames[-1]
        last_sample = {"seq": sample["seq"], "payload": json.dumps({**sample, "mode": evidence[-1]["mode"]})}
        vector, why = prediction._shared_inputs(evidence[-3:], last_sample, seen_red)
        readings = {m["model_id"]: scorer(m, vector) >= m["threshold"] for m, scorer, _ in models} if vector else {}
        output.append({"index": idx, "mode": mode, "end": (idx + 1) * WINDOW, "reason": why, "flags": readings,
                       "red_seen": seen_red is not None, "valid_cc": mode == "cc" and not reason,
                       "should_reject": name in ("early_frozen", "early_missing_cell") and first <= idx < last + 2})

    plan = extended._fault_plan(family, profile)
    event = plan.severe_seq if plan else None
    domain = [w for w in output if w["mode"] == "cc" and not w["red_seen"] and
              (event is None or w["end"] < event) and w["end"] + prediction.HORIZON <= len(samples)]
    scorable = [w for w in domain if w["flags"]]
    cases = [w["index"] for w in domain if w["should_reject"] and w["flags"]]
    metrics = {}
    for model, _, _ in models:
        mid = model["model_id"]
        hits = [w for w in scorable if w["flags"][mid] and event is not None and event - w["end"] <= prediction.HORIZON]
        false_indices = [w["index"] for w in scorable if w["flags"][mid]
                         and (event is None or event - w["end"] > prediction.HORIZON)]
        episodes = sum(i == 0 or false_indices[i - 1] + 1 != idx for i, idx in enumerate(false_indices))
        metrics[mid] = {"event_lead": event - hits[0]["end"] if hits else None,
                        "false_events": episodes, "false_windows": false_indices}
    return {"scenario": name, "seed": seed, "input_sha256": input_hash, "profile": profile,
            "event_seq": event, "first_rule_red_window": seen_red, "total_windows": len(output),
            "eligible_windows": len(domain), "scorable_windows": len(scorable),
            "valid_cc_seconds": sum(w["valid_cc"] * WINDOW for w in domain),
            "rejections": dict(Counter(w["reason"] for w in domain if w["reason"])),
            "all_outside_or_rejected": dict(Counter(
                "post_red" if w["red_seen"] else "outside_cc" if w["mode"] != "cc" else w["reason"] or "after_event_or_short_followup"
                for w in output if w not in scorable)),
            "expected_rejections": sum(w["should_reject"] for w in domain), "incorrectly_scored": cases,
            "scored_after_red": sum(bool(w["flags"]) and w["red_seen"] for w in output),
            "models": metrics}


def generate():
    models = definitions()
    runs = [observe(family, SEED_START + i * N_PER_FAMILY + j, models)
            for i, family in enumerate(SCENARIOS) for j in range(N_PER_FAMILY)]
    baseline = models[0][0]["model_id"]
    events = sum(run["event_seq"] is not None for run in runs)
    hours = sum(run["valid_cc_seconds"] for run in runs) / 3600
    summary = {}
    failures = defaultdict(list)
    for m, _, sha in models:
        mid = m["model_id"]
        hits = {r["seed"]: r["models"][mid]["event_lead"] for r in runs if r["models"][mid]["event_lead"] is not None}
        paired = [lead - r["models"][baseline]["event_lead"] for r in runs
                  if (lead := hits.get(r["seed"])) is not None and r["models"][baseline]["event_lead"] is not None]
        false = sum(r["models"][mid]["false_events"] for r in runs)
        for r in runs:
            if r["event_seq"] is not None and r["seed"] not in hits:
                failures[mid].append({"scenario": r["scenario"], "seed": r["seed"], "reason": "no_pre_red_hit"})
            if r["models"][mid]["false_events"]:
                failures[mid].append({"scenario": r["scenario"], "seed": r["seed"], "reason": "false_event"})
        summary[mid] = {"model_sha256": sha, "threshold": m["threshold"], "event_hits": len(hits),
                        "event_denominator": events, "event_recall": len(hits) / events, "false_events": false,
                        "valid_charge_hours": hours, "false_events_per_1000h": false * 1000 / hours,
                        "median_lead_seconds": percentile(hits.values(), 0.5), "p10_lead_seconds": percentile(hits.values(), 0.1),
                        "paired_events": len(paired), "paired_median_gain_seconds": percentile(paired, 0.5),
                        "paired_p10_gain_seconds": percentile(paired, 0.1)}
    eligible = sum(r["eligible_windows"] for r in runs)
    scorable = sum(r["scorable_windows"] for r in runs)
    history = aging_sim.AgingCell("owner-acceptance-v1").observed_history()
    trip = riding.start(70)
    riding.advance(trip, "city")
    forecast = aging.forecast(history)
    regression = {"history_hash": digest(history), "soh": forecast["soh"], "rul_days": forecast["days"],
                  "missing_history": aging.forecast([])["status"], "ride": trip["forecast"]["km"],
                  "ride_forecast_hash": digest(trip["forecast"]), "empty_ride": riding.estimate([], 230)}
    return {"schema": "battery.holdout.events.v1", "simulation_only": True, "root_seed_range": [runs[0]["seed"], runs[-1]["seed"]],
            "rule": {"version": engine.DEFAULT_RULE, "configuration_sha256": hashlib.sha256(
                Path(engine.__file__).with_name("rule_profiles.json").read_bytes()).hexdigest()},
            "baseline": baseline, "scored": scorable, "eligible": eligible, "coverage": scorable / eligible,
            "coverage_scope": "首次规则红警前、首次严重事件前、有完整120秒随访的恒流窗。误报事件按连续越线去重，分母为其中观测完整的有效恒流小时。",
            "event_scope": "每条完整模拟充电轨迹可随访严重事件均入分母，包括因输入质量未能评分的事件。",
            "rejection_reasons": dict(sum((Counter(r["rejections"]) for r in runs), Counter())),
            "data_sha256": digest([r["input_sha256"] for r in runs]), "models": summary,
            "failures": dict(failures), "regression": regression, "runs": runs}


if __name__ == "__main__":
    result = generate()
    REPORT.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f'{len(result["runs"])} runs; {result["scored"]}/{result["eligible"]} eligible windows scored')
