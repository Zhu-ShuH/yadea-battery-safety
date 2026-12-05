"""Standard-library inference for the frozen P1 simulation models."""

import json
import math
import struct
from sys import float_info


LOGISTIC_ID = "p1-logit-v2"
LINEAR_ID = "p1-ols-v1"
TREE_ID = "p1-gradient-v1"
HORIZON = 120
FEATURES = [
    *(f"{name}_l{lag}" for lag in (2, 1, 0) for name in ("temp_c", "slope_cmin", "spread_mv")),
    "d_temp_c", "d_slope_cmin", "d_spread_mv", "soc_pct", "current_a",
]


def finite_number(value):
    return type(value) in (int, float) and -float_info.max <= value <= float_info.max


def _validate_vector(values):
    if not isinstance(values, list) or len(values) != len(FEATURES) or not all(map(finite_number, values)):
        raise ValueError("Invalid model vector")


def _validate_tree(nodes):
    if not isinstance(nodes, list) or not nodes:
        raise ValueError("Empty tree")
    # The exporter uses sklearn's parent-before-child indexing.
    reached = {0}
    for index, node in enumerate(nodes):
        if index not in reached:
            raise ValueError("Unreachable tree node")
        if finite_number(node):
            continue
        if not isinstance(node, list) or len(node) != 4:
            raise ValueError("Invalid tree split")
        feature, threshold, left, right = node
        if type(feature) is not int or not 0 <= feature < len(FEATURES) or not finite_number(threshold):
            raise ValueError("Invalid tree feature or threshold")
        for child in (left, right):
            if type(child) is not int or not index < child < len(nodes) or child in reached:
                raise ValueError("Invalid tree child")
            reached.add(child)


def read_model(path, model_id):
    model = json.loads(path.read_text(encoding="utf-8"))
    if (model["model_id"] != model_id or model["scope"] != "before_first_observed_red_in_battery_replay"
            or model["horizon_seconds"] != HORIZON or model["features"] != FEATURES
            or not finite_number(model["threshold"])):
        raise ValueError("Incompatible shadow model")
    if model_id in (LOGISTIC_ID, LINEAR_ID):
        _validate_vector(model["coef"])
        if not finite_number(model["intercept"]):
            raise ValueError("Invalid model intercept")
    if model_id == LINEAR_ID:
        if model["output"] != "unbounded_linear_score":
            raise ValueError("Invalid linear output kind")
        return model
    sigmoid = model["sigmoid"]
    if (not 0 <= model["threshold"] <= 1 or sigmoid["input"] != "decision_function"
            or not all(finite_number(sigmoid[key]) for key in ("coef", "intercept"))):
        raise ValueError("Invalid probability calibration")
    if model_id == LOGISTIC_ID:
        for key in ("mean", "scale"):
            _validate_vector(model["scaler"][key])
        if min(model["scaler"]["scale"]) <= 0:
            raise ValueError("Invalid model scale")
    elif model_id == TREE_ID:
        params, trees = model["hyperparameters"], model["trees"]
        if (not isinstance(trees, list) or not trees or type(params["n_estimators"]) is not int
                or len(trees) != params["n_estimators"] or not finite_number(model["initial_log_odds"])
                or not finite_number(params["learning_rate"]) or params["learning_rate"] <= 0):
            raise ValueError("Invalid gradient boosting parameters")
        for nodes in trees:
            _validate_tree(nodes)
    else:
        raise ValueError("Unknown shadow model")
    return model


def _calibrated_probability(model, decision):
    sigmoid = model["sigmoid"]
    z = sigmoid["coef"] * decision + sigmoid["intercept"]
    if not math.isfinite(z):
        raise ValueError("Non-finite model score")
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    exp_z = math.exp(z)
    return exp_z / (1.0 + exp_z)


def logistic_probability(model, vector):
    terms = ((x - mean) / scale * weight for x, mean, scale, weight in
             zip(vector, model["scaler"]["mean"], model["scaler"]["scale"], model["coef"], strict=True))
    return _calibrated_probability(model, math.fsum(terms) + model["intercept"])


def linear_risk_score(model, vector):
    if not all(map(finite_number, vector)):
        raise ValueError("Each P1 feature must be a finite number.")
    terms = [x * w for x, w in zip(vector, model["coef"], strict=True)]
    score = math.fsum([model["intercept"], *terms])
    if not math.isfinite(score):
        raise ValueError("Non-finite model score")
    return score


def tree_margin(model, vector):
    if len(vector) != len(model["features"]) or not all(math.isfinite(v) for v in vector):
        raise ValueError("Supply one finite measurement per model feature.")
    # sklearn compares float32 inputs against float64 split thresholds.
    fmt = f"={len(vector)}f"
    values = struct.unpack(fmt, struct.pack(fmt, *vector))
    margin = model["initial_log_odds"]
    for nodes in model["trees"]:
        index = 0
        while isinstance(nodes[index], list):
            feature, threshold, left, right = nodes[index]
            child = left if values[feature] <= threshold else right
            if not index < child < len(nodes):
                raise ValueError("Invalid tree child")
            index = child
        margin += model["hyperparameters"]["learning_rate"] * nodes[index]
    return margin


def tree_probability(model, vector):
    return _calibrated_probability(model, tree_margin(model, vector))
