"""Deterministic, synthetic BMS telemetry and evidence-based window scoring."""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from importlib.resources import files
from statistics import fmean, median


SCENARIOS = {
    "fleet": "40 包批次协同演示",
    "normal": "正常充电",
    "anomaly": "持续温升与单体压差扩大",
    "spike": "瞬时尖峰",
    "gap": "红色预警后遥测中断",
}
WINDOW_SECONDS = 30
TOTAL_WINDOWS = 12
DEFAULT_SEED = 20261204
CALIBRATION_SEED = 684125
DEFAULT_RULE = "battery-rules-v1"
CANDIDATE_RULE = "battery-rules-v2-candidate"

_BASE_TIME = datetime(2026, 12, 4, 1, tzinfo=timezone.utc)
_CELL_COUNT = 13
_MIN_VALID = 24
_YELLOW_WINDOWS = 2
_RED_WINDOWS = 3


@dataclass(frozen=True)
class FaultPlan:
    onset_seq: int
    severe_seq: int
    scale: float


def packs(scenario: str) -> list[dict]:
    """Return metadata for each pack in the scenario."""
    _check_scenario(scenario)
    if scenario == "fleet":
        ids = [f"{batch}{number:02d}" for batch in ("A", "B") for number in range(1, 21)]
    else:
        ids = ["A01"]
    return [
        {
            "battery_id": battery_id,
            "model": "DEMO-48V",
            "batch": battery_id[0],
            "firmware": "demo-1.0",
        }
        for battery_id in ids
    ]


def truth(scenario: str, seed: int) -> dict[str, dict]:
    """Return generator labels for offline evaluation, independent of scoring."""
    _check_seed(seed)
    labels = {}
    for pack in packs(scenario):
        battery_id = pack["battery_id"]
        plan = _fault_plan(scenario, seed, battery_id)
        if plan is not None:
            labels[battery_id] = {
                "onset_seq": plan.onset_seq,
                "severe_seq": plan.severe_seq,
            }
    return labels


def evaluate_window(
    scenario: str,
    seed: int,
    battery_id: str,
    window_index: int,
    previous_state: dict | None = None,
    rule_version: str = DEFAULT_RULE,
) -> tuple[dict, list[dict], dict, str | None]:
    """Score one window whose initial sample number is window_index * 30."""
    _check_scenario(scenario)
    _check_seed(seed)
    if (
        isinstance(window_index, bool)
        or not isinstance(window_index, int)
        or not 0 <= window_index < TOTAL_WINDOWS
    ):
        raise ValueError("Unknown window index")
    if battery_id not in {item["battery_id"] for item in packs(scenario)}:
        raise ValueError("Unknown pack for the scenario")
    if rule_version not in (DEFAULT_RULE, CANDIDATE_RULE):
        raise ValueError("Unknown rule version")

    samples = _sample_window(scenario, seed, battery_id, window_index)
    start = window_index * WINDOW_SECONDS
    _, profiles = _rule_profiles()
    slope_limit, spread_limit = _calibrated_limits()
    default_slope_margin, default_spread_margin = profiles[DEFAULT_RULE]
    slope_margin, spread_margin = profiles[rule_version]
    slope_limit = round(slope_limit + (slope_margin - default_slope_margin), 3)
    spread_limit = round(spread_limit + (spread_margin - default_spread_margin), 3)
    sample_modes = {sample["mode"] for sample in samples}
    mode = next(iter(sample_modes), "unknown") if len(sample_modes) <= 1 else "mixed"
    feature = {
        "window_index": window_index,
        "start_seq": start,
        "end_seq": start + WINDOW_SECONDS,
        "valid_count": len(samples),
        "valid": len(samples) >= _MIN_VALID,
        "mode": mode,
        "slope": None,
        "spread": None,
        "temp_max": None,
        "soc": None,
        "slope_limit": slope_limit,
        "spread_limit": spread_limit,
        "red_slope_limit": slope_limit,
        "red_spread_limit": spread_limit,
        "rule_version": rule_version,
        "calibration_seed": CALIBRATION_SEED,
        "reason_codes": [],
        "confirmed_reason_codes": [],
    }
    state = {
        "window_index": window_index,
        "temperature_count": 0,
        "spread_count": 0,
        "red_count": 0,
        "signal": None,
        "rule_version": rule_version,
    }
    if not feature["valid"]:
        feature["reason_codes"].append("insufficient_telemetry")
        return feature, samples, state, None

    slope, spread, temp_max, soc = _measure(samples)
    feature.update(slope=slope, spread=spread, temp_max=temp_max, soc=soc)
    if mode != "charge":
        return feature, samples, state, None

    hot = slope > slope_limit
    imbalanced = spread > spread_limit
    extends_previous = (
        previous_state is not None
        and previous_state.get("window_index") == window_index - 1
        and previous_state.get("rule_version") == rule_version
    )
    prior = previous_state if extends_previous else {}
    if hot:
        feature["reason_codes"].append("temperature_rise")
        state["temperature_count"] = prior.get("temperature_count", 0) + 1
        if state["temperature_count"] >= _YELLOW_WINDOWS:
            feature["confirmed_reason_codes"].append("temperature_rise")
    if imbalanced:
        feature["reason_codes"].append("cell_voltage_spread")
        state["spread_count"] = prior.get("spread_count", 0) + 1
        if state["spread_count"] >= _YELLOW_WINDOWS:
            feature["confirmed_reason_codes"].append("cell_voltage_spread")
    if hot and imbalanced:
        state["red_count"] = prior.get("red_count", 0) + 1

    signal = None
    if state["red_count"] >= _RED_WINDOWS:
        signal = "red"
    elif feature["confirmed_reason_codes"]:
        signal = "yellow"
    state["signal"] = signal
    return feature, samples, state, signal


