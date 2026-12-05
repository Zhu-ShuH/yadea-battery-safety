"""Train and evaluate the offline, root-seed-held-out P1 simulation baseline."""

import argparse
import csv
import hashlib
import json
import math
import os
import re
import shutil
import tempfile
from collections import Counter
from pathlib import Path

from p1_baseline_metrics import evaluate
from p1_logistic_model import FEATURES, fit_model, predict


DATA = Path(__file__).resolve().parents[1] / "docs" / "课程报告" / "机器学习"
FEATURE_FILE = "充电窗口特征表.csv"
LABEL_FILE = "未来120秒事件标签表.csv"
KEY = ("replay_key", "battery_id", "end_seq_excl")
META = (*KEY, "score_time_utc")
SPLITS = {"train": "训练集", "calibration": "校准集", "test": "测试集"}
STATUSES = {"positive": 1, "negative": 0, "incomplete_followup": None, "prior_event": None}
MODEL_ID = "p1-logit-v1"


def read_index(path, required):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        header = reader.fieldnames or []
        if len(header) != len(set(header)) or not set(required).issubset(header):
            raise ValueError(f"{path.name}: header does not match the data contract")
        indexed = {}
        for row in reader:
            key = tuple(row[k] for k in KEY)
            if not all(key) or key in indexed:
                raise ValueError(f"{path.name}: missing or duplicate key {key}")
            indexed[key] = row
    return indexed


def load_observations(data_dir):
    features = read_index(data_dir / FEATURE_FILE, (*META, *FEATURES))
    labels = read_index(data_dir / LABEL_FILE, (*META, "label_status", "label_120s",
                                              "event_seq", "horizon_end_seq", "followup_s"))
    if features.keys() != labels.keys():
        raise ValueError("Feature and target key sets differ")
    observations = []
    for key, sample in features.items():
        target = labels[key]
        match = re.fullmatch(r"SIM-(\d+)-F01", sample["replay_key"])
        if not match or target["score_time_utc"] != sample["score_time_utc"]:
            raise ValueError(f"{key}: inconsistent replay ID or scoring time")
        t = int(sample["end_seq_excl"])
        event = int(target["event_seq"]) if target["event_seq"] else None
        followup = int(target["followup_s"])
        if not 0 <= followup <= 120 or int(target["horizon_end_seq"]) != t + 120:
            raise ValueError(f"{key}: invalid horizon")
        if event is not None and event <= t:
            status = "prior_event"
        elif followup < 120:
            status = "incomplete_followup"
        elif event is not None and event <= t + 120:
            status = "positive"
        else:
            status = "negative"
        label = STATUSES[status]
        if target["label_status"] != status or target["label_120s"] != ("" if label is None else str(label)):
            raise ValueError(f"{key}: target and audit fields disagree")
        measures = {name: float(sample[name]) for name in FEATURES}
        if not all(math.isfinite(x) for x in measures.values()):
            raise ValueError(f"{key}: non-finite feature")
        observations.append({
            **{name: sample[name] for name in META}, **measures,
            "root_seed": int(match[1]), "end_seq_excl": t, "event_seq": event,
            "label_status": status, "label_120s": label,
        })
    return observations


def partition(observations):
    roots = {row["root_seed"] for row in observations}
    default_seed = 20261204
    if default_seed not in roots or len(roots) != 12:
        raise ValueError("This fixed 7/2/3 experiment expects the 12-root simulation batch")
    # The published example seed stays in training. Sort the other roots without
    # consulting labels or model outcomes; no score-level shuffling or splitting.
    def order(seed):
        return hashlib.sha256(f"{MODEL_ID}:{seed}".encode("ascii")).digest()

    other = sorted(roots - {default_seed}, key=order)
    membership = {"train": [default_seed, *other[:6]], "calibration": other[6:8], "test": other[8:]}
    manifest, groups = [], {}
    for split, seeds in membership.items():
        subset = [row for row in observations if row["root_seed"] in seeds]
        groups[split] = subset
        counts = Counter((row["root_seed"], row["label_status"]) for row in subset)
        for seed in seeds:
            statuses = {status: counts[seed, status] for status in STATUSES}
            manifest.append({"root_seed": seed, "split": split, "total": sum(statuses.values()), **statuses})
    return groups, manifest


