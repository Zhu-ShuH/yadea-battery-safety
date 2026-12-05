"""Read-only 120-second shadow forecast from committed simulated charge windows."""

import json
from pathlib import Path

from . import engine
from .forecast_models import (
    FEATURES, HORIZON, LINEAR_ID, LOGISTIC_ID as MODEL_ID, TREE_ID, finite_number,
    linear_risk_score, logistic_probability as _probability, read_model, tree_probability,
)


DATA = Path(__file__).resolve().parents[1] / "docs" / "课程报告" / "机器学习"
MODEL_PATH = DATA / "逻辑回归基线" / "模型参数.json"
LINEAR_MODEL_PATH = DATA / "预测模型" / "普通线性回归.json"
TREE_MODEL_PATH = DATA / "预测模型" / "梯度提升树.json"
# Fixed eligibility from the published feature export: at least 24 of 30 frames.
MIN_VALID_FRAMES = 24
MEASURES = ("temp_max", "slope", "spread")

FEATURE_LABELS = {
    "temp_c_l2": "前第 2 窗最高温 (°C)",
    "slope_cmin_l2": "前第 2 窗温升 (°C/min)",
    "spread_mv_l2": "前第 2 窗电芯压差 (mV)",
    "temp_c_l1": "前第 1 窗最高温 (°C)",
    "slope_cmin_l1": "前第 1 窗温升 (°C/min)",
    "spread_mv_l1": "前第 1 窗电芯压差 (mV)",
    "temp_c_l0": "当前窗最高温 (°C)",
    "slope_cmin_l0": "当前窗温升 (°C/min)",
    "spread_mv_l0": "当前窗电芯压差 (mV)",
    "d_temp_c": "3 窗最高温增量 (°C)",
    "d_slope_cmin": "3 窗温升增量 (°C/min)",
    "d_spread_mv": "3 窗压差增量 (mV)",
    "soc_pct": "当前荷电状态 SOC (%)",
    "current_a": "当前充电电流 (A)",
}

VALIDATION_SCOPE = {
    MODEL_ID: {
        "level": "verified_extended_holdout",
        "label": "逻辑回归基线（已通过 8 根留出与 42 组扩展留出盲测，详查研发看板）",
    },
    LINEAR_ID: {
        "level": "verified_extended_holdout",
        "label": "线性回归基线（强扰动/弱故障跨工况对比见研发盲测看板）",
    },
    TREE_ID: {
        "level": "verified_extended_holdout",
        "label": "梯度提升树基线（强扰动/弱故障跨工况对比见研发盲测看板）",
    },
}


def _load_model():
    return read_model(MODEL_PATH, MODEL_ID)


def _document(text):
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def sensor_quality(samples):
    """Assess observable completeness and stuck channels in the frozen model's input scope."""
    if len(samples) < MIN_VALID_FRAMES:
        return "invalid_window"
    probes = []
    for frame in samples:
        cells = frame.get("cell_voltages") or []
        temps = frame.get("temperatures") or []
        if len(cells) != engine._CELL_COUNT or not all(finite_number(v) for v in cells):
            return "incomplete_cell_voltages"
        if not temps or not all(finite_number(v) for v in temps):
            return "missing_temperature"
        probes.append(temps)
    if any(len(probe) != len(probes[0]) for probe in probes):
        return "missing_temperature"
    if any(len(set(channel)) == 1 for channel in zip(*probes)):
        return "constant_temperature_channel"
    return None


def _window(index, row):
    start = index * engine.WINDOW_SECONDS
    end = start + engine.WINDOW_SECONDS
    result = {"window_index": index, "start_seq": start, "end_seq": end, "present": row is not None,
              "valid": False, "mode": "unknown", "valid_count": 0, **dict.fromkeys(MEASURES)}
    if row is None:
        return result
    saved = _document(row["feature"])
    result["sensor_quality_reason"] = saved.get("sensor_quality_reason")
    count = row["frame_count"]
    result["valid_count"] = count
    result["mode"] = row["mode"]
    result["valid"] = bool(row["valid"] and saved.get("valid") is True and count == saved.get("valid_count")
                           and MIN_VALID_FRAMES <= count <= engine.WINDOW_SECONDS and row["mode"] == saved.get("mode")
                           and saved.get("window_index") == index and saved.get("start_seq") == start
                           and saved.get("end_seq") == end)
    for field in MEASURES:
        value = saved.get(field)
        result[field] = value if finite_number(value) else None
    return result


