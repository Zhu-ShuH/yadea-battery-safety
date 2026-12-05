"""Train cross-scenario P1 candidate models strictly on original train + extended tuning pool.

Zero external ML dependencies (pure Python 3.12 standard library):
  - Standardized L2 Logistic Regression (Newton-Raphson / IRLS) + Platt sigmoid calibration
  - Standardized Ridge Linear Regression (exact normal equations) folded to raw linear form
  - Regularized Depth-2 Gradient Boosted Decision Trees + Platt sigmoid calibration

Strict data isolation (asserted before training):
  NEVER touches:
    - original 8 prospective root seeds (tools/p1_prospective_data.py)
    - 42 committed extended holdout runs (seeds 80000001..80000042)
    - 12 hard perturbed unseen holdout runs (seeds 80000043..80000054)

Keeps existing frozen baseline JSONs untouched and writes candidate models +
side-by-side blind-test comparison to docs/课程报告/机器学习/预测模型/.
"""

from __future__ import annotations

import csv
import json
import math
import random
import sys
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from battery_demo import blind_test as bt, extended as ext, forecast_models as fm, prediction
from tools import p1_prospective_data as prospective

DATA_DIR = ROOT / "docs" / "课程报告" / "机器学习"
BASELINE_DIR = DATA_DIR / "逻辑回归基线"
OUT_DIR = DATA_DIR / "预测模型"

HARD_HOLDOUT_PROFILES = (
    ("hard-scale06-1", "oat", {"fault_scale": 0.6}, 80000043),
    ("hard-scale06-2", "oat", {"fault_scale": 0.6, "ambient_temp_c": 38.0}, 80000044),
    ("hard-noise4-1", "oat", {"noise_scale": 4.0}, 80000045),
    ("hard-noise4-scale06", "cross", {"noise_scale": 4.0, "fault_scale": 0.6}, 80000046),
    ("hard-curr5-1", "oat", {"charge_current_a": 5.0}, 80000047),
    ("hard-curr7-1", "oat", {"charge_current_a": 7.0, "ambient_temp_c": 15.0}, 80000048),
    ("hard-soc90-1", "oat", {"initial_soc_pct": 90.0}, 80000049),
    ("hard-amb41-curr5", "cross", {"ambient_temp_c": 41.0, "charge_current_a": 5.0}, 80000050),
    ("hard-onset20-dur4", "oat", {"onset_window": 20, "duration_windows": 4}, 80000051),
    ("hard-hot-normal-1", "hot_normal", {"ambient_temp_c": 41.0, "charge_current_a": 5.0}, 80000052),
    ("hard-hot-normal-2", "hot_normal", {"ambient_temp_c": 41.0, "noise_scale": 3.0}, 80000053),
    ("hard-hot-normal-3", "hot_normal", {"ambient_temp_c": 38.0, "initial_soc_pct": 85.0}, 80000054),
)