def _check_scenario(scenario: str) -> None:
    if scenario not in SCENARIOS:
        raise ValueError("Unknown scenario")


def _check_seed(seed: int) -> None:
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("Seed must be an integer")


def _pack_number(battery_id: str) -> int:
    return int(battery_id[1:]) + (20 if battery_id[0] == "B" else 0)


def _fault_plan(scenario: str, seed: int, battery_id: str) -> FaultPlan | None:
    fleet_fault = scenario == "fleet" and battery_id in {
        "A01", "A02", "A03", "A04", "A05", "B01"
    }
    if not fleet_fault and scenario not in ("anomaly", "gap"):
        return None

    number = _pack_number(battery_id)
    offset = 1 if number in {3, 5, 21} else 0
    if seed != DEFAULT_SEED:
        offset += seed % 3 - 1

    start_window = 3 + offset
    onset = start_window * WINDOW_SECONDS
    severe = onset + 4 * WINDOW_SECONDS + WINDOW_SECONDS // 2
    scale = 1.0 if seed == DEFAULT_SEED else 0.95 + 0.02 * ((seed + number) % 6)
    return FaultPlan(onset, severe, scale)


def _mode(scenario: str, window_index: int) -> str:
    if scenario == "normal" and window_index in (0, TOTAL_WINDOWS - 1):
        return "idle"
    return "charge"


def _thermal_offset(seq: int, plan: FaultPlan | None) -> float:
    if plan is None or seq < plan.onset_seq:
        return 0.0
    elapsed = seq - plan.onset_seq
    early = min(elapsed, 2 * WINDOW_SECONDS)
    sustained = max(0, elapsed - 2 * WINDOW_SECONDS)
    severe = max(0, seq - plan.severe_seq)
    return plan.scale * (1.55 * early + 3.15 * sustained + 1.45 * severe) / 60


def _voltage_offset(seq: int, plan: FaultPlan | None) -> float:
    if plan is None or seq < plan.onset_seq:
        return 0.0
    elapsed = seq - plan.onset_seq
    sustained = min(max(0, elapsed - 2 * WINDOW_SECONDS), WINDOW_SECONDS)
    severe = min(max(0, seq - plan.severe_seq), WINDOW_SECONDS)
    return plan.scale * (0.021 + 0.00006 * elapsed + 0.00085 * sustained + 0.0003 * severe)


