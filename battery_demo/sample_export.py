"""Export fixed-seed sample data for the other workstreams.

Frames and window features come from the simulation engine only. Injection
truth is written to a separate file, so online detection, frontend mock data and
analysis inputs never need to read it.

The seed range is the one the replay API accepts: 0 to 2**32 - 1.

Run from the repository root:

    python -m battery_demo.sample_export            # rewrite data/samples
    python -m battery_demo.sample_export --check    # verify the committed files
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import platform
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from importlib.resources import files as package_files
from pathlib import Path

from . import engine
from .evaluation import compare, scenario_labels

SAMPLE_SCENARIOS = ("anomaly", "normal", "gap", "spike")
HORIZON_SECONDS = 120
CASE_WINDOW_INDEX = 3
ROOT = Path(__file__).resolve().parents[1]
TRUTH_NOTE = "只供离线评估和验收读取。在线检测、前端特征和研判输入不得读取本文件。"
SEED_MIN, SEED_MAX = 0, 2**32 - 1
# Manifest keys that may legitimately differ between two exports of the same data.
VOLATILE_KEYS = ("generated_at", "generator")
STABLE_GENERATOR_KEYS = ("repository", "module", "exporter", "engine_sha256", "rule_profiles_sha256")


def check_seed(seed):
    """Accept exactly the seeds the replay API accepts (POST /api/battery/replays)."""
    engine._check_seed(seed)
    if not SEED_MIN <= seed <= SEED_MAX:
        raise ValueError(f"Seed must be between {SEED_MIN} and {SEED_MAX}")


def _seed_argument(text):
    try:
        seed = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("种子必须是整数") from None
    if not SEED_MIN <= seed <= SEED_MAX:
        raise argparse.ArgumentTypeError(f"种子取值范围为 {SEED_MIN} 至 {SEED_MAX}，与回放接口一致")
    return seed


def _event_risk():
    """Mirror the store's event bookkeeping, i.e. what `packs[].severity` shows.

    A window signal opens an event; a yellow event turns red on a red signal; three
    calm windows close a yellow event; a red event stays visible for the replay.
    """
    state = {"red": False, "yellow": False, "calm_streak": 0}

    def feed(feature, signal):
        calm = (
            feature["valid"] and feature["mode"] == "charge"
            and feature["slope"] is not None and feature["spread"] is not None
            and feature["slope"] <= feature["slope_limit"] and feature["spread"] <= feature["spread_limit"]
        )
        state["calm_streak"] = state["calm_streak"] + 1 if calm else 0
        if signal and not state["red"]:
            if state["yellow"]:
                state["yellow"], state["red"] = False, signal == "red"
            else:
                state["yellow"], state["red"] = signal == "yellow", signal == "red"
        if state["calm_streak"] >= 3:
            state["yellow"] = False
        return "red" if state["red"] else "yellow" if state["yellow"] else "normal"

    return feed


def replay(scenario, seed, battery_id, rule_version=engine.DEFAULT_RULE):
    """Yield (feature, samples, detector_state, signal) for every window in simulation order."""
    state = None
    for index in range(engine.TOTAL_WINDOWS):
        result = engine.evaluate_window(scenario, seed, battery_id, index, state, rule_version)
        state = result[2]
        yield result


def _show(value):
    return "" if value is None else value


def _sim_time(seq):
    return (engine._BASE_TIME + timedelta(seconds=seq)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _csv(rows):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def _json(document):
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def frame_rows(scenario, seed, pack, rule_version):
    prefix = {
        "scenario": scenario,
        "seed": seed,
        "battery_id": pack["battery_id"],
        "model": pack["model"],
        "batch": pack["batch"],
        "firmware": pack["firmware"],
        "rule_version": rule_version,
    }
    for _, samples, _, _ in replay(scenario, seed, pack["battery_id"], rule_version):
        for sample in samples:
            row = {
                **prefix,
                "seq": sample["seq"],
                "ts": sample["ts"],
                "mode": sample["mode"],
                "soc_pct": sample["soc"],
                "pack_voltage_v": sample["pack_voltage"],
                "current_a": sample["current"],
            }
            for index, value in enumerate(sample["temperatures"], 1):
                row[f"temp_{index}_c"] = value
            for index, value in enumerate(sample["cell_voltages"], 1):
                row[f"cell_{index:02d}_v"] = value
            row["temp_max_c"] = max(sample["temperatures"])
            row["cell_spread_mv"] = round(1000 * (max(sample["cell_voltages"]) - min(sample["cell_voltages"])), 1)
            yield row


def window_rows(scenario, seed, pack, rule_version):
    prefix = {
        "scenario": scenario,
        "seed": seed,
        "battery_id": pack["battery_id"],
        "rule_version": rule_version,
    }
    risk = _event_risk()
    for feature, samples, state, signal in replay(scenario, seed, pack["battery_id"], rule_version):
        yield {
            **prefix,
            "window_index": feature["window_index"],
            "window_no": feature["window_index"] + 1,
            "start_seq": feature["start_seq"],
            "end_seq": feature["end_seq"],
            "first_sample_ts": samples[0]["ts"] if samples else "",
            "last_sample_ts": samples[-1]["ts"] if samples else "",
            "mode": feature["mode"],
            "valid": int(feature["valid"]),
            "valid_count": feature["valid_count"],
            "data_status": "valid" if feature["valid"] else "insufficient",
            "slope_c_per_min": _show(feature["slope"]),
            "spread_mv": _show(feature["spread"]),
            "temp_max_c": _show(feature["temp_max"]),
            "soc_pct": _show(feature["soc"]),
            "slope_limit_c_per_min": feature["slope_limit"],
            "spread_limit_mv": feature["spread_limit"],
            "temperature_streak": state["temperature_count"],
            "spread_streak": state["spread_count"],
            "red_streak": state["red_count"],
            "reason_codes": "|".join(feature["reason_codes"]),
            "confirmed_reason_codes": "|".join(feature["confirmed_reason_codes"]),
            "signal": signal or "none",
            "event_risk": risk(feature, signal),
        }


def _fleet_summary(seed, rule_version):
    rows = []
    for pack in engine.packs("fleet"):
        risk = _event_risk()
        signals, risks = [], []
        for feature, _, _, signal in replay("fleet", seed, pack["battery_id"], rule_version):
            signals.append(signal or "none")
            risks.append(risk(feature, signal))
        yellow = [number for number, signal in enumerate(signals, 1) if signal == "yellow"]
        red = [number for number, signal in enumerate(signals, 1) if signal == "red"]
        rows.append(
            {
                "scenario": "fleet",
                "seed": seed,
                "battery_id": pack["battery_id"],
                "model": pack["model"],
                "batch": pack["batch"],
                "firmware": pack["firmware"],
                "rule_version": rule_version,
                "first_yellow_window_no": yellow[0] if yellow else "",
                "first_red_window_no": red[0] if red else "",
                "red_window_count": len(red),
                "final_signal": signals[-1],
                "final_risk": risks[-1],
            }
        )
    return rows


def _truth(seed, rule_version):
    scenarios = {}
    for scenario in ("fleet", "anomaly", "gap"):
        labels = {}
        for battery_id, label in scenario_labels(scenario, seed).items():
            labels[battery_id] = {
                "onset_seq": label["onset_seq"],
                "severe_seq": label["severe_seq"],
                "onset_ts": _sim_time(label["onset_seq"]),
                "severe_ts": _sim_time(label["severe_seq"]),
            }
        scenarios[scenario] = {"labels": labels}

    plan = engine._fault_plan("anomaly", seed, "A01")
    features = [feature for feature, _, _, _ in replay("anomaly", seed, "A01", rule_version)]
    # The fourth window closes at 120 simulated seconds; only the three closed
    # windows up to that point may serve as prediction evidence.
    closed = features[: CASE_WINDOW_INDEX + 1]
    evidence = closed[-3:]
    window_end = closed[-1]["end_seq"]
    horizon_end = window_end + HORIZON_SECONDS
    within_horizon = window_end < plan.severe_seq <= horizon_end
    return {
        "schema_version": "battery.truth.v1",
        "seed": seed,
        "rule_version": rule_version,
        "usage": TRUTH_NOTE,
        "scenarios": scenarios,
        "events_without_fault_plan": {
            "normal": "全程不注入异常。",
            "spike": "第 5 窗第 15 秒（seq 135）有 1 秒干扰，不属于持续异常，不设锚点。",
        },
        "prediction_regression_case": {
            "battery_id": "A01",
            "scenario": "anomaly",
            "window_end_seq": window_end,
            "window_end_ts": _sim_time(window_end),
            "horizon_seconds": HORIZON_SECONDS,
            "evidence_window_indexes": [feature["window_index"] for feature in evidence],
            "evidence_window_nos": [feature["window_index"] + 1 for feature in evidence],
            "evidence_all_valid_charge": all(
                feature["valid"] and feature["mode"] == "charge" for feature in evidence
            ),
            "anchor_seq": plan.severe_seq,
            "anchor_within_horizon": within_horizon,
            "label": "positive" if within_horizon else "negative",
            "note": "只证明窗口与锚点的位置关系，不代表模型能在黄警前触发。",
        },
        # Mean lead and delay are distances to the injection anchors, so they stay offline.
        "offline_evaluation": compare("fleet", seed),
    }


def _expected(windows):
    def first(scenario, level):
        return next(
            (row["window_no"] for row in windows[scenario] if row["signal"] == level), None
        )

    def evidence(number):
        if number is None:
            return None
        row = next(row for row in windows["anomaly"] if row["window_no"] == number)
        return {
            "window_no": row["window_no"],
            "start_seq": row["start_seq"],
            "end_seq": row["end_seq"],
            "slope_c_per_min": row["slope_c_per_min"],
            "spread_mv": row["spread_mv"],
            "slope_limit_c_per_min": row["slope_limit_c_per_min"],
            "spread_limit_mv": row["spread_limit_mv"],
        }

    yellow, red = first("anomaly", "yellow"), first("anomaly", "red")
    return {
        "anomaly": {
            "first_yellow_window_no": yellow,
            "first_red_window_no": red,
            "yellow_evidence": evidence(yellow),
            "red_evidence": evidence(red),
        },
        "normal": {"alerts": sum(row["signal"] != "none" for row in windows["normal"])},
        "spike": {"alerts": sum(row["signal"] != "none" for row in windows["spike"])},
        "gap": {
            "first_red_window_no": first("gap", "red"),
            "insufficient_window_nos": [
                row["window_no"] for row in windows["gap"] if not row["valid"]
            ],
            # What the list must keep showing while data is missing and after it returns.
            "risk_by_window": [row["event_risk"] for row in windows["gap"]],
        },
    }


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _count(row, prefix, suffix):
    return sum(name.startswith(prefix) and name.endswith(suffix) for name in row)


def _git(*arguments):
    try:
        result = subprocess.run(
            ["git", *arguments], cwd=ROOT, capture_output=True, text=True, timeout=10, check=True
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def build(seed=engine.DEFAULT_SEED, rule_version=engine.DEFAULT_RULE):
    """Return ({file name: bytes}, manifest) for one seed without touching the disk."""
    check_seed(seed)
    pack = engine.packs("anomaly")[0]
    tag = f"seed{seed}"
    frames = {
        scenario: list(frame_rows(scenario, seed, pack, rule_version)) for scenario in SAMPLE_SCENARIOS
    }
    windows = {
        scenario: list(window_rows(scenario, seed, pack, rule_version)) for scenario in SAMPLE_SCENARIOS
    }
    summary = _fleet_summary(seed, rule_version)
    truth = _truth(seed, rule_version)

    documents = {f"frames_{scenario}_a01_{tag}.csv": _csv(frames[scenario]) for scenario in SAMPLE_SCENARIOS}
    documents.update({f"windows_{scenario}_a01_{tag}.csv": _csv(windows[scenario]) for scenario in SAMPLE_SCENARIOS})
    documents[f"fleet_summary_{tag}.csv"] = _csv(summary)
    documents[f"truth_labels_{tag}.json"] = _json(truth)

    engine_bytes = package_files(engine.__package__).joinpath("engine.py").read_bytes()
    profiles_bytes = package_files(engine.__package__).joinpath("rule_profiles.json").read_bytes()
    first_window = windows["anomaly"][0]
    first_frame = frames["anomaly"][0]
    row_counts = {
        **{f"frames_{scenario}_a01_{tag}.csv": len(frames[scenario]) for scenario in SAMPLE_SCENARIOS},
        **{f"windows_{scenario}_a01_{tag}.csv": len(windows[scenario]) for scenario in SAMPLE_SCENARIOS},
        f"fleet_summary_{tag}.csv": len(summary),
    }
    # Only what the interface shows: the windows at which the detector raised yellow and red.
    # Injection onset and the severe node are in the truth file, never here.
    timeline = []
    for level in ("yellow", "red"):
        for row in windows["anomaly"]:
            if row["signal"] == level:
                timeline.append(
                    {
                        "sim_seconds": row["end_seq"],
                        "record": f"window_{row['window_no']}_end_{level}",
                        "slope_c_per_min": row["slope_c_per_min"],
                        "spread_mv": row["spread_mv"],
                    }
                )
                break

    manifest = {
        "schema_version": "battery.samples.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "simulation",
        "source_label": "模拟数据。真实阈值、BMS 数据与售后系统需另行标定与授权。",
        "generator": {
            "repository": "https://github.com/Zhu-ShuH/yadea-battery-safety",
            "commit": _git("rev-parse", "HEAD") or None,
            "commit_dirty": bool(_git("status", "--porcelain", "--", "battery_demo")),
            "module": "battery_demo.engine",
            "exporter": "battery_demo.sample_export",
            "engine_sha256": _digest(engine_bytes),
            "rule_profiles_sha256": _digest(profiles_bytes),
            "python": platform.python_version(),
        },
        "seed": seed,
        "rule_version": rule_version,
        "calibration_seed": engine.CALIBRATION_SEED,
        "limits": {
            "slope_limit_c_per_min": first_window["slope_limit_c_per_min"],
            "spread_limit_mv": first_window["spread_limit_mv"],
            "baseline_quantile": engine._rule_profiles()[0],
        },
        "model": {"id": pack["model"], "firmware": pack["firmware"]},
        "sampling": {
            "sample_rate_hz": 1,
            "window_seconds": engine.WINDOW_SECONDS,
            "total_windows": engine.TOTAL_WINDOWS,
            "min_valid_samples": engine._MIN_VALID,
            "yellow_consecutive_windows": engine._YELLOW_WINDOWS,
            "red_consecutive_windows": engine._RED_WINDOWS,
            "temperature_probes": _count(first_frame, "temp_", "_c") - 1,
            "cell_count": _count(first_frame, "cell_", "_v"),
        },
        "a01_timeline": timeline,
        "expected": _expected(windows),
        "files": [
            {"path": f"data/samples/{name}", "rows": row_counts.get(name), "sha256": _digest(documents[name])}
            for name in documents
        ],
    }
    checksums = "".join(
        f"{_digest(documents[name])} *data/samples/{name}\n" for name in documents
    ).encode("utf-8")
    documents["manifest.json"] = _json(manifest)
    documents["SHA256SUMS"] = checksums
    return documents, manifest


def _manifest_problems(directory, manifest):
    """Compare the stored manifest on stable fields; the generator commit is checked on its own."""
    path = Path(directory) / "manifest.json"
    if not path.is_file():
        return ["missing  manifest.json"]
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(stored, dict):
            raise ValueError
    except (ValueError, OSError):
        return ["unreadable  manifest.json"]
    keys = sorted((set(stored) | set(manifest)) - set(VOLATILE_KEYS))
    differences = [key for key in keys if stored.get(key) != manifest.get(key)]
    generator, reference = stored.get("generator"), manifest["generator"]
    generator = generator if isinstance(generator, dict) else {}
    differences += [
        f"generator.{key}" for key in STABLE_GENERATOR_KEYS if generator.get(key) != reference.get(key)
    ]
    problems = [f"manifest  与当前引擎输出不一致的字段：{'、'.join(differences)}"] if differences else []
    commit = generator.get("commit")
    if commit is not None:
        if not isinstance(commit, str) or not re.fullmatch(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})", commit) or not commit.strip("0"):
            problems.append("manifest  生成提交不是有效的 Git 对象 ID")
        elif _git("rev-parse", "--is-inside-work-tree") == "true" and _git("cat-file", "-t", commit) != "commit":
            problems.append(f"manifest  记录的生成提交 {commit[:12]} 在本仓库中找不到")
    return problems


def verify(seed=engine.DEFAULT_SEED, directory="data/samples", rule_version=engine.DEFAULT_RULE):
    """Compare the files on disk with a fresh in-memory build. Return a list of problems."""
    documents, manifest = build(seed, rule_version)
    problems = []
    base = Path(directory)
    for name in sorted(documents):
        if name == "manifest.json":
            continue
        path = base / name
        if not path.is_file():
            problems.append(f"missing  {name}")
        elif path.read_bytes() != documents[name]:
            problems.append(f"changed  {name}")
    problems += _manifest_problems(base, manifest)
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description="导出固定种子样例数据")
    parser.add_argument("--seed", type=_seed_argument, default=engine.DEFAULT_SEED, help="仿真种子，0 至 2^32-1")
    parser.add_argument("--out", default="data/samples", help="输出目录（相对当前目录）")
    parser.add_argument("--check", action="store_true", help="只校验已有文件与当前引擎输出是否一致")
    config = parser.parse_args(argv)
    if config.check:
        problems = verify(config.seed, config.out)
        if problems:
            print("样例数据与当前引擎输出不一致：")
            print("\n".join(problems))
            return 1
        print(f"样例数据与当前引擎输出逐字节一致（种子 {config.seed}）。")
        return 0
    documents, manifest = build(config.seed)
    directory = Path(config.out)
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in documents.items():
        (directory / name).write_bytes(content)
    expected = manifest["expected"]
    yellow, red = expected["anomaly"]["first_yellow_window_no"], expected["anomaly"]["first_red_window_no"]
    print(
        f"已写出 {len(documents)} 个文件到 {directory.as_posix()}。"
        f"种子 {config.seed}：异常场景第 {yellow or '无'} 窗黄警、第 {red or '无'} 窗红警；"
        f"正常充电告警 {expected['normal']['alerts']} 条，瞬时尖峰告警 {expected['spike']['alerts']} 条；"
        f"断流场景缺样窗口 {expected['gap']['insufficient_window_nos']}。"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
