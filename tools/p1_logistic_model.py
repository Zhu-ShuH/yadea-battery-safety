"""Fit and reload the offline P1 logistic model from numerical parameters."""

import json
import warnings
from fractions import Fraction

import numpy as np
import sklearn
from scipy.special import expit
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler


FEATURES = (
    "temp_c_l2", "slope_cmin_l2", "spread_mv_l2",
    "temp_c_l1", "slope_cmin_l1", "spread_mv_l1",
    "temp_c_l0", "slope_cmin_l0", "spread_mv_l0",
    "d_temp_c", "d_slope_cmin", "d_spread_mv", "soc_pct", "current_a",
)
TOL = 1e-10
MAX_ITER = 2_000


def _features(X):
    """Select named columns in canonical order. Arrays must already be ordered."""
    if hasattr(X, "columns"):
        if len(X.columns) != len(FEATURES) or set(X.columns) != set(FEATURES):
            raise ValueError("Pass exactly the 14 allowed P1 feature columns.")
        X = X.loc[:, list(FEATURES)]
    matrix = np.asarray(X, dtype=np.float64)
    if matrix.ndim != 2 or matrix.shape[1] != len(FEATURES):
        raise ValueError("Expected a two-dimensional matrix with 14 columns.")
    if not np.isfinite(matrix).all():
        raise ValueError("All P1 input features must be finite.")
    return matrix


def _labels(y, n_rows):
    labels = np.asarray(y)
    if labels.shape != (n_rows,) or not np.isin(labels, [0, 1]).all():
        raise ValueError("Expected one binary label per observation.")
    if np.unique(labels).size != 2:
        raise ValueError("Both classes are required for fitting and calibration.")
    return labels.astype(np.int8)


def _fit_logistic(matrix, labels):
    # For lbfgs, finite C and the sklearn default penalty select L2.
    estimator = LogisticRegression(
        C=1.0, solver="lbfgs", tol=TOL, max_iter=MAX_ITER,
        class_weight=None, fit_intercept=True,
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error", ConvergenceWarning)
        estimator.fit(matrix, labels)
    return estimator


def _threshold(probabilities, labels):
    """Select max F1, then max recall, then the largest inclusive threshold."""
    order = np.argsort(-probabilities, kind="stable")
    scores = probabilities[order]
    positives = int(labels.sum())
    cumulative_tp = np.cumsum(labels[order], dtype=np.int64)
    # Only the end of each tied score group is a feasible inclusive decision.
    last_at_score = np.flatnonzero(np.r_[scores[:-1] != scores[1:], True])
    best = None
    for last in last_at_score:
        predicted = int(last) + 1
        tp = int(cumulative_tp[last])
        # F1 = 2TP / (actual positives + predicted positives).
        # Recall is ordered by TP because the denominator is fixed.
        rank = (Fraction(2 * tp, positives + predicted), tp, float(scores[last]))
        if best is None or rank > best:
            best = rank
    return best[2]


def predict(model, X):
    """Return (uncalibrated probability, calibrated probability) for class 1."""
    if tuple(model["features"]) != FEATURES:
        raise ValueError("Serialized feature order differs from the P1 contract.")
    scaler = model["scaler"]
    standardized = (_features(X) - np.asarray(scaler["mean"])) / np.asarray(scaler["scale"])
    # Row-wise evaluation makes predictions independent of scoring batch size.
    decision = np.einsum("ij,j->i", standardized, model["coef"]) + model["intercept"]
    sigmoid = model["sigmoid"]
    return expit(decision), expit(sigmoid["coef"] * decision + sigmoid["intercept"])


def fit_model(X_train, y_train, X_cal, y_cal):
    """Fit only on training and calibration inputs; return JSON-compatible state."""
    train, calibration = _features(X_train), _features(X_cal)
    train_labels = _labels(y_train, len(train))
    calibration_labels = _labels(y_cal, len(calibration))
    scaler = StandardScaler().fit(train)
    estimator = _fit_logistic(scaler.transform(train), train_labels)
    scaled_calibration = scaler.transform(calibration)
    calibration_scores = estimator.decision_function(scaled_calibration).reshape(-1, 1)
    platt = _fit_logistic(calibration_scores, calibration_labels)

    model = {
        "features": list(FEATURES),
        "scaler": {"mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist()},
        "coef": estimator.coef_[0].tolist(),
        "intercept": float(estimator.intercept_[0]),
        "sigmoid": {
            "input": "decision_function",
            "coef": float(platt.coef_[0, 0]),
            "intercept": float(platt.intercept_[0]),
        },
        "hyperparameters": {
            "estimator": "LogisticRegression",
            "calibration": "Platt sigmoid fitted by L2 LogisticRegression",
            "solver": "lbfgs", "penalty": "l2", "C": 1.0, "class_weight": None,
            "fit_intercept": True, "tol": TOL, "max_iter": MAX_ITER,
            "scaler": "StandardScaler(with_mean=True, with_std=True)",
        },
        "n_iter": {"estimator": int(estimator.n_iter_[0]), "sigmoid": int(platt.n_iter_[0])},
        "threshold_selection": "max calibration F1, then recall, then threshold; positive if p >= threshold",
        "sklearn_version": sklearn.__version__,
    }
    reloaded = json.loads(json.dumps(model, allow_nan=False))
    raw, calibrated = predict(reloaded, calibration)
    np.testing.assert_allclose(raw, estimator.predict_proba(scaled_calibration)[:, 1],
                               rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(calibrated, platt.predict_proba(calibration_scores)[:, 1],
                               rtol=1e-12, atol=1e-12)
    model["threshold"] = _threshold(calibrated, calibration_labels)
    return model
