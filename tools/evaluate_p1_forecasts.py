"""Compare the frozen P1 models on the original test and eight new simulation roots."""

import json
import math
import sys
from pathlib import Path
from statistics import fmean

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from battery_demo import prediction
from p1_baseline_metrics import _event_metrics, _window_metrics
from p1_gradient_candidate import DEFAULT_PATH as TREE_PATH, score as tree_score
from p1_linear_forecast import DATA, OUTPUT, MODEL_PATH, linear_score
from p1_prospective_data import generate
from run_p1_baseline import eligible, load_observations, partition, write_json


def read_model(path):
    return json.loads(path.read_text(encoding="utf-8"))


def summarize(rows, scores, threshold):
    labels = [r["label_120s"] for r in rows]
    flags = [int(s >= threshold) for s in scores]
    window = _window_metrics(labels, flags, scores)
    mse = fmean((y - s) ** 2 for y, s in zip(labels, scores, strict=True))
    rate = fmean(labels)
    window.update(mse=mse, rmse=math.sqrt(mse), r2=1 - mse / (rate * (1 - rate)) if 0 < rate < 1 else None,
                  min_score=min(scores), max_score=max(scores),
                  outside_unit_interval=sum(not 0 <= s <= 1 for s in scores))
    event = _event_metrics([{**r, "flag": f} for r, f in zip(rows, flags, strict=True)], "flag")
    return {"window": window, "event": event}


def compare(rows, ols, logistic, tree):
    scores = {"ols": [], "logistic": [], "tree": []}
    for row in rows:
        features = {name: row[name] for name in prediction.FEATURES}
        vector = list(features.values())
        scores["ols"].append(linear_score(ols, features))
        scores["logistic"].append(prediction._probability(logistic, vector))
        scores["tree"].append(tree_score(tree, vector))
    models = {"ols": ols, "logistic": logistic, "tree": tree}
    return {k: summarize(rows, batch, models[k]["threshold"]) for k, batch in scores.items()}


def main():
    ols, logistic, tree = read_model(MODEL_PATH), prediction._load_model(), read_model(TREE_PATH)
    old, _ = partition(load_observations(DATA))
    fresh = generate()
    for model in (ols, logistic, tree):
        if (model["features"] != prediction.FEATURES or
                model["split_roots"] != logistic["split_roots"] or
                model["input_sha256"] != logistic["input_sha256"]):
            raise ValueError("The models must share the same training cohort and feature contract.")
    write_json(OUTPUT / "验证结果.json", {
        "original_test": compare(eligible(old["test"]), ols, logistic, tree),
        "prospective_counts": fresh["counts"], "prospective_seeds": fresh["seeds"],
        "prospective": compare(fresh["rows"], ols, logistic, tree),
    })
    row = next(r for r in fresh["rows"] if r["root_seed"] == fresh["seeds"][0]
               and r["battery_id"] == "A01" and r["end_seq_excl"] == 90)
    example = {k: row[k] for k in ("root_seed", "battery_id", "end_seq_excl", "prediction_status")}
    example["features"] = {k: row[k] for k in prediction.FEATURES}
    write_json(OUTPUT / "预测示例.json", example)
    vector = list(example["features"].values())
    print(json.dumps({"example": example, "label": row["label_120s"], "event_seq": row["event_seq"],
                      "ols": linear_score(ols, example["features"]),
                      "logistic": prediction._probability(logistic, vector),
                      "tree": tree_score(tree, vector)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