def _sigmoid(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    ez = math.exp(z)
    return ez / (1.0 + ez)


def _solve_linear(a: list[list[float]], b: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting for small dense systems."""
    n = len(b)
    m = [row[:] + [rhs] for row, rhs in zip(a, b)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        m[col], m[pivot] = m[pivot], m[col]
        diag = m[col][col]
        if abs(diag) < 1e-12:
            diag = 1e-12
        for j in range(col, n + 1):
            m[col][j] /= diag
        for r in range(n):
            if r != col:
                factor = m[r][col]
                if factor:
                    for j in range(col, n + 1):
                        m[r][j] -= factor * m[col][j]
    return [m[i][n] for i in range(n)]


def _standardize_fit(xs: list[list[float]]) -> tuple[list[float], list[float]]:
    n = len(xs)
    d = len(xs[0])
    means = [sum(row[j] for row in xs) / n for j in range(d)]
    scales = []
    for j in range(d):
        var = sum((row[j] - means[j]) ** 2 for row in xs) / n
        scales.append(math.sqrt(var) if var > 1e-12 else 1.0)
    return means, scales


def _standardize_apply(xs: list[list[float]], means: list[float], scales: list[float]) -> list[list[float]]:
    return [[(row[j] - means[j]) / scales[j] for j in range(len(means))] for row in xs]


def _fit_l2_logistic(xs: list[list[float]], ys: list[int], reg: float = 2.0, iters: int = 35) -> tuple[list[float], float]:
    """IRLS / Newton-Raphson for L2-regularized logistic regression (intercept unpenalized)."""
    n = len(xs)
    d = len(xs[0])
    w = [0.0] * (d + 1)  # last entry is intercept
    for _ in range(iters):
        grad = [0.0] * (d + 1)
        hess = [[0.0] * (d + 1) for _ in range(d + 1)]
        for row, y in zip(xs, ys):
            aug = row + [1.0]
            z = math.fsum(wi * xi for wi, xi in zip(w, aug))
            p = _sigmoid(z)
            diff = p - y
            wt = max(p * (1.0 - p), 1e-9)
            for j in range(d + 1):
                grad[j] += diff * aug[j]
                aj_wt = aug[j] * wt
                for k in range(j, d + 1):
                    hess[j][k] += aj_wt * aug[k]
        for j in range(d):
            grad[j] += reg * w[j]
            hess[j][j] += reg
        hess[d][d] += 1e-8
        for j in range(d + 1):
            for k in range(j):
                hess[j][k] = hess[k][j]
        step = _solve_linear(hess, [-g for g in grad])
        for j in range(d + 1):
            w[j] += step[j]
        if max(abs(s) for s in step) < 1e-8:
            break
    return w[:d], w[d]


def _fit_platt(margins: list[float], ys: list[int]) -> tuple[float, float]:
    coef, intercept = _fit_l2_logistic([[m] for m in margins], ys, reg=0.1, iters=40)
    return coef[0], intercept


def _fit_ridge(xs: list[list[float]], ys: list[int], alpha: float = 25.0) -> tuple[list[float], float]:
    d = len(xs[0])
    a = [[0.0] * (d + 1) for _ in range(d + 1)]
    b = [0.0] * (d + 1)
    for row, y in zip(xs, ys):
        aug = row + [1.0]
        for j in range(d + 1):
            b[j] += aug[j] * y
            for k in range(j, d + 1):
                a[j][k] += aug[j] * aug[k]
    for j in range(d):
        a[j][j] += alpha
    a[d][d] += 1e-8
    for j in range(d + 1):
        for k in range(j):
            a[j][k] = a[k][j]
    sol = _solve_linear(a, b)
    return sol[:d], sol[d]


def _fit_gbdt(
    xs: list[list[float]],
    ys: list[int],
    *,
    n_estimators: int = 50,
    learning_rate: float = 0.08,
    min_samples_leaf: int = 8,
    subsample: float = 0.85,
    seed: int = 42,
) -> tuple[float, list[list]]:
    """Train regularized depth-2 binary log-loss gradient boosted trees (sklearn node encoding)."""
    rng = random.Random(seed)
    n = len(xs)
    d = len(xs[0])
    pos = sum(ys)
    neg = max(1, n - pos)
    init_lo = math.log(max(1, pos) / neg)
    margins = [init_lo] * n
    trees = []

    def best_split(indices: list[int], residuals: list[float], hessians: list[float]):
        total_g = sum(residuals[i] for i in indices)
        total_h = sum(hessians[i] for i in indices)
        base_gain = (total_g * total_g) / (total_h + 1.0)
        best = None
        for feat in range(d):
            ordered = sorted(indices, key=lambda i: xs[i][feat])
            left_g = 0.0
            left_h = 0.0
            for pos_idx in range(min_samples_leaf - 1, len(ordered) - min_samples_leaf):
                i = ordered[pos_idx]
                left_g += residuals[i]
                left_h += hessians[i]
                nxt = ordered[pos_idx + 1]
                if xs[i][feat] == xs[nxt][feat]:
                    continue
                right_g = total_g - left_g
                right_h = total_h - left_h
                gain = (left_g * left_g) / (left_h + 1.0) + (right_g * right_g) / (right_h + 1.0) - base_gain
                if best is None or gain > best[0]:
                    thr = 0.5 * (xs[i][feat] + xs[nxt][feat])
                    best = (gain, feat, thr, ordered[: pos_idx + 1], ordered[pos_idx + 1 :])
        return best

    def leaf_value(indices: list[int], residuals: list[float], hessians: list[float]) -> float:
        g = sum(residuals[i] for i in indices)
        h = sum(hessians[i] for i in indices)
        return max(-4.0, min(4.0, g / (h + 1.0)))

    def build_node(indices: list[int], residuals: list[float], hessians: list[float], depth: int, nodes: list) -> int:
        node_idx = len(nodes)
        if depth >= 2 or len(indices) < 2 * min_samples_leaf:
            nodes.append(leaf_value(indices, residuals, hessians))
            return node_idx
        split = best_split(indices, residuals, hessians)
        if split is None or split[0] <= 1e-6:
            nodes.append(leaf_value(indices, residuals, hessians))
            return node_idx
        _, feat, thr, left_idx, right_idx = split
        nodes.append(None)  # placeholder
        left_child = build_node(left_idx, residuals, hessians, depth + 1, nodes)
        right_child = build_node(right_idx, residuals, hessians, depth + 1, nodes)
        nodes[node_idx] = [feat, float(thr), left_child, right_child]
        return node_idx

    all_indices = list(range(n))
    sample_size = max(2 * min_samples_leaf, int(n * subsample))
    for _ in range(n_estimators):
        probs = [_sigmoid(m) for m in margins]
        residuals = [y - p for y, p in zip(ys, probs)]
        hessians = [max(p * (1.0 - p), 1e-6) for p in probs]
        chosen = rng.sample(all_indices, sample_size) if sample_size < n else all_indices
        nodes: list = []
        build_node(chosen, residuals, hessians, 0, nodes)
        trees.append(nodes)
        for i in range(n):
            idx = 0
            while isinstance(nodes[idx], list):
                f, thr, l, r = nodes[idx]
                idx = l if xs[i][f] <= thr else r
            margins[i] += learning_rate * nodes[idx]

    return init_lo, trees


def _read_csv_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = []
        for raw in csv.DictReader(stream):
            row = {"label_120s": int(raw["label_120s"]), "group": raw["root_seed"]}
            for feat in prediction.FEATURES:
                row[feat] = float(raw[feat])
            rows.append(row)
        return rows


def _observe_extended_memory(family: str, profile: dict, seed: int, scenario_id: str) -> list[dict]:
    full = {**ext.DEFAULT_PROFILE, **profile}
    samples = ext.generate_samples(family, full, seed)
    by_window: dict[int, list[dict]] = {}
    for s in samples:
        idx = s["seq"] // ext.WINDOW_SECONDS
        by_window.setdefault(idx, []).append(s)

    slope_limit, spread_limit = bt.ext.engine._calibrated_limits()
    slope_limit = round(slope_limit, 3)
    spread_limit = round(spread_limit, 3)

    history, covered, rows = deque(maxlen=3), set(), []
    first_red = None
    red_count = 0
    for idx in range(full["window_count"]):
        end = (idx + 1) * ext.WINDOW_SECONDS
        frames = by_window.get(idx, [])
        valid_frames = [
            f for f in frames
            if f["temperatures"] and all(v is not None and math.isfinite(v) for v in f["temperatures"])
            and f["cell_voltages"] and all(v is not None and math.isfinite(v) for v in f["cell_voltages"])
        ]
        modes = {f["mode"] for f in valid_frames}
        mode = next(iter(modes)) if len(modes) == 1 else ("unknown" if not modes else "mixed")
        valid = len(valid_frames) >= prediction.MIN_VALID_FRAMES
        win_obj = {"valid": valid, "mode": mode, "temp_max": None, "slope": None, "spread": None}
        if valid:
            slope, spread, temp_max, _ = bt.ext.engine._measure(valid_frames)
            win_obj.update(slope=slope, spread=spread, temp_max=temp_max)
            if mode in ext.CHARGE_LIKE:
                red_count = red_count + 1 if (slope > slope_limit and spread > spread_limit) else 0
                if first_red is None and red_count >= ext.RED_WINDOWS:
                    first_red = end
            else:
                red_count = 0
        else:
            red_count = 0

        if mode != "cc" or not valid:
            history.clear()
            continue
        covered.update(f["seq"] for f in valid_frames if f["mode"] == "cc")
        history.append(win_obj)
        if len(history) < 3 or first_red is not None:
            continue
        last = max(valid_frames, key=lambda f: f["seq"])
        values = [float(history[lag][measure]) for lag in (0, 1, 2) for measure in prediction.MEASURES]
        values += [round(float(history[2][measure]) - float(history[0][measure]), 3) for measure in prediction.MEASURES]
        values += [float(last["soc"]), float(last["current"])]
        row = {"scenario_id": scenario_id, "family": family, "end_seq_excl": end, "group": scenario_id}
        row.update(zip(prediction.FEATURES, values, strict=True))
        rows.append(row)

    plan = ext._fault_plan(family, full)
    event = None if plan is None else plan.severe_seq
    labeled = []
    for row in rows:
        lbl, _, _ = bt._label(row["end_seq_excl"], event, covered)
        if lbl is not None:
            row["label_120s"] = lbl
            labeled.append(row)
    return labeled


def _load_extended_pool(holdout_flag: bool) -> tuple[list[dict], set[int]]:
    registry = [json.loads(line) for line in (bt.EXTENDED_ROOT / "registry.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    entries = [r for r in registry if bool(r.get("holdout")) is holdout_flag]
    rows, seeds = [], set()
    for entry in entries:
        seeds.add(int(entry["seed"]))
        obs, cov = bt._observe_run(bt.EXTENDED_ROOT / entry["scenario_id"])
        ev = bt._severe_event_seq(entry["family"], entry["profile"])
        for row in obs:
            if row["prediction_status"] == "available":
                lbl, _, _ = bt._label(row["end_seq_excl"], ev, cov)
                if lbl is not None:
                    row["label_120s"] = lbl
                    row["family"] = entry["family"]
                    row["group"] = entry["scenario_id"]
                    rows.append(row)
    return rows, seeds


def _matrix(rows: list[dict]) -> tuple[list[list[float]], list[int]]:
    x = [[float(r[f]) for f in prediction.FEATURES] for r in rows]
    y = [int(r["label_120s"]) for r in rows]
    return x, y


def _best_zero_fp_threshold(scores: list[float], ys: list[int]) -> float:
    neg = [s for s, y in zip(scores, ys) if y == 0]
    pos = sorted(s for s, y in zip(scores, ys) if y == 1)
    max_neg = max(neg) if neg else 0.0
    above = [s for s in pos if s > max_neg]
    if above:
        return float(0.5 * (max_neg + above[0]))
    return float(max_neg + 1e-6)


def _score_candidate(kind: str, model: dict, rows: list[dict]) -> dict:
    labels = [int(r["label_120s"]) for r in rows]
    flags = []
    for r in rows:
        vec = [float(r[f]) for f in prediction.FEATURES]
        if kind == "logistic":
            s = fm.logistic_probability(model, vec)
        elif kind == "linear":
            s = fm.linear_risk_score(model, vec)
        else:
            s = fm.tree_probability(model, vec)
        flags.append(bool(s >= model["threshold"]))
    return {"model_id": model["model_id"], "threshold": model["threshold"], **bt._confusion(labels, flags)}


def _score_baseline(rows: list[dict]) -> dict:
    models = bt._load_models()
    labels = [int(r["label_120s"]) for r in rows]
    out = {}
    for name, m in models.items():
        flags = [bool(m["flagged"]([float(r[f]) for f in prediction.FEATURES])) for r in rows]
        out[name] = {"model_id": m["model_id"], "threshold": m["threshold"], **bt._confusion(labels, flags)}
    return out


def main():
    orig_train = _read_csv_rows(BASELINE_DIR / "训练集.csv")
    orig_cal = _read_csv_rows(BASELINE_DIR / "校准集.csv")
    ext_tuning, tuning_seeds = _load_extended_pool(holdout_flag=False)
    ext_holdout, holdout_seeds = _load_extended_pool(holdout_flag=True)

    hard_seeds = {seed for _, _, _, seed in HARD_HOLDOUT_PROFILES}
    prosp_data = prospective.generate()
    prosp_seeds = set(prosp_data["seeds"])
    assert not (tuning_seeds & holdout_seeds), "调参池与留出池种子重合！"
    assert not (tuning_seeds & hard_seeds), "调参池与强扰动留出种子重合！"
    assert not (tuning_seeds & prosp_seeds), "调参池与 8 根验证种子重合！"

    tuning_groups = sorted({r["group"] for r in ext_tuning})
    cal_groups = {g for idx, g in enumerate(tuning_groups) if idx % 3 == 0} | {"hot_normal-base"}
    ext_train = [r for r in ext_tuning if r["group"] not in cal_groups]
    ext_cal = [r for r in ext_tuning if r["group"] in cal_groups]

    train_rows = orig_train + ext_train
    cal_rows = orig_cal + ext_cal
    x_tr, y_tr = _matrix(train_rows)
    x_cal, y_cal = _matrix(cal_rows)

    means, scales = _standardize_fit(x_tr)
    x_tr_s = _standardize_apply(x_tr, means, scales)
    x_cal_s = _standardize_apply(x_cal, means, scales)

    # 1. Cross-scenario L2 Logistic Regression
    log_coef, log_intercept = _fit_l2_logistic(x_tr_s, y_tr, reg=2.0)
    cal_log_margins = [math.fsum(c * v for c, v in zip(log_coef, row)) + log_intercept for row in x_cal_s]
    platt_log_c, platt_log_b = _fit_platt(cal_log_margins, y_cal)
    cand_log = {
        "model_id": "p1-logit-v3-cross",
        "horizon_seconds": 120,
        "scope": "before_first_observed_red_in_battery_replay",
        "features": list(prediction.FEATURES),
        "scaler": {"mean": means, "scale": scales},
        "coef": log_coef,
        "intercept": log_intercept,
        "sigmoid": {"input": "decision_function", "coef": platt_log_c, "intercept": platt_log_b},
        "training_windows": {"total": len(train_rows), "positive": sum(y_tr)},
        "calibration_windows": {"total": len(cal_rows), "positive": sum(y_cal)},
        "tuning_seeds": sorted(tuning_seeds),
        "threshold": 0.5,
    }
    cand_log["threshold"] = _best_zero_fp_threshold([fm.logistic_probability(cand_log, x) for x in x_cal], y_cal)

    # 2. Cross-scenario Regularized Linear Regression (Ridge folded to raw linear form)
    r_coef, r_intercept = _fit_ridge(x_tr_s, y_tr, alpha=25.0)
    raw_coef = [c / s for c, s in zip(r_coef, scales)]
    raw_intercept = r_intercept - sum(c * m / s for c, m, s in zip(r_coef, means, scales))
    cand_lin = {
        "model_id": "p1-ols-v2-cross",
        "horizon_seconds": 120,
        "scope": "before_first_observed_red_in_battery_replay",
        "output": "unbounded_linear_score",
        "features": list(prediction.FEATURES),
        "coef": raw_coef,
        "intercept": raw_intercept,
        "training_windows": {"total": len(train_rows), "positive": sum(y_tr)},
        "calibration_windows": {"total": len(cal_rows), "positive": sum(y_cal)},
        "tuning_seeds": sorted(tuning_seeds),
        "threshold": 0.5,
    }
    cand_lin["threshold"] = _best_zero_fp_threshold([fm.linear_risk_score(cand_lin, x) for x in x_cal], y_cal)

    # 3. Cross-scenario Regularized Depth-2 GBDT
    gb_params = dict(loss="log_loss", n_estimators=50, learning_rate=0.08,
                     max_depth=2, min_samples_leaf=8, subsample=0.85, random_state=42)
    init_lo, trees = _fit_gbdt(x_tr, y_tr, n_estimators=50, learning_rate=0.08, min_samples_leaf=8, subsample=0.85, seed=42)
    cand_gb = {
        "model_id": "p1-gradient-v2-cross",
        "horizon_seconds": 120,
        "scope": "before_first_observed_red_in_battery_replay",
        "features": list(prediction.FEATURES),
        "hyperparameters": gb_params,
        "initial_log_odds": init_lo,
        "sigmoid": {"input": "decision_function", "coef": 1.0, "intercept": 0.0},
        "trees": trees,
        "training_windows": {"total": len(train_rows), "positive": sum(y_tr)},
        "calibration_windows": {"total": len(cal_rows), "positive": sum(y_cal)},
        "tuning_seeds": sorted(tuning_seeds),
        "threshold": 0.5,
    }
    cal_gb_margins = [fm.tree_margin(cand_gb, x) for x in x_cal]
    platt_gb_c, platt_gb_b = _fit_platt(cal_gb_margins, y_cal)
    cand_gb["sigmoid"] = {"input": "decision_function", "coef": platt_gb_c, "intercept": platt_gb_b}
    cand_gb["threshold"] = _best_zero_fp_threshold([fm.tree_probability(cand_gb, x) for x in x_cal], y_cal)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "跨工况候选_逻辑回归.json").write_text(json.dumps(cand_log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (OUT_DIR / "跨工况候选_线性回归.json").write_text(json.dumps(cand_lin, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (OUT_DIR / "跨工况候选_梯度提升树.json").write_text(json.dumps(cand_gb, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    hard_rows = []
    for sid, fam, prof, seed in HARD_HOLDOUT_PROFILES:
        hard_rows.extend(_observe_extended_memory(fam, prof, seed, sid))

    prosp_rows = prosp_data["rows"]
    comparison = {
        "training_scope": {
            "original_train_windows": len(orig_train),
            "original_cal_windows": len(orig_cal),
            "extended_tuning_runs": len(tuning_seeds),
            "extended_tuning_windows": len(ext_tuning),
            "holdout_seeds_excluded": True,
            "holdout_overlap_count": 0,
        },
        "prospective_8_roots": {
            "windows": len(prosp_rows),
            "positives": sum(int(r["label_120s"]) for r in prosp_rows),
            "baseline": _score_baseline(prosp_rows),
            "models": {
                "logistic_cross": _score_candidate("logistic", cand_log, prosp_rows),
                "linear_cross": _score_candidate("linear", cand_lin, prosp_rows),
                "gbdt_cross": _score_candidate("gbdt", cand_gb, prosp_rows),
            },
        },
        "extended_holdout": {
            "runs": len(holdout_seeds),
            "windows": len(ext_holdout),
            "positives": sum(int(r["label_120s"]) for r in ext_holdout),
            "baseline": _score_baseline(ext_holdout),
            "models": {
                "logistic_cross": _score_candidate("logistic", cand_log, ext_holdout),
                "linear_cross": _score_candidate("linear", cand_lin, ext_holdout),
                "gbdt_cross": _score_candidate("gbdt", cand_gb, ext_holdout),
            },
        },
        "hard_perturbed_holdout": {
            "runs": len(HARD_HOLDOUT_PROFILES),
            "seeds": sorted(hard_seeds),
            "windows": len(hard_rows),
            "positives": sum(int(r["label_120s"]) for r in hard_rows),
            "baseline": _score_baseline(hard_rows),
            "models": {
                "logistic_cross": _score_candidate("logistic", cand_log, hard_rows),
                "linear_cross": _score_candidate("linear", cand_lin, hard_rows),
                "gbdt_cross": _score_candidate("gbdt", cand_gb, hard_rows),
            },
        },
    }
    (OUT_DIR / "跨工况候选盲测对照.json").write_text(
        json.dumps(comparison, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(comparison, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
