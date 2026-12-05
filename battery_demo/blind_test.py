"""Blind evaluation of the committed P1 forecast models over the holdout pool.

Loads every run flagged ``holdout`` in ``data/extended/registry.jsonl``, rebuilds
the 14 P1 features with teammate 3's exact conventions (three consecutive charge
windows of at least 24 valid frames, no red alarm observed yet, a full 120 s
follow-up), and scores them with the committed frozen models. Nothing here
tunes anything: labels come only from committed truth artifacts, and the severe
event time is the deterministic plan derived from the recorded profile, the
same formula the generator used (``onset * 30 + 135``).

From the repository root:

    python -m battery_demo.blind_test                 # summary to stdout
    python -m battery_demo.blind_test --output file   # full JSON report
"""

import argparse
import csv
import json
import math
import struct
from collections import Counter, deque
from pathlib import Path

from . import extended as ext
from . import prediction

EXTENDED_ROOT = Path(__file__).resolve().parents[1] / "data" / "extended"
REPORT_DIR = Path(__file__).resolve().parents[1] / "docs" / "课程报告" / "机器学习" / "预测模型"
LINEAR_PATH = REPORT_DIR / "普通线性回归.json"
GBDT_PATH = REPORT_DIR / "梯度提升树.json"

MEASURES = prediction.MEASURES  # ("temp_max", "slope", "spread")
WINDOW_COLUMNS = {
    "temp_max": "temp_max_c", "slope": "slope_c_per_min", "spread": "spread_mv",
}
FRAME_TEMP_COLUMNS = ("temp_1_c", "temp_2_c", "temp_3_c")

# 口径对齐（2 号数据负责人决定，见 docs/data-simulation/blind-test-report.md）：
# 3 号模型的训练窗口全部来自恒流 3.2 A 充电（训练集电流 3.1–3.3 A），而扩展
# 时间轴用五阶段模式名。只有 cc（恒流，3.08–3.28 A）落在训练包络内；
# precharge（0.4–0.6 A）与 cv（0.4–1.4 A）电流远低于训练分布，按模型 scope
# 记为 outside_model_scope，不进入评分；idle 不充电。
CHARGE_MODES = ("cc",)
OUT_OF_SCOPE_MODES = ("idle", "precharge", "cv")