def eligible(rows):
    return [row for row in rows if row["label_120s"] is not None]


def matrix(rows):
    return [[row[name] for name in FEATURES] for row in rows]


def v1_alert(row):
    # For these adjacent valid charge windows, a current v1 yellow or red
    # signal requires two consecutive exceedances in at least one channel.
    return int((row["slope_cmin_l0"] > 1.230 and row["slope_cmin_l1"] > 1.230)
               or (row["spread_mv_l0"] > 20.000 and row["spread_mv_l1"] > 20.000))


def score(model, rows):
    raw, calibrated = predict(model, matrix(rows))
    return [{**row, "raw_probability": float(p0), "probability": float(p),
             "predicted": int(p >= model["threshold"]), "rule_predicted": v1_alert(row)}
            for row, p0, p in zip(rows, raw, calibrated, strict=True)]


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_bundle(stage, data_dir):
    from p1_baseline_report import render_report

    groups, manifest = partition(load_observations(data_dir))
    write_csv(stage / "根种子划分.csv", list(manifest[0]), manifest)
    supervised = {split: eligible(rows) for split, rows in groups.items()}
    for split, rows in supervised.items():
        write_csv(stage / (SPLITS[split] + ".csv"), ("root_seed", *META, *FEATURES, "label_120s"), rows)

    train, cal = supervised["train"], supervised["calibration"]
    model = fit_model(matrix(train), [r["label_120s"] for r in train],
                      matrix(cal), [r["label_120s"] for r in cal])
    model.update({
        "model_id": MODEL_ID, "horizon_seconds": 120,
        "split_roots": {split: [m["root_seed"] for m in manifest if m["split"] == split] for split in SPLITS},
        "input_sha256": {name: hashlib.sha256((data_dir / name).read_bytes()).hexdigest()
                         for name in (FEATURE_FILE, LABEL_FILE)},
    })
    model_path = stage / "模型参数.json"
    write_json(model_path, model)
    frozen = json.loads(model_path.read_text(encoding="utf-8"))
    results, test_rows = {}, []
    for split, rows in groups.items():
        scored = score(frozen, rows)
        results[split] = evaluate(eligible(scored))
        if split == "test":
            test_rows = scored
    test_by_seed = {
        str(seed): evaluate(eligible([r for r in test_rows if r["root_seed"] == seed]))
        for seed in frozen["split_roots"]["test"]
    }
    metrics = {"splits": results, "test_by_seed": test_by_seed}
    write_csv(stage / "测试集预测.csv", ("root_seed", *META, "label_status", "label_120s", "event_seq",
              "raw_probability", "probability", "predicted", "rule_predicted"), test_rows)
    write_json(stage / "评估指标.json", metrics)
    (stage / "评估报告.md").write_text(render_report(metrics, frozen, manifest, test_rows), encoding="utf-8")


def run(data_dir, output_dir):
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output_dir.parent) as temp:
        stage = Path(temp) / "results"
        stage.mkdir()
        write_bundle(stage, data_dir)
        if not output_dir.exists():
            stage.rename(output_dir)
            return
        # Only replace this run's named outputs, and restore the previous files
        # if one of them is open and Windows refuses a later replacement.
        backup = Path(temp) / "backup"
        backup.mkdir()
        installed = []
        try:
            for source in sorted(stage.iterdir()):
                target = output_dir / source.name
                if target.exists():
                    shutil.copyfile(target, backup / target.name)
                os.replace(source, target)
                installed.append(target)
        except OSError:
            for target in reversed(installed):
                original = backup / target.name
                if original.exists():
                    os.replace(original, target)
                else:
                    target.unlink()
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    destination = args.output_dir or args.data_dir / "逻辑回归基线"
    run(args.data_dir, destination)
    print(destination.resolve())
