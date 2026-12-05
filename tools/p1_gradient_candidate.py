"""Train and export an offline gradient boosting model for simulated P1 windows."""

import argparse
import hashlib
import json
import math
import struct
from pathlib import Path


DATA = Path(__file__).resolve().parents[1] / "docs" / "课程报告" / "机器学习"
DEFAULT_PATH = DATA / "预测模型" / "梯度提升树.json"


def raw_score(model, vector):
    """Return the uncalibrated log odds for one eligible window in model feature order."""
    if len(vector) != len(model["features"]) or not all(math.isfinite(v) for v in vector):
        raise ValueError("Supply one finite measurement per model feature.")
    # sklearn compares float32 input values against float64 tree thresholds.
    float_format = f"={len(vector)}f"
    values = struct.unpack(float_format, struct.pack(float_format, *vector))
    margin = model["initial_log_odds"]
    for nodes in model["trees"]:
        node = nodes[0]
        while isinstance(node, list):
            feature, threshold, left, right = node
            node = nodes[left if values[feature] <= threshold else right]
        margin += model["hyperparameters"]["learning_rate"] * node
    return margin


def score(model, vector):
    """Return the calibrated class-1 probability for one eligible window."""
    sigmoid = model["sigmoid"]
    log_odds = sigmoid["coef"] * raw_score(model, vector) + sigmoid["intercept"]
    if log_odds >= 0:
        return 1.0 / (1.0 + math.exp(-log_odds))
    exp_odds = math.exp(log_odds)
    return exp_odds / (1.0 + exp_odds)


def export_tree(tree):
    """Encode leaf values as numbers and splits as [feature, threshold, left, right]."""
    nodes = []
    for index in range(tree.node_count):
        left, right = int(tree.children_left[index]), int(tree.children_right[index])
        if left == right:
            nodes.append(float(tree.value[index, 0, 0]))
        else:
            nodes.append([int(tree.feature[index]), float(tree.threshold[index]), left, right])
    return nodes


def train(data_dir):
    import numpy as np
    import sklearn
    from sklearn.ensemble import GradientBoostingClassifier
    from p1_logistic_model import FEATURES, _fit_logistic, _threshold
    from run_p1_baseline import FEATURE_FILE, LABEL_FILE, eligible, load_observations, matrix, partition

    groups, manifest = partition(load_observations(data_dir))
    training, calibration = eligible(groups["train"]), eligible(groups["calibration"])
    x_train, x_cal = matrix(training), matrix(calibration)
    y_train = np.array([r["label_120s"] for r in training])
    y_cal = np.array([r["label_120s"] for r in calibration])
    params = dict(loss="log_loss", n_estimators=100, learning_rate=0.05,
                  max_depth=2, min_samples_leaf=10, subsample=1.0, random_state=42)
    boosting = GradientBoostingClassifier(**params).fit(x_train, y_train)
    cal_margins = boosting.decision_function(x_cal).reshape(-1, 1)
    platt = _fit_logistic(cal_margins, y_cal)
    negatives, positives = boosting.init_.class_prior_
    model = {
        "model_id": "p1-gradient-v1",
        "horizon_seconds": 120,
        "scope": "before_first_observed_red_in_battery_replay",
        "features": list(FEATURES),
        "sklearn_version": sklearn.__version__,
        "hyperparameters": params,
        "split_roots": {split: [m["root_seed"] for m in manifest if m["split"] == split]
                        for split in groups},
        "training_windows": {"total": len(training), "positive": int(y_train.sum())},
        "calibration_windows": {"total": len(calibration), "positive": int(y_cal.sum())},
        "input_sha256": {name: hashlib.sha256((data_dir / name).read_bytes()).hexdigest()
                         for name in (FEATURE_FILE, LABEL_FILE)},
        "initial_log_odds": math.log(positives / negatives),
        "sigmoid": {"input": "decision_function", "coef": float(platt.coef_[0, 0]),
                    "intercept": float(platt.intercept_[0])},
        "threshold_selection": "max calibration F1, then recall, then threshold; positive if p >= threshold",
        "tree_encoding": "array of nodes rooted at index 0; leaf value or [feature, threshold, left, right]",
        "trees": [export_tree(weak.tree_) for weak in boosting.estimators_[:, 0]],
    }
    frozen = json.loads(json.dumps(model, allow_nan=False))
    for samples in (x_train, x_cal):
        margins = boosting.decision_function(samples)
        np.testing.assert_allclose([raw_score(frozen, x) for x in samples], margins, rtol=1e-12, atol=1e-12)
        np.testing.assert_allclose([score(frozen, x) for x in samples],
                                   platt.predict_proba(margins.reshape(-1, 1))[:, 1], rtol=1e-12, atol=1e-12)
    frozen["threshold"] = _threshold(np.array([score(frozen, x) for x in x_cal]), y_cal)
    return frozen


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--output", type=Path, default=DEFAULT_PATH)
    args = parser.parse_args()
    model = train(args.data_dir)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(model, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    print(f"{model['model_id']} | train={model['training_windows']} | "
          f"calibration={model['calibration_windows']} | threshold={model['threshold']:.12g}\n{args.output}")