def _sample_window(scenario: str, seed: int, battery_id: str, window_index: int) -> list[dict]:
    plan = _fault_plan(scenario, seed, battery_id)
    start = window_index * WINDOW_SECONDS
    if scenario == "gap" and plan is not None and start == plan.severe_seq // WINDOW_SECONDS * WINDOW_SECONDS:
        return []

    number = _pack_number(battery_id)
    rng = random.Random(seed * 1_000_003 + number * 10_007 + window_index)
    mode = _mode(scenario, window_index)
    samples = []
    for seq in range(start, start + WINDOW_SECONDS):
        charge_rate = 0.30 if mode == "charge" else 0.07
        nominal_temp = (
            24.0 + (number % 7) * 0.18
            + charge_rate * seq / 60
            + 0.10 * math.sin(seq / 23 + number)
        )
        thermal_offset = _thermal_offset(seq, plan)
        nominal_voltage = 3.63 + 0.00017 * seq + (number % 5) * 0.003
        temperatures = [
            nominal_temp - 0.15 + thermal_offset * 0.47 + rng.gauss(0, 0.022),
            nominal_temp + 0.12 + thermal_offset + rng.gauss(0, 0.024),
            nominal_temp + 0.02 + thermal_offset * 0.62 + rng.gauss(0, 0.024),
        ]
        cell_voltages = [
            nominal_voltage + 0.0009 * (cell_index - 6) + rng.gauss(0, 0.00042)
            for cell_index in range(_CELL_COUNT)
        ]
        cell_voltages[1] -= _voltage_offset(seq, plan)
        if scenario == "spike" and seq == 4 * WINDOW_SECONDS + WINDOW_SECONDS // 2:
            temperatures[1] += 3.6
            cell_voltages[1] -= 0.045
        rounded_cells = [round(value, 4) for value in cell_voltages]
        samples.append(
            {
                "seq": seq,
                "ts": (_BASE_TIME + timedelta(seconds=seq)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "mode": mode,
                "soc": round(35 + (number % 5) * 2 + 0.027 * seq, 2),
                "pack_voltage": round(sum(rounded_cells), 3),
                "current": round((3.2 if mode == "charge" else 0.03) + rng.gauss(0, 0.03), 3),
                "temperatures": [round(value, 3) for value in temperatures],
                "cell_voltages": rounded_cells,
            }
        )
    return samples


def _measure(samples: list[dict]) -> tuple[float, float, float, float]:
    times = [sample["seq"] for sample in samples]
    temperatures = [max(sample["temperatures"]) for sample in samples]
    spread_values = [
        1000 * (max(sample["cell_voltages"]) - min(sample["cell_voltages"]))
        for sample in samples
    ]
    time_mean = fmean(times)
    temp_mean = fmean(temperatures)
    numerator = sum(
        (seq - time_mean) * (temp - temp_mean) for seq, temp in zip(times, temperatures)
    )
    denominator = sum((seq - time_mean) ** 2 for seq in times)
    return (
        round(60 * numerator / denominator, 3),
        round(median(spread_values), 3),
        round(max(temperatures), 3),
        samples[-1]["soc"],
    )


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered:
        raise ValueError("Cannot compute a percentile from an empty sequence")
    position = fraction * (len(ordered) - 1)
    lower = math.floor(position)
    upper = math.ceil(position)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


@lru_cache(maxsize=1)
def _rule_profiles() -> tuple[float, dict[str, tuple[float, float]]]:
    try:
        document = json.loads(files(__package__).joinpath("rule_profiles.json").read_text(encoding="utf-8"))
        quantile = document["baseline_quantile"]
        if type(quantile) not in (int, float) or not 0 < quantile < 1:
            raise ValueError("Expected a baseline quantile between zero and one")
        profiles = document["profiles"]
        if set(profiles) != {DEFAULT_RULE, CANDIDATE_RULE}:
            raise ValueError("Expected the default and candidate rule profiles")

        margins = {}
        for version, profile in profiles.items():
            values = (profile["temperature_margin_c_per_min"], profile["spread_margin_mv"])
            if any(type(value) not in (int, float) or not math.isfinite(value) or value < 0 for value in values):
                raise ValueError("Expected finite, nonnegative rule margins")
            margins[version] = values
        return quantile, margins
    except (OSError, KeyError, AttributeError, TypeError, ValueError, OverflowError) as error:
        raise ValueError("Invalid battery_demo/rule_profiles.json") from error


@lru_cache(maxsize=1)
def _calibrated_limits() -> tuple[float, float]:
    quantile, profiles = _rule_profiles()
    slope_margin, spread_margin = profiles[DEFAULT_RULE]
    baseline = [
        _measure(_sample_window("normal", CALIBRATION_SEED, battery_id, window_index))
        for battery_id in ("A01", "A06", "B12")
        for window_index in range(1, TOTAL_WINDOWS - 1)
    ]
    slopes = [slope for slope, _, _, _ in baseline]
    spreads = [spread for _, spread, _, _ in baseline]
    return _percentile(slopes, quantile) + slope_margin, _percentile(spreads, quantile) + spread_margin