def _finite(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _charge_frame(row):
    temps = [_finite(row[name]) for name in FRAME_TEMP_COLUMNS]
    cells = [_finite(row[f"cell_{index:02d}_v"]) for index in range(1, 14)]
    others = [_finite(row[name]) for name in ("soc_pct", "current_a", "pack_voltage_v")]
    return (row["mode"] in CHARGE_MODES and all(value is not None for value in (*temps, *cells, *others))
            and all(value is not None for value in temps + cells))


def _load_frames(path):
    frames_by_window: dict[int, list[dict]] = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            frames_by_window.setdefault(int(row["seq"]) // ext.WINDOW_SECONDS, []).append(row)
    return frames_by_window


def _load_windows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = sorted(csv.DictReader(stream), key=lambda row: int(row["window_index"]))
    return rows


def _severe_event_seq(family, profile):
    plan = ext._fault_plan(family, profile)
    return None if plan is None else plan.severe_seq


def _observe_run(run_dir):
    """Pass one: eligibility gates and features, before joining the truth labels."""
    windows = _load_windows(run_dir / "windows.csv")
    frames_by_window = _load_frames(run_dir / "frames.csv")
    history, covered, rows = deque(maxlen=3), set(), []
    first_red = None
    for window in windows:
        end = int(window["end_seq"])
        if first_red is None and window["signal"] == "red":
            first_red = end
        valid_count = int(window["valid_count"] or 0)
        row = {"scenario_id": window["scenario"], "battery_id": window["battery_id"],
               "end_seq_excl": end, "first_red_end_seq": first_red,
               "prediction_status": "insufficient_data"}
        rows.append(row)
        if window["mode"] not in CHARGE_MODES:
            row["prediction_status"] = "outside_model_scope"
            history.clear()
            continue
        if (window["valid"] != "True" or valid_count < prediction.MIN_VALID_FRAMES
                or window["mode"] != CHARGE_MODES[0]):
            history.clear()
            continue
        frames = frames_by_window.get(int(window["window_index"]), [])
        covered.update(int(frame["seq"]) for frame in frames if _charge_frame(frame))
        history.append(window)
        if len(history) < 3:
            continue
        charge_frames = [frame for frame in frames if _charge_frame(frame)]
        if not charge_frames:
            continue
        last = max(charge_frames, key=lambda frame: int(frame["seq"]))
        # history is chronological: history[0] is oldest (l2), history[1] is l1, history[2] is newest (l0),
        # matching prediction.py and tools/p1_prospective_data.py.
        values = [float(history[lag][WINDOW_COLUMNS[measure]]) for lag in (0, 1, 2) for measure in MEASURES]
        values += [round(float(history[2][WINDOW_COLUMNS[measure]])
                         - float(history[0][WINDOW_COLUMNS[measure]]), 3) for measure in MEASURES]
        values += [float(last["soc_pct"]), float(last["current_a"])]
        row.update(zip(prediction.FEATURES, values, strict=True))
        row["prediction_status"] = "outside_model_scope" if first_red is not None else "available"
    return rows, covered


def _label(end, event, coverage):
    horizon = prediction.HORIZON
    followup = next((offset for offset in range(horizon) if end + offset not in coverage), horizon)
    if event is not None and event <= end:
        return None, "prior_event", followup
    if followup < horizon:
        return None, "incomplete_followup", followup
    if event is not None and event <= end + horizon:
        return 1, "positive", followup
    return 0, "negative", followup


def _load_models():
    models = {}
    shadow = prediction._load_model()
    models["logistic_shadow"] = {
        "model_id": shadow["model_id"],
        "threshold": shadow["threshold"],
        "flagged": lambda features: prediction._probability(shadow, features) >= shadow["threshold"],
    }
    linear = json.loads(LINEAR_PATH.read_text(encoding="utf-8"))
    models["linear_ols"] = {
        "model_id": linear["model_id"], "threshold": linear["threshold"],
        "flagged": lambda features: (math.fsum([linear["intercept"], *(
            value * weight for value, weight in zip(features, linear["coef"], strict=True))])
            >= linear["threshold"]),
    }
    gbdt = json.loads(GBDT_PATH.read_text(encoding="utf-8"))
    float_format = f"={len(prediction.FEATURES)}f"

    def gbdt_flagged(features):
        values = struct.unpack(float_format, struct.pack(float_format, *features))
        margin = gbdt["initial_log_odds"]
        for nodes in gbdt["trees"]:
            node = nodes[0]
            while isinstance(node, list):
                feature, threshold, left, right = node
                node = nodes[left if values[feature] <= threshold else right]
            margin += gbdt["hyperparameters"]["learning_rate"] * node
        sigmoid = gbdt["sigmoid"]
        log_odds = sigmoid["coef"] * margin + sigmoid["intercept"]
        probability = 1.0 / (1.0 + math.exp(-log_odds)) if log_odds >= 0 else (
            math.exp(log_odds) / (1.0 + math.exp(log_odds)))
        return probability >= gbdt["threshold"]

    models["gbdt"] = {"model_id": gbdt["model_id"], "threshold": gbdt["threshold"],
                      "flagged": gbdt_flagged}
    return models


def _confusion(labels, flags):
    tp = sum(1 for label, flag in zip(labels, flags) if label and flag)
    fp = sum(1 for label, flag in zip(labels, flags) if not label and flag)
    fn = sum(1 for label, flag in zip(labels, flags) if label and not flag)
    tn = sum(1 for label, flag in zip(labels, flags) if not label and not flag)
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = (2 * precision * recall / (precision + recall)
          if precision is not None and recall is not None and precision + recall else None)
    return {"positives": sum(labels), "negatives": len(labels) - sum(labels),
            "true_positive": tp, "false_positive": fp, "false_negative": fn,
            "true_negative": tn, "precision": precision, "recall": recall, "f1": f1}


def generate():
    registry = [json.loads(line) for line in (EXTENDED_ROOT / "registry.jsonl").read_text(
        encoding="utf-8").splitlines() if line.strip()]
    holdout = [row for row in registry if row.get("holdout")]
    if not holdout:
        raise ValueError("registry.jsonl 里没有 holdout 运行")
    models = _load_models()
    outcomes, scored = Counter(), []
    excluded = Counter()
    per_family = Counter()
    for entry in holdout:
        run_dir = EXTENDED_ROOT / entry["scenario_id"]
        rows, coverage = _observe_run(run_dir)
        event = _severe_event_seq(entry["family"], entry["profile"])
        for row in rows:
            outcome = row["prediction_status"]
            if outcome == "available":
                label, status, followup = _label(row["end_seq_excl"], event, coverage)
                outcome = status
                if label is not None:
                    row.update(label_120s=label, event_seq=event, label_status=status,
                               followup_s=followup, family=entry["family"])
                    scored.append(row)
            else:
                excluded[f"{outcome}"] += 1
            outcomes[outcome] += 1
        per_family[entry["family"]] += sum(
            1 for row in scored if row["scenario_id"] == entry["scenario_id"])
    report = {"scope": "data/extended holdout runs", "holdout_runs": len(holdout),
              "window_outcomes": dict(outcomes), "excluded_by_reason": dict(excluded),
              "labeled_windows_by_family": dict(Counter(row["family"] for row in scored)),
              "models": {}}
    for name, model in models.items():
        labels = [row["label_120s"] for row in scored]
        flags = [bool(model["flagged"]([row[feature] for feature in prediction.FEATURES]))
                 for row in scored]
        report["models"][name] = {
            "model_id": model["model_id"], "threshold": model["threshold"],
            **_confusion(labels, flags),
        }
    report["scored_rows"] = scored
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=None, help="完整 JSON 报告输出路径")
    args = parser.parse_args()
    report = generate()
    summary = {key: value for key, value in report.items() if key != "scored_rows"}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    if args.output:
        args.output.write_text(json.dumps(report, ensure_ascii=False, allow_nan=False),
                               encoding="utf-8")
        print(f"完整报告（含逐窗记录）已写入 {args.output}")


if __name__ == "__main__":
    main()
