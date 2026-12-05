"""Read-only 120-second shadow forecast from committed simulated charge windows."""

import json
import math
from pathlib import Path
from sys import float_info

from . import engine


MODEL_PATH = (Path(__file__).resolve().parents[1] / "docs" / "课程报告" / "机器学习"
              / "逻辑回归基线" / "模型参数.json")
MODEL_ID = "p1-logit-v2"
HORIZON = 120
# Fixed eligibility from the published feature export: at least 24 of 30 frames.
MIN_VALID_FRAMES = 24
MEASURES = ("temp_max", "slope", "spread")
FEATURES = [
    *(f"{name}_l{lag}" for lag in (2, 1, 0) for name in ("temp_c", "slope_cmin", "spread_mv")),
    "d_temp_c", "d_slope_cmin", "d_spread_mv", "soc_pct", "current_a",
]


def _is_number(value):
    return type(value) in (int, float) and -float_info.max <= value <= float_info.max


def _load_model():
    model = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    if (model["model_id"] != MODEL_ID or model["scope"] != "before_first_observed_red_in_battery_replay"
            or model["horizon_seconds"] != HORIZON
            or model["features"] != FEATURES or model["sigmoid"]["input"] != "decision_function"):
        raise ValueError("Incompatible shadow model")
    for values in (model["scaler"]["mean"], model["scaler"]["scale"], model["coef"]):
        if not isinstance(values, list) or len(values) != len(FEATURES) or not all(map(_is_number, values)):
            raise ValueError("Invalid model vector")
    params = (model["intercept"], model["sigmoid"]["coef"], model["sigmoid"]["intercept"], model["threshold"])
    if (not all(map(_is_number, params)) or min(model["scaler"]["scale"]) <= 0
            or not 0 <= model["threshold"] <= 1):
        raise ValueError("Invalid model parameters")
    return model


def _document(text):
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _window(index, row):
    start = index * engine.WINDOW_SECONDS
    end = start + engine.WINDOW_SECONDS
    result = {"window_index": index, "start_seq": start, "end_seq": end, "present": row is not None,
              "valid": False, "mode": "unknown", "valid_count": 0, **dict.fromkeys(MEASURES)}
    if row is None:
        return result
    saved = _document(row["feature"])
    count = row["frame_count"]
    result["valid_count"] = count
    result["mode"] = row["mode"]
    result["valid"] = bool(row["valid"] and saved.get("valid") is True and count == saved.get("valid_count")
                           and MIN_VALID_FRAMES <= count <= engine.WINDOW_SECONDS and row["mode"] == saved.get("mode")
                           and saved.get("window_index") == index and saved.get("start_seq") == start
                           and saved.get("end_seq") == end)
    for field in MEASURES:
        value = saved.get(field)
        result[field] = value if _is_number(value) else None
    return result


def _probability(model, features):
    terms = ((x - mean) / scale * weight for x, mean, scale, weight in
             zip(features, model["scaler"]["mean"], model["scaler"]["scale"], model["coef"], strict=True))
    decision = math.fsum(terms) + model["intercept"]
    z = model["sigmoid"]["coef"] * decision + model["sigmoid"]["intercept"]
    if not math.isfinite(z):
        raise ValueError("Non-finite model score")
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    exp_z = math.exp(z)
    return exp_z / (1.0 + exp_z)


def build_prediction(replay_id, battery_id, index, rows, last_sample, first_red_index):
    evidence = [_window(i, rows.get(i)) for i in range(max(0, index - 2), index + 1)]
    response = {
        "status": "insufficient_data", "reason": "insufficient_windows",
        "score": None, "threshold": None, "flagged": None,
        "model_id": MODEL_ID, "horizon_seconds": HORIZON,
        "replay_id": replay_id, "battery_id": battery_id,
        "first_red_end_seq": None if first_red_index is None else (first_red_index + 1) * engine.WINDOW_SECONDS,
        "end_seq_excl": evidence[-1]["end_seq"] if evidence else None, "windows": evidence,
    }
    if len(evidence) < 3:
        return response
    if not all(w["present"] for w in evidence):
        return {**response, "reason": "missing_window"}
    if not all(w["valid"] for w in evidence):
        return {**response, "reason": "invalid_window"}
    if any(w["mode"] != "charge" for w in evidence):
        return {**response, "reason": "non_charging_window"}
    measurements = [w[field] for w in evidence for field in MEASURES]
    if any(value is None for value in measurements):
        return {**response, "reason": "missing_measurement"}
    if last_sample is None:
        return {**response, "reason": "invalid_last_sample"}
    sample = _document(last_sample["payload"])
    if (sample.get("mode") != "charge" or sample.get("seq") != last_sample["seq"]
            or not all(_is_number(sample.get(field)) for field in ("soc", "current"))):
        return {**response, "reason": "invalid_last_sample"}
    if first_red_index is not None:
        return {**response, "status": "outside_model_scope", "reason": "red_alert_observed"}
    changes = [round(evidence[-1][field] - evidence[0][field], 3) for field in MEASURES]
    features = [*measurements, *changes, sample["soc"], sample["current"]]
    try:
        model = _load_model()
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        return {**response, "status": "model_unavailable", "reason": "invalid_model"}
    response["threshold"] = model["threshold"]
    try:
        score = _probability(model, features)
    except (OverflowError, ValueError):
        return {**response, "status": "model_unavailable", "reason": "invalid_score"}
    return {**response, "status": "available", "reason": None,
            "score": score, "flagged": score >= model["threshold"]}
