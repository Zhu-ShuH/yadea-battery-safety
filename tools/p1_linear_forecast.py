"""Fit and apply the ordinary least squares model for P1 simulated charge windows."""

import argparse
import json
import math
from pathlib import Path


DATA = Path(__file__).resolve().parents[1] / "docs" / "课程报告" / "机器学习"
OUTPUT = DATA / "预测模型"
MODEL_PATH = OUTPUT / "普通线性回归.json"


def linear_score(model, features):
    """Evaluate the fitted affine function on P1 features in their original units."""
    names = model["features"]
    if set(features) != set(names):
        raise ValueError("请提供模型列出的全部 14 项特征，并使用原始单位。")
    values = [features[name] for name in names]
    if not all(type(x) in (int, float) and math.isfinite(x) for x in values):
        raise ValueError("每一项特征都必须是有限数值。")
    terms = [x * w for x, w in zip(values, model["coef"], strict=True)]
    return math.fsum([model["intercept"], *terms])


def predict_observation(model, observation):
    """Score an already assembled window after the caller's observable eligibility gate."""
    status = observation["prediction_status"]
    if status in ("insufficient_data", "outside_model_scope"):
        return {"status": status, "linear_score": None, "flagged": None}
    if status != "available":
        raise ValueError("未知的 prediction_status。")
    score = linear_score(model, observation["features"])
    return {"status": status, "linear_score": score, "threshold": model["threshold"],
            "flagged": score >= model["threshold"]}


def train():
    import hashlib

    import numpy as np
    import sklearn
    from sklearn.linear_model import LinearRegression

    from p1_logistic_model import FEATURES, _threshold
    from run_p1_baseline import (
        FEATURE_FILE, LABEL_FILE, eligible, load_observations, matrix, partition, write_json,
    )

    splits, manifest = partition(load_observations(DATA))
    train_rows = eligible(splits["train"])
    cal = eligible(splits["calibration"])
    x_train = matrix(train_rows)
    estimator = LinearRegression(fit_intercept=True).fit(x_train, [r["label_120s"] for r in train_rows])
    model = {
        "model_id": "p1-ols-v1", "estimator": "sklearn.linear_model.LinearRegression",
        "horizon_seconds": 120, "scope": "before_first_observed_red_in_battery_replay",
        "output": "unbounded_linear_score", "features": list(FEATURES),
        "intercept": float(estimator.intercept_), "coef": estimator.coef_.tolist(),
        "rank_centered": int(estimator.rank_), "sklearn_version": sklearn.__version__,
        "split_roots": {s: [r["root_seed"] for r in manifest if r["split"] == s] for s in splits},
        "fit_windows": len(train_rows), "threshold_windows": len(cal),
        "input_sha256": {name: hashlib.sha256((DATA / name).read_bytes()).hexdigest()
                         for name in (FEATURE_FILE, LABEL_FILE)},
        "threshold_selection": "max calibration F1, then recall, then largest threshold; score >= threshold",
    }
    # Use the exact inference arithmetic for threshold ties and verify the sklearn fit.
    cal_scores = np.array([linear_score(model, {k: r[k] for k in FEATURES}) for r in cal])
    np.testing.assert_allclose(cal_scores, estimator.predict(matrix(cal)), rtol=1e-12, atol=1e-12)
    model["threshold"] = _threshold(cal_scores, np.array([r["label_120s"] for r in cal]))
    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_json(MODEL_PATH, model)
    return MODEL_PATH


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("train")
    prediction = commands.add_parser("predict")
    prediction.add_argument("input", nargs="?", type=Path, default=OUTPUT / "预测示例.json")
    args = parser.parse_args()
    if args.command == "train":
        print(train())
    else:
        model = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
        observation = json.loads(args.input.read_text(encoding="utf-8-sig"))
        print(json.dumps(predict_observation(model, observation), ensure_ascii=False, allow_nan=False))