def _shared_inputs(evidence, last_sample, first_red_index):
    if len(evidence) < 3:
        return None, "insufficient_windows"
    if not all(w["present"] for w in evidence):
        return None, "missing_window"
    if not all(w["valid"] for w in evidence):
        return None, "invalid_window"
    if any(w["mode"] != "charge" for w in evidence):
        return None, "non_charging_window"
    quality = next((w["sensor_quality_reason"] for w in evidence if w.get("sensor_quality_reason")), None)
    if quality:
        return None, quality
    measurements = [w[field] for w in evidence for field in MEASURES]
    if any(value is None for value in measurements):
        return None, "missing_measurement"
    if last_sample is None:
        return None, "invalid_last_sample"
    sample = _document(last_sample["payload"])
    if (sample.get("mode") != "charge" or sample.get("seq") != last_sample["seq"]
            or not all(finite_number(sample.get(field)) for field in ("soc", "current"))):
        return None, "invalid_last_sample"
    if first_red_index is not None:
        return None, "red_alert_observed"
    changes = [round(evidence[-1][field] - evidence[0][field], 3) for field in MEASURES]
    return [*measurements, *changes, sample["soc"], sample["current"]], None


def _logistic_contributions(model, features, limit=5):
    rows = []
    for name, value, mean, scale, weight in zip(
        FEATURES, features, model["scaler"]["mean"], model["scaler"]["scale"], model["coef"], strict=True
    ):
        contribution = ((value - mean) / scale) * weight
        rows.append({
            "feature": name,
            "label": FEATURE_LABELS.get(name, name),
            "value": round(float(value), 3),
            "contribution": round(float(contribution), 4),
            "direction": "up" if contribution > 0 else ("down" if contribution < 0 else "flat"),
        })
    rows.sort(key=lambda item: abs(item["contribution"]), reverse=True)
    return rows[:limit]


def _score_model(model_id, output_kind, path, scorer, features, reason):
    scope = VALIDATION_SCOPE.get(model_id, {})
    result = {"model_id": model_id, "output_kind": output_kind, "score": None,
              "threshold": None, "flagged": None, "reason": reason,
              "validation_scope": scope.get("level", "simulation_only"),
              "validation_note": scope.get("label", "仅限仿真参考")}
    if features is None:
        status = "outside_model_scope" if reason == "red_alert_observed" else "insufficient_data"
        return {**result, "status": status}, None
    try:
        model = read_model(path, model_id)
    except (OSError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return {**result, "status": "model_unavailable", "reason": "invalid_model"}, None
    result["threshold"] = model["threshold"]
    try:
        score = scorer(model, features)
    except (OverflowError, ValueError):
        return {**result, "status": "model_unavailable", "reason": "invalid_score"}, None
    contributions = _logistic_contributions(model, features) if model_id == MODEL_ID else None
    return {**result, "status": "available", "score": score, "flagged": score >= model["threshold"]}, contributions


def build_prediction(replay_id, battery_id, index, rows, last_sample, first_red_index):
    evidence = [_window(i, rows.get(i)) for i in range(max(0, index - 2), index + 1)]
    features, reason = _shared_inputs(evidence, last_sample, first_red_index)
    m0, contributions = _score_model(MODEL_ID, "probability", MODEL_PATH, _probability, features, reason)
    m1, _ = _score_model(LINEAR_ID, "linear_score", LINEAR_MODEL_PATH, linear_risk_score, features, reason)
    m2, _ = _score_model(TREE_ID, "probability", TREE_MODEL_PATH, tree_probability, features, reason)
    models = [m0, m1, m2]
    # Existing clients consume the logistic baseline directly from the top level.
    return {**models[0], "models": models, "contributions": contributions or [],
            "horizon_seconds": HORIZON, "replay_id": replay_id, "battery_id": battery_id,
            "first_red_end_seq": None if first_red_index is None else (first_red_index + 1) * engine.WINDOW_SECONDS,
            "end_seq_excl": evidence[-1]["end_seq"] if evidence else None, "windows": evidence}
