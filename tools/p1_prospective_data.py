"""Generate the fixed prospective P1 evaluation cohort from independent fleet replays.

From the repository root: python -m tools.p1_prospective_data --output blind.json
The rows in the output have three complete charge windows, no previous observed
red alarm, a full 120 s follow-up and no severe event at or before scoring.
"""

import argparse
import csv
import hashlib
import json
import math
from collections import Counter, deque
from pathlib import Path

from battery_demo import engine, evaluation, prediction


SPLIT_MANIFEST = (prediction.MODEL_PATH.parent / "根种子划分.csv")


def _hash_seeds(prefix, count):
    return [int.from_bytes(hashlib.sha256(f"{prefix}-{i}".encode("ascii")).digest()[:4], "big")
            for i in range(1, count + 1)]


def prospective_seeds():
    with SPLIT_MANIFEST.open(encoding="utf-8-sig", newline="") as stream:
        old = {int(row["root_seed"]) for row in csv.DictReader(stream)}
    earlier_validation = _hash_seeds("p1-fresh-20261205", 6)
    seeds = _hash_seeds("p1-gbdt-prospective-v1", 8)
    if len(old) != 12 or len(set(seeds)) != 8 or set(seeds) & (old | set(earlier_validation)):
        raise ValueError("Prospective root seeds overlap or the historical split changed")
    return seeds


def _has_charge_frame(sample):
    return (sample["mode"] == "charge" and sample["temperatures"] and sample["cell_voltages"]
            and all(math.isfinite(value) for value in
                    (*sample["temperatures"], *sample["cell_voltages"], sample["soc"],
                     sample["current"], sample["pack_voltage"])))


def _observe_pack(seed, battery):
    history, covered, rows = deque(maxlen=3), set(), []
    state = first_red = None
    for index in range(engine.TOTAL_WINDOWS):
        window, frames, state, signal = engine.evaluate_window("fleet", seed, battery, index, state)
        end = window["end_seq"]
        if first_red is None and signal == "red":
            first_red = end
        row = {"replay_key": f"SIM-{seed}-F01", "root_seed": seed, "battery_id": battery,
               "end_seq_excl": end, "first_red_end_seq": first_red, "prediction_status": "insufficient_data"}
        rows.append(row)
        if (not window["valid"] or window["valid_count"] < prediction.MIN_VALID_FRAMES
                or window["mode"] != "charge"):
            history.clear()
            continue
        covered.update(frame["seq"] for frame in frames if _has_charge_frame(frame))
        history.append(window)
        if len(history) < 3:
            continue
        last = max(frames, key=lambda frame: frame["seq"])
        if not _has_charge_frame(last):
            continue
        values = [w[field] for w in history for field in prediction.MEASURES]
        values += [round(window[field] - history[0][field], 3) for field in prediction.MEASURES]
        values.extend((last["soc"], last["current"]))
        row.update(zip(prediction.FEATURES, values, strict=True))
        row["prediction_status"] = "outside_model_scope" if first_red is not None else "available"
    return rows, covered


def _target(end, event, coverage):
    horizon = prediction.HORIZON
    followup = next((s for s in range(horizon) if end + s not in coverage), horizon)
    if event is not None and event <= end:
        return None, "prior_event", followup
    if followup < horizon:
        return None, "incomplete_followup", followup
    if event is not None and event <= end + horizon:
        return 1, "positive", followup
    return 0, "negative", followup


def generate():
    seeds = prospective_seeds()
    rows, counts, seen_by_seed = [], Counter(), {}
    for seed in seeds:
        # Finish the observation-only pass before joining retrospective anchors.
        packs = {pack["battery_id"]: _observe_pack(seed, pack["battery_id"]) for pack in engine.packs("fleet")}
        events = evaluation.severe_event_times("fleet", seed)
        seed_counts = Counter()
        for battery, (observations, coverage) in packs.items():
            for row in observations:
                event = events.get(battery)
                label, status, followup = _target(row["end_seq_excl"], event, coverage)
                outcome = row["prediction_status"]
                if outcome == "available":
                    outcome = status
                    if label is not None:
                        row.update(label_120s=label, event_seq=event, label_status=status, followup_s=followup)
                        rows.append(row)
                seed_counts[outcome] += 1
        seen_by_seed[str(seed)] = dict(seed_counts)
        counts.update(seed_counts)
    return {"seeds": seeds, "scenario": "fleet", "total_windows": sum(counts.values()),
            "counts": dict(counts), "counts_by_seed": seen_by_seed, "rows": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    path = parser.parse_args().output
    data = generate()
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in data.items() if k != "rows"}))
