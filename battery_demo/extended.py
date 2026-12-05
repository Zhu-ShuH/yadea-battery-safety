"""Extended scenario simulation: 48-window multi-stage charging profiles.

Implements the perturbation matrix in docs/data-simulation/extended-scenario-matrix.md.
Everything here is additive: the five baseline scenarios in `engine.py` and the pinned
bytes under `data/samples/` are never touched by this module.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import engine
from .sample_export import _csv, _digest, _event_risk, _git, _json, _show

WINDOW_SECONDS = engine.WINDOW_SECONDS
DEFAULT_WINDOW_COUNT = 48
BASE_TIME = datetime(2026, 12, 6, 1, tzinfo=timezone.utc)
CELL_COUNT = engine._CELL_COUNT
MIN_VALID = engine._MIN_VALID
YELLOW_WINDOWS = engine._YELLOW_WINDOWS
RED_WINDOWS = engine._RED_WINDOWS
RULE_VERSION = engine.DEFAULT_RULE
MODEL, BATCH, FIRMWARE = "DEMO-48V", "A", "demo-1.0"
PACK_NUMBER = 1
BATTERY_ID = "A01"
REINSTALL_ID = "C01"
CAPACITY_AS = 15360  # a 20 Ah pack: 3.2 A for 24 minutes is roughly +30% SOC
CHARGE_LIKE = ("precharge", "cc", "cv")

DEFAULT_PROFILE = {
    "ambient_temp_c": 24.0,
    "charge_current_a": 3.2,
    "initial_soc_pct": 35.0,
    "noise_scale": 1.0,
    "onset_window": 14,
    "fault_scale": 1.0,
    "duration_windows": None,
    "window_count": DEFAULT_WINDOW_COUNT,
}

# Structural families: fixed injection points, documented in the matrix.
FAMILY_ANCHORS = {
    "hot_normal": {},
    "probe_frozen": {"probe": 2, "from_window": 20},
    "missing_cell_voltage": {"cell": 7, "from_window": 20},
    "disorder_duplicates": {"ooo_window": 12, "dup_window": 24, "dup_count": 3},
    "reinstall_id": {"at_window": 24, "old_id": BATTERY_ID, "new_id": REINSTALL_ID},
}
FAMILIES = tuple(FAMILY_ANCHORS)

OAT_SWEEPS = (
    ("ambient_temp_c", 15.0), ("ambient_temp_c", 33.0), ("ambient_temp_c", 41.0),
    ("charge_current_a", 2.0), ("charge_current_a", 5.0), ("charge_current_a", 7.0),
    ("initial_soc_pct", 15.0), ("initial_soc_pct", 70.0), ("initial_soc_pct", 90.0),
    ("noise_scale", 0.5), ("noise_scale", 2.0), ("noise_scale", 4.0),
    ("onset_window", 8), ("onset_window", 20), ("onset_window", 28),
    ("fault_scale", 0.6), ("fault_scale", 1.5),
    ("duration_windows", 4), ("duration_windows", 12),
)
CROSS_COMBOS = (
    ("X1", {"ambient_temp_c": 41.0, "charge_current_a": 5.0}),
    ("X2", {"ambient_temp_c": 41.0, "noise_scale": 2.0}),
    ("X3", {"ambient_temp_c": 15.0, "charge_current_a": 7.0}),
    ("X4", {"initial_soc_pct": 90.0}),
    ("X5", {"noise_scale": 4.0, "fault_scale": 0.6}),
    ("X6", {"onset_window": 28, "duration_windows": 4}),
)
TUNING_SEED_BASE = 70000001
HOLDOUT_SEED_BASE = 80000001
HOLDOUT_PER_FAMILY = 6
# The structural families carry no thermal fault, so a blind test over them alone
# could never produce a positive 120 s label. These fault-bearing families get
# their own holdout slice with the same "never used for tuning" guarantee.
FAULT_HOLDOUT_FAMILIES = ("oat", "cross")
FAULT_HOLDOUT_SEED_BASE = HOLDOUT_SEED_BASE + 5 * HOLDOUT_PER_FAMILY
FAULT_HOLDOUT_PER_FAMILY = HOLDOUT_PER_FAMILY
HOLDOUT_TOTAL = 5 * HOLDOUT_PER_FAMILY + len(FAULT_HOLDOUT_FAMILIES) * FAULT_HOLDOUT_PER_FAMILY
TOTAL_RUNS = 26 + 5 * (1 + HOLDOUT_PER_FAMILY) + len(FAULT_HOLDOUT_FAMILIES) * FAULT_HOLDOUT_PER_FAMILY
SEED_MIN, SEED_MAX = 0, 2 ** 32 - 1

# Root seeds already consumed by teammate 3's prediction baseline (see
# docs/data-simulation/training-set-dictionary.md section five). Extended runs avoid them.
RESERVED_ROOT_SEEDS = frozenset({
    20261204, 983602854, 263780424, 872599315, 455192962, 765474047, 926156425,
    615108963, 625730621, 526660992, 797503066, 947836339,
})

# JSON key patterns: bare words like "frozen" would collide with legitimate
# scenario names in the scenario column (e.g. "probe_frozen-base").
_ANCHOR_TOKENS = (
    '"frozen_probe"', '"missing_cell"', '"disorder"', '"reinstall"',
    '"onset_seq"', '"severe_seq"', '"from_seq"', '"dup_seqs"', '"ooo_seqs"', '"at_seq"',
)


@dataclass(frozen=True)
class ExtFaultPlan:
    onset_seq: int
    severe_seq: int
    scale: float
    end_seq: int | None


def check_seed(seed: int) -> None:
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("Seed must be an integer")
    if not SEED_MIN <= seed <= SEED_MAX:
        raise ValueError(f"种子取值范围为 {SEED_MIN} 至 {SEED_MAX}，与回放接口一致")


def _stage_bounds(window_count: int) -> tuple[int, int, int, int]:
    return (
        round(window_count / 12),
        round(window_count / 6),
        round(window_count * 7 / 12),
        round(window_count * 5 / 6),
    )


def _stage_mode(window_index: int, window_count: int) -> str:
    idle_end, pre_end, cc_end, cv_end = _stage_bounds(window_count)
    if window_index < idle_end:
        return "idle"
    if window_index < pre_end:
        return "precharge"
    if window_index < cc_end:
        return "cc"
    if window_index < cv_end:
        return "cv"
    return "idle"


def _stage_current(mode: str, profile: dict, window_index: int, window_count: int) -> float:
    cc = profile["charge_current_a"]
    if mode == "idle":
        return 0.03
    if mode == "precharge":
        return round(0.15 * cc, 3)
    if mode == "cc":
        return round(cc, 3)
    cv_start, _, _, cv_end = _stage_bounds(window_count)
    span = max(1, cv_end - cv_start - 1)
    frac = (window_index - cv_start) / span
    return round(cc * (1.0 - 0.85 * frac), 3)


def _fault_plan(family: str, profile: dict) -> ExtFaultPlan | None:
    if family == "hot_normal":
        return None
    onset = profile["onset_window"] * WINDOW_SECONDS
    severe = onset + 4 * WINDOW_SECONDS + WINDOW_SECONDS // 2
    duration = profile["duration_windows"]
    end = None if duration is None else onset + duration * WINDOW_SECONDS
    return ExtFaultPlan(onset, severe, profile["fault_scale"], end)


def _thermal_offset(seq: int, plan: ExtFaultPlan | None) -> float:
    if plan is None or seq < plan.onset_seq:
        return 0.0
    if plan.end_seq is not None and seq >= plan.end_seq:
        held = _thermal_offset(plan.end_seq - 1, plan)
        return held * math.exp(-(seq - plan.end_seq) / 90.0)
    elapsed = seq - plan.onset_seq
    early = min(elapsed, 2 * WINDOW_SECONDS)
    sustained = max(0, elapsed - 2 * WINDOW_SECONDS)
    severe = max(0, seq - plan.severe_seq)
    return plan.scale * (1.55 * early + 3.15 * sustained + 1.45 * severe) / 60


def _voltage_offset(seq: int, plan: ExtFaultPlan | None) -> float:
    if plan is None or seq < plan.onset_seq:
        return 0.0
    if plan.end_seq is not None and seq >= plan.end_seq:
        held = _voltage_offset(plan.end_seq - 1, plan)
        return held * math.exp(-(seq - plan.end_seq) / 120.0)
    elapsed = seq - plan.onset_seq
    sustained = min(max(0, elapsed - 2 * WINDOW_SECONDS), WINDOW_SECONDS)
    severe = min(max(0, seq - plan.severe_seq), WINDOW_SECONDS)
    return plan.scale * (0.021 + 0.00006 * elapsed + 0.00085 * sustained + 0.0003 * severe)


def _iso_time(seq: int) -> str:
    return (BASE_TIME + timedelta(seconds=seq)).strftime("%Y-%m-%dT%H:%M:%SZ")


def generate_samples(family: str, profile: dict, seed: int) -> list[dict]:
    """One record per second for pack A01; families shape the physical stream."""
    check_seed(seed)
    wc = profile["window_count"]
    if not 40 <= wc <= 60:
        raise ValueError("扩展时间轴支持 40 至 60 窗（20 至 30 分钟）")
    plan = _fault_plan(family, profile)
    anchors = FAMILY_ANCHORS.get(family, {})
    frozen_probe = anchors.get("probe")
    frozen_seq = anchors["from_window"] * WINDOW_SECONDS if frozen_probe else None
    missing_cell = anchors.get("cell")
    missing_seq = anchors["from_window"] * WINDOW_SECONDS if missing_cell else None
    at_window = anchors.get("at_window")
    swap_seq = at_window * WINDOW_SECONDS if at_window else None

    ambient = profile["ambient_temp_c"]
    noise = profile["noise_scale"]
    rise = 0.0
    charge_as = 0.0
    frozen_value = None
    samples = []
    for window_index in range(wc):
        rng = random.Random(seed * 1_000_003 + PACK_NUMBER * 10_007 + window_index + 61_000)
        mode = _stage_mode(window_index, wc)
        current_base = _stage_current(mode, profile, window_index, wc)
        start = window_index * WINDOW_SECONDS
        for offset in range(WINDOW_SECONDS):
            seq = start + offset
            charge_as += current_base
            rise += 0.093 * current_base / 60
            nominal_temp = (
                ambient + 0.18 * (PACK_NUMBER % 7) + rise + 0.10 * math.sin(seq / 23 + PACK_NUMBER)
            )
            thermal = _thermal_offset(seq, plan)
            soc = profile["initial_soc_pct"] + 100 * charge_as / CAPACITY_AS
            nominal_v = 3.55 + 0.25 * soc / 100 + (PACK_NUMBER % 5) * 0.003
            temperatures = [
                nominal_temp - 0.15 + thermal * 0.47 + rng.gauss(0, 0.022 * noise),
                nominal_temp + 0.12 + thermal + rng.gauss(0, 0.024 * noise),
                nominal_temp + 0.02 + thermal * 0.62 + rng.gauss(0, 0.024 * noise),
            ]
            if frozen_probe and frozen_seq is not None and seq >= frozen_seq:
                if frozen_value is None:
                    frozen_value = temperatures[frozen_probe - 1]
                temperatures[frozen_probe - 1] = frozen_value
            cell_voltages = [
                nominal_v + 0.0009 * (cell_index - 6) + rng.gauss(0, 0.00042 * noise)
                for cell_index in range(CELL_COUNT)
            ]
            cell_voltages[1] -= _voltage_offset(seq, plan)
            if missing_cell and missing_seq is not None and seq >= missing_seq:
                cell_voltages[missing_cell - 1] = None
            current = round(current_base + rng.gauss(0, 0.03 * noise), 3)
            rounded = [None if value is None else round(value, 4) for value in cell_voltages]
            samples.append({
                "seq": seq,
                "ts": _iso_time(seq),
                "mode": mode,
                "soc": round(soc, 2),
                "current": current,
                "temperatures": [round(value, 3) for value in temperatures],
                "cell_voltages": rounded,
                "battery_id": REINSTALL_ID if swap_seq is not None and seq >= swap_seq else BATTERY_ID,
            })
    return samples


def _window_records(samples: list[dict], family: str, window_index: int) -> list[dict]:
    start = window_index * WINDOW_SECONDS
    end = start + WINDOW_SECONDS
    records = [sample for sample in samples if start <= sample["seq"] < end]
    if family == "disorder_duplicates":
        anchors = FAMILY_ANCHORS[family]
        if window_index == anchors["ooo_window"]:
            records = list(reversed(records))
        if window_index == anchors["dup_window"]:
            records = records + records[: anchors["dup_count"]]
    return records


def _fit_slope(xs: list[int], ys: list[float]) -> float:
    x_mean = statistics.fmean(xs)
    y_mean = statistics.fmean(ys)
    numerator = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))
    denominator = sum((x - x_mean) ** 2 for x in xs)
    return 60 * numerator / denominator


def _measure(records: list[dict]) -> tuple[float, float, float, float]:
    ordered = sorted(records, key=lambda record: record["seq"])
    xs = [record["seq"] for record in ordered]
    temps = [max(record["temperatures"]) for record in ordered]
    spread_values = []
    for record in ordered:
        cells = [value for value in record["cell_voltages"] if value is not None]
        spread_values.append(1000 * (max(cells) - min(cells)))
    last = ordered[-1]
    return (
        round(_fit_slope(xs, temps), 3),
        round(statistics.median(spread_values), 3),
        round(max(temps), 3),
        last["soc"],
    )


def _calibrated_limits() -> tuple[float, float]:
    slope_limit, spread_limit = engine._calibrated_limits()
    return round(slope_limit, 3), round(spread_limit, 3)


def _degraded(family: str, window_index: int, records: list[dict]) -> bool:
    anchors = FAMILY_ANCHORS.get(family, {})
    if family == "probe_frozen":
        return window_index >= anchors["from_window"]
    if family == "missing_cell_voltage":
        return window_index >= anchors["from_window"]
    if family == "disorder_duplicates":
        return window_index in (anchors["ooo_window"], anchors["dup_window"])
    if family == "reinstall_id":
        at_window = anchors["at_window"]
        ids = {record["battery_id"] for record in records}
        return window_index == at_window or len(ids) > 1
    return False


def _risk_feed():
    """Same event bookkeeping as sample_export._event_risk, adapted to stage modes."""
    feed = _event_risk()

    def wrapped(feature, signal):
        mode = feature["mode"]
        if mode in CHARGE_LIKE:
            feature = dict(feature, mode="charge")
        return feed(feature, signal)

    return wrapped


def score_run(scenario_id: str, family: str, profile: dict, seed: int) -> tuple[list[dict], list[dict], dict]:
    """Return (frame_rows, window_rows, truth) for one scenario run."""
    check_seed(seed)
    samples = generate_samples(family, profile, seed)
    wc = profile["window_count"]
    slope_limit, spread_limit = _calibrated_limits()
    risk = _risk_feed()
    state = {"temperature_count": 0, "spread_count": 0, "red_count": 0}
    window_rows = []
    offline = []
    for window_index in range(wc):
        records = _window_records(samples, family, window_index)
        start = window_index * WINDOW_SECONDS
        mode_set = {record["mode"] for record in records}
        mode = next(iter(mode_set)) if len(mode_set) == 1 else "mixed"
        status = "degraded" if _degraded(family, window_index, records) else "ok"
        feature = {
            "window_index": window_index,
            "start_seq": start,
            "end_seq": start + WINDOW_SECONDS,
            "valid_count": len(records),
            "valid": len(records) >= MIN_VALID,
            "mode": mode,
            "slope": None,
            "spread": None,
            "temp_max": None,
            "soc": None,
            "slope_limit": slope_limit,
            "spread_limit": spread_limit,
            "reason_codes": [],
            "confirmed_reason_codes": [],
        }
        signal = None
        if not feature["valid"]:
            status = "insufficient"
            feature["reason_codes"].append("insufficient_telemetry")
        else:
            slope, spread, temp_max, soc = _measure(records)
            feature.update(slope=slope, spread=spread, temp_max=temp_max, soc=soc)
            if mode in CHARGE_LIKE:
                hot = slope > slope_limit
                imbalanced = spread > spread_limit
                if hot:
                    feature["reason_codes"].append("temperature_rise")
                    state["temperature_count"] += 1
                    if state["temperature_count"] >= YELLOW_WINDOWS:
                        feature["confirmed_reason_codes"].append("temperature_rise")
                if imbalanced:
                    feature["reason_codes"].append("cell_voltage_spread")
                    state["spread_count"] += 1
                    if state["spread_count"] >= YELLOW_WINDOWS:
                        feature["confirmed_reason_codes"].append("cell_voltage_spread")
                if hot and imbalanced:
                    state["red_count"] += 1
                if state["red_count"] >= RED_WINDOWS:
                    signal = "red"
                elif feature["confirmed_reason_codes"]:
                    signal = "yellow"
        event_risk = risk(feature, signal)
        first_seq = min(record["seq"] for record in records)
        last_seq = max(record["seq"] for record in records)
        window_rows.append({
            "scenario": scenario_id,
            "seed": seed,
            "battery_id": sorted(records, key=lambda record: record["seq"])[0]["battery_id"],
            "rule_version": RULE_VERSION,
            "window_index": window_index,
            "window_no": window_index + 1,
            "start_seq": start,
            "end_seq": start + WINDOW_SECONDS,
            "first_sample_ts": _iso_time(first_seq),
            "last_sample_ts": _iso_time(last_seq),
            "mode": mode,
            "valid": feature["valid"],
            "valid_count": feature["valid_count"],
            "data_status": status,
            "slope_c_per_min": _show(feature["slope"]),
            "spread_mv": _show(feature["spread"]),
            "temp_max_c": _show(feature["temp_max"]),
            "soc_pct": _show(feature["soc"]),
            "slope_limit_c_per_min": slope_limit,
            "spread_limit_mv": spread_limit,
            "temperature_streak": state["temperature_count"],
            "spread_streak": state["spread_count"],
            "red_streak": state["red_count"],
            "reason_codes": ";".join(feature["reason_codes"]),
            "confirmed_reason_codes": ";".join(feature["confirmed_reason_codes"]),
            "signal": _show(signal),
            "event_risk": event_risk,
        })
        offline.append({"window_no": window_index + 1, "signal": signal, "event_risk": event_risk})
    frame_rows = _frame_rows(scenario_id, seed, samples, family)
    truth = _truth_document(scenario_id, family, profile, seed, offline)
    return frame_rows, window_rows, truth


def _frame_rows(scenario_id: str, seed: int, samples: list[dict], family: str) -> list[dict]:
    rows = []
    for window_index in range(len(samples) // WINDOW_SECONDS):
        records = _window_records(samples, family, window_index)
        for record in records:
            cells = [value for value in record["cell_voltages"] if value is not None]
            rows.append({
                "scenario": scenario_id,
                "seed": seed,
                "battery_id": record["battery_id"],
                "model": MODEL,
                "batch": BATCH,
                "firmware": FIRMWARE,
                "rule_version": RULE_VERSION,
                "seq": record["seq"],
                "ts": record["ts"],
                "mode": record["mode"],
                "soc_pct": record["soc"],
                "pack_voltage_v": round(sum(cells), 3),
                "current_a": record["current"],
                "temp_1_c": record["temperatures"][0],
                "temp_2_c": record["temperatures"][1],
                "temp_3_c": record["temperatures"][2],
                **{
                    f"cell_{index + 1:02d}_v": _show(value)
                    for index, value in enumerate(record["cell_voltages"])
                },
                "temp_max_c": round(max(record["temperatures"]), 3),
                "cell_spread_mv": round(1000 * (max(cells) - min(cells)), 3),
            })
    return rows


def _truth_document(scenario_id: str, family: str, profile: dict, seed: int, offline: list[dict]) -> dict:
    anchors: dict = {}
    source = FAMILY_ANCHORS.get(family, {})
    if family == "probe_frozen":
        anchors["frozen_probe"] = {"probe": source["probe"], "from_seq": source["from_window"] * WINDOW_SECONDS}
    elif family == "missing_cell_voltage":
        anchors["missing_cell"] = {"cell": source["cell"], "from_seq": source["from_window"] * WINDOW_SECONDS}
    elif family == "disorder_duplicates":
        ooo_start = source["ooo_window"] * WINDOW_SECONDS
        anchors["disorder"] = {
            "ooo_seqs": list(reversed(range(ooo_start, ooo_start + WINDOW_SECONDS))),
            "dup_seqs": [source["dup_window"] * WINDOW_SECONDS + offset for offset in range(source["dup_count"])],
        }
    elif family == "reinstall_id":
        anchors["reinstall"] = {
            "at_seq": source["at_window"] * WINDOW_SECONDS,
            "old_id": source["old_id"],
            "new_id": source["new_id"],
        }
    signals = [entry["signal"] for entry in offline]
    risks = [entry["event_risk"] for entry in offline]
    return {
        "schema_version": "battery.extended_truth.v1",
        "scenario_id": scenario_id,
        "family": family,
        "seed": seed,
        "profile": dict(profile),
        "usage": "只供离线评估和验收读取。frames/windows/SHA256SUMS 不得携带本文件任何锚点。",
        "anchors": anchors,
        "offline_evaluation": {
            "first_yellow_window_no": next((index + 1 for index, item in enumerate(signals) if item == "yellow"), None),
            "first_red_window_no": next((index + 1 for index, item in enumerate(signals) if item == "red"), None),
            "risk_by_window": risks,
            "windows": offline,
        },
    }


def build_bytes(scenario_id: str, family: str, profile: dict, seed: int) -> dict[str, bytes]:
    frames, windows, truth = score_run(scenario_id, family, profile, seed)
    documents = {
        "frames.csv": _csv(frames),
        "windows.csv": _csv(windows),
        "truth.json": _json(truth),
    }
    checksums = "".join(f"{_digest(data)}  {name}\n" for name, data in documents.items())
    documents["SHA256SUMS"] = checksums.encode("utf-8")
    return documents


def _sid_part(key: str, value) -> str:
    short = {
        "ambient_temp_c": "amb", "charge_current_a": "cur", "initial_soc_pct": "soc",
        "noise_scale": "noise", "onset_window": "onset", "fault_scale": "scale",
        "duration_windows": "dur",
    }[key]
    text = f"{value:g}" if isinstance(value, float) else str(value)
    return f"{short}{text}"


def scenario_rows() -> list[dict]:
    """Every run in the matrix: scenario_id, family, overrides, seed, holdout."""
    rows = []
    seed = TUNING_SEED_BASE
    rows.append({"scenario_id": "oat-base", "family": "oat", "overrides": {}, "seed": seed, "holdout": False})
    seed += 1
    for key, value in OAT_SWEEPS:
        rows.append({
            "scenario_id": f"oat-{_sid_part(key, value)}", "family": "oat",
            "overrides": {key: value}, "seed": seed, "holdout": False,
        })
        seed += 1
    for name, overrides in CROSS_COMBOS:
        rows.append({
            "scenario_id": f"cross-{name.lower()}", "family": "cross",
            "overrides": overrides, "seed": seed, "holdout": False,
        })
        seed += 1
    for index, family in enumerate(FAMILIES):
        rows.append({
            "scenario_id": f"{family}-base", "family": family, "overrides": {},
            "seed": seed, "holdout": False,
        })
        seed += 1
        for hold in range(HOLDOUT_PER_FAMILY):
            rows.append({
                "scenario_id": f"{family}-hold{hold + 1}", "family": family,
                "overrides": {}, "seed": HOLDOUT_SEED_BASE + index * HOLDOUT_PER_FAMILY + hold,
                "holdout": True,
            })
    for index, family in enumerate(FAULT_HOLDOUT_FAMILIES):
        for hold in range(FAULT_HOLDOUT_PER_FAMILY):
            rows.append({
                "scenario_id": f"{family}-hold{hold + 1}", "family": family,
                "overrides": {}, "seed": FAULT_HOLDOUT_SEED_BASE + index * FAULT_HOLDOUT_PER_FAMILY + hold,
                "holdout": True,
            })
    used = {row["seed"] for row in rows}
    if used & RESERVED_ROOT_SEEDS:
        raise ValueError(f"扩展仿真种子与预测基线根种子冲突: {sorted(used & RESERVED_ROOT_SEEDS)}")
    if len(rows) != TOTAL_RUNS or len(used) != TOTAL_RUNS:
        raise ValueError(f"扩展仿真场景表应为 {TOTAL_RUNS} 个互不重复的运行")
    return rows


def export_run(row: dict, out_root: Path) -> dict:
    profile = {**DEFAULT_PROFILE, **row["overrides"]}
    documents = build_bytes(row["scenario_id"], row["family"], profile, row["seed"])
    truth = json.loads(documents["truth.json"].decode("utf-8"))
    truth["generator"] = {
        "commit": _git("rev-parse", "HEAD") or None,
        "module": "battery_demo.extended",
        "engine_sha256": _digest(Path(engine.__file__).read_bytes()),
        "extended_sha256": _digest(Path(__file__).read_bytes()),
    }
    documents["truth.json"] = _json(truth)
    checksums = "".join(
        f"{_digest(data)}  {name}\n" for name, data in documents.items() if name != "SHA256SUMS"
    )
    documents["SHA256SUMS"] = checksums.encode("utf-8")

    directory = out_root / row["scenario_id"]
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in documents.items():
        (directory / name).write_bytes(data)
    registry_line = {
        "scenario_id": row["scenario_id"],
        "family": row["family"],
        "profile": profile,
        "seed": row["seed"],
        "generator": truth["generator"],
        "rule_version": RULE_VERSION,
        "files": {
            "frames": f"sha256:{_digest(documents['frames.csv'])}",
            "windows": f"sha256:{_digest(documents['windows.csv'])}",
            "truth": f"sha256:{_digest(documents['truth.json'])}",
        },
        "truth_file": f"data/extended/{row['scenario_id']}/truth.json",
        "holdout": row["holdout"],
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    return {"directory": directory, "registry_line": registry_line}


def _append_registry(out_root: Path, registry_line: dict) -> None:
    registry_path = out_root / "registry.jsonl"
    existing = []
    if registry_path.exists():
        for line in registry_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entry = json.loads(line)
                if entry.get("scenario_id") != registry_line["scenario_id"]:
                    existing.append(entry)
    existing.append(registry_line)
    existing.sort(key=lambda entry: entry["scenario_id"])
    text = "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in existing)
    registry_path.write_text(text, encoding="utf-8", newline="\n")


def check_directory(directory: Path) -> list[str]:
    """Verify one exported run: checksums, byte-identical rebuild, anchors only in truth."""
    problems = []
    truth = json.loads((directory / "truth.json").read_text(encoding="utf-8"))
    scenario_id = truth["scenario_id"]
    listed: dict[str, str] = {}
    for line in (directory / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        listed[name.strip()] = digest
    for name in ("frames.csv", "windows.csv", "truth.json"):
        data = (directory / name).read_bytes()
        if _digest(data) != listed.get(name):
            problems.append(f"{name} 与 SHA256SUMS 不一致")
    if problems:
        return problems
    rebuilt = build_bytes(scenario_id, truth["family"], truth["profile"], truth["seed"])
    rebuilt_truth = json.loads(rebuilt["truth.json"].decode("utf-8"))
    rebuilt_truth["generator"] = truth.get("generator", {})
    rebuilt["truth.json"] = _json(rebuilt_truth)
    for name in ("frames.csv", "windows.csv", "truth.json"):
        if rebuilt[name] != (directory / name).read_bytes():
            problems.append(f"{name} 与当前生成器输出不一致（种子 {truth['seed']}）")
    handoff = rebuilt["frames.csv"] + rebuilt["windows.csv"] + rebuilt["SHA256SUMS"]
    text = handoff.decode("utf-8")
    for token in _ANCHOR_TOKENS:
        if token in text:
            problems.append(f"交接文件携带锚点标记: {token}")
    return problems


SMOKE_SCENARIOS = (
    "oat-base", "oat-amb41", "cross-x5",
    "hot_normal-base", "probe_frozen-base", "missing_cell_voltage-base",
    "disorder_duplicates-base", "reinstall_id-base",
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="扩展仿真：场景扰动矩阵的导出与校验")
    parser.add_argument("--list", action="store_true", help="列出全部 73 个场景运行")
    parser.add_argument("--export", metavar="SCENARIO_ID", help="导出一个场景运行")
    parser.add_argument("--smoke", action="store_true", help="导出首批冒烟子集（8 个运行）")
    parser.add_argument("--all", action="store_true", help="导出全部 73 个运行")
    parser.add_argument("--check", metavar="DIRECTORY", help="校验一个已导出的场景目录")
    parser.add_argument("--out", default="data/extended", help="输出根目录（默认 data/extended）")
    arguments = parser.parse_args(argv)
    out_root = Path(arguments.out)
    table = {row["scenario_id"]: row for row in scenario_rows()}

    if arguments.list:
        for row in scenario_rows():
            mark = "留出" if row["holdout"] else "调参"
            print(f"{row['scenario_id']}\t{row['family']}\tseed={row['seed']}\t{mark}")
        return 0
    if arguments.check:
        problems = check_directory(Path(arguments.check))
        if problems:
            for problem in problems:
                print(f"FAIL {problem}")
            return 1
        print(f"OK {arguments.check}：哈希、复算、锚点隔离全部通过")
        return 0
    if arguments.export or arguments.smoke or arguments.all:
        if arguments.export:
            selected = [table[arguments.export]]
        elif arguments.smoke:
            selected = [table[name] for name in SMOKE_SCENARIOS]
        else:
            selected = list(table.values())
        for row in selected:
            result = export_run(row, out_root)
            _append_registry(out_root, result["registry_line"])
            print(f"已写出 {result['directory']}")
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
