"""Offline engineering verification sandbox, blind-test dashboard, and report exporter.

Like evaluation.py, this module reads simulation truth labels strictly for
offline R&D comparison and never participates in online alerting or owner views.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from statistics import mean

from . import engine, extended as ext

REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINE_BLIND_PATH = REPO_ROOT / "docs" / "data-simulation" / "blind-test-results.json"
CANDIDATE_BLIND_PATH = REPO_ROOT / "docs" / "课程报告" / "机器学习" / "预测模型" / "跨工况候选盲测对照.json"


def rule_profile_details() -> dict:
    """Expose calibrated baseline limits and configured margins for R&D transparency."""
    quantile, profiles = engine._rule_profiles()
    base_slope, base_spread = engine._calibrated_limits()
    def_sm, def_vm = profiles[engine.DEFAULT_RULE]
    out = {}
    for version, (sm, vm) in profiles.items():
        out[version] = {
            "temperature_margin_c_per_min": sm,
            "spread_margin_mv": vm,
            "slope_limit_c_per_min": round(base_slope + (sm - def_sm), 3),
            "spread_limit_mv": round(base_spread + (vm - def_vm), 3),
            "yellow_windows": engine._YELLOW_WINDOWS,
            "red_windows": engine._RED_WINDOWS,
        }
    return {
        "baseline_quantile": quantile,
        "calibration_seed": engine.CALIBRATION_SEED,
        "profiles": out,
    }


def _round_mean(values):
    return round(mean(values), 1) if values else None


def _score_custom_stream(
    samples_by_window: list[list[dict]],
    *,
    slope_limit: float,
    spread_limit: float,
    yellow_windows: int,
    red_windows: int,
    charge_modes: tuple[str, ...] = ("charge",),
) -> dict:
    """Evaluate a sequence of 30s windows with custom margins and streak counts."""
    temp_count = 0
    spread_count = 0
    red_count = 0
    first_alarm = None
    first_red = None
    yellow_hits = 0
    red_hits = 0
    insufficient_windows = 0

    for idx, samples in enumerate(samples_by_window):
        end_seq = (idx + 1) * engine.WINDOW_SECONDS
        valid_frames = [
            s for s in samples
            if s.get("temperatures") and all(v is not None and math.isfinite(v) for v in s["temperatures"])
            and s.get("cell_voltages") and all(v is not None and math.isfinite(v) for v in s["cell_voltages"])
        ]
        if len(valid_frames) < engine._MIN_VALID:
            insufficient_windows += 1
            temp_count = spread_count = red_count = 0
            continue
        modes = {s["mode"] for s in valid_frames}
        mode = next(iter(modes)) if len(modes) == 1 else "mixed"
        if mode not in charge_modes:
            temp_count = spread_count = red_count = 0
            continue
        slope, spread, _, _ = engine._measure(valid_frames)
        hot = slope > slope_limit
        imbalanced = spread > spread_limit
        temp_count = temp_count + 1 if hot else 0
        spread_count = spread_count + 1 if imbalanced else 0
        red_count = red_count + 1 if (hot and imbalanced) else 0
        signal = None
        if red_count >= red_windows:
            signal = "red"
            red_hits += 1
        elif temp_count >= yellow_windows or spread_count >= yellow_windows:
            signal = "yellow"
            yellow_hits += 1
        if signal and first_alarm is None:
            first_alarm = end_seq
        if signal == "red" and first_red is None:
            first_red = end_seq

    return {
        "first": first_alarm,
        "red": first_red,
        "yellow_hits": yellow_hits,
        "red_hits": red_hits,
        "insufficient_windows": insufficient_windows,
    }


def _evaluate_baseline_scenario(
    scenario: str,
    seed: int,
    *,
    label: str,
    slope_limit: float,
    spread_limit: float,
    yellow_windows: int,
    red_windows: int,
) -> dict:
    from .evaluation import scenario_labels
    truth_labels = scenario_labels(scenario, seed)
    alerts = {}
    for pack in engine.packs(scenario):
        bid = pack["battery_id"]
        windows = [engine._sample_window(scenario, seed, bid, idx) for idx in range(engine.TOTAL_WINDOWS)]
        alerts[bid] = _score_custom_stream(
            windows,
            slope_limit=slope_limit,
            spread_limit=spread_limit,
            yellow_windows=yellow_windows,
            red_windows=red_windows,
            charge_modes=("charge",),
        )
    found = {k for k, t in truth_labels.items() if alerts[k]["red"] is not None and alerts[k]["red"] >= t["onset_seq"]}
    delays = [alerts[k]["red"] - truth_labels[k]["onset_seq"] for k in found]
    leads = [truth_labels[k]["severe_seq"] - alerts[k]["first"] for k in found if truth_labels[k].get("severe_seq") is not None]
    false_packs = {
        k for k, a in alerts.items()
        if a["red"] is not None and (k not in truth_labels or a["red"] < truth_labels[k]["onset_seq"])
    }
    return {
        "scope": "baseline",
        "scenario": scenario,
        "scenario_label": engine.SCENARIOS.get(scenario, scenario),
        "seed": seed,
        "rule_label": label,
        "slope_limit": slope_limit,
        "spread_limit": spread_limit,
        "yellow_windows": yellow_windows,
        "red_windows": red_windows,
        "expected": len(truth_labels),
        "detected": len(found),
        "missed": len(truth_labels) - len(found),
        "false_alarms": len(false_packs),
        "mean_delay_seconds": _round_mean(delays),
        "mean_lead_seconds": _round_mean(leads),
    }


def _evaluate_extended_stress(
    family: str,
    *,
    label: str,
    slope_limit: float,
    spread_limit: float,
    yellow_windows: int,
    red_windows: int,
) -> dict:
    """Evaluate against 2号's tuning-pool structural stress families (never touching holdout seeds)."""
    profile = dict(ext.DEFAULT_PROFILE)
    if family == "hot_normal":
        profile["ambient_temp_c"] = 41.0
    seed = ext.TUNING_SEED_BASE + 500 + list(ext.FAMILIES).index(family)
    samples = ext.generate_samples(family, profile, seed)
    by_window: list[list[dict]] = [[] for _ in range(profile["window_count"])]
    for s in samples:
        idx = s["seq"] // engine.WINDOW_SECONDS
        if 0 <= idx < profile["window_count"]:
            by_window[idx].append(s)
    res = _score_custom_stream(
        by_window,
        slope_limit=slope_limit,
        spread_limit=spread_limit,
        yellow_windows=yellow_windows,
        red_windows=red_windows,
        charge_modes=ext.CHARGE_LIKE,
    )
    plan = ext._fault_plan(family, profile)
    if plan is None:
        expected = 0
        detected = 0
        missed = 0
        false_alarms = 1 if res["red"] is not None else 0
        delay = None
        lead = None
    else:
        expected = 1
        hit = res["red"] is not None and res["red"] >= plan.onset_seq
        detected = 1 if hit else 0
        missed = 0 if hit else 1
        false_alarms = 1 if (res["red"] is not None and res["red"] < plan.onset_seq) else 0
        delay = (res["red"] - plan.onset_seq) if hit else None
        lead = (plan.severe_seq - res["first"]) if hit and res["first"] is not None else None
    family_labels = {
        "hot_normal": "扩展压力 · 高温正常（误报压测）",
        "probe_frozen": "扩展压力 · 温度探头冻结",
        "missing_cell_voltage": "扩展压力 · 缺单体电压",
        "disorder_duplicates": "扩展压力 · 乱序与重复帧",
        "reinstall_id": "扩展压力 · 换装换 ID",
    }
    return {
        "scope": "extended_tuning",
        "scenario": f"ext:{family}",
        "scenario_label": family_labels.get(family, family),
        "seed": seed,
        "rule_label": label,
        "slope_limit": slope_limit,
        "spread_limit": spread_limit,
        "yellow_windows": yellow_windows,
        "red_windows": red_windows,
        "expected": expected,
        "detected": detected,
        "missed": missed,
        "false_alarms": false_alarms,
        "mean_delay_seconds": delay,
        "mean_lead_seconds": lead,
        "insufficient_windows": res["insufficient_windows"],
    }


def run_sandbox(
    base_scenario: str,
    seed: int,
    *,
    temperature_margin: float | None = None,
    spread_margin: float | None = None,
    yellow_windows: int = engine._YELLOW_WINDOWS,
    red_windows: int = engine._RED_WINDOWS,
    scenarios: list[str] | None = None,
    extended_families: list[str] | None = None,
) -> dict:
    """Compare v1 baseline against a custom R&D candidate across baseline & extended stress cases."""
    details = rule_profile_details()
    v1 = details["profiles"][engine.DEFAULT_RULE]
    v2 = details["profiles"][engine.CANDIDATE_RULE]
    base_slope, base_spread = engine._calibrated_limits()
    def_sm = v1["temperature_margin_c_per_min"]
    def_vm = v1["spread_margin_mv"]

    cand_sm = v2["temperature_margin_c_per_min"] if temperature_margin is None else round(float(temperature_margin), 3)
    cand_vm = v2["spread_margin_mv"] if spread_margin is None else round(float(spread_margin), 3)
    cand_slope = round(base_slope + (cand_sm - def_sm), 3)
    cand_spread = round(base_spread + (cand_vm - def_vm), 3)

    chosen_scenarios = scenarios or [base_scenario, "normal", "spike", "gap"]
    chosen_scenarios = [s for s in dict.fromkeys(chosen_scenarios) if s in engine.SCENARIOS]
    chosen_ext = [f for f in dict.fromkeys(extended_families or ["hot_normal", "probe_frozen", "missing_cell_voltage"])
                  if f in ext.FAMILIES]

    rows = []
    configs = [
        ("battery-rules-v1", v1["slope_limit_c_per_min"], v1["spread_limit_mv"], engine._YELLOW_WINDOWS, engine._RED_WINDOWS),
        ("sandbox-candidate", cand_slope, cand_spread, yellow_windows, red_windows),
    ]
    for sc in chosen_scenarios:
        run_seeds = (seed, seed ^ 0x5A17) if sc == base_scenario else (seed,)
        for s_val in run_seeds:
            for lbl, sl, vl, yw, rw in configs:
                rows.append(_evaluate_baseline_scenario(
                    sc, s_val, label=lbl, slope_limit=sl, spread_limit=vl, yellow_windows=yw, red_windows=rw
                ))
    for fam in chosen_ext:
        for lbl, sl, vl, yw, rw in configs:
            rows.append(_evaluate_extended_stress(
                fam, label=lbl, slope_limit=sl, spread_limit=vl, yellow_windows=yw, red_windows=rw
            ))

    return {
        "candidate": {
            "temperature_margin_c_per_min": cand_sm,
            "spread_margin_mv": cand_vm,
            "slope_limit_c_per_min": cand_slope,
            "spread_limit_mv": cand_spread,
            "yellow_windows": yellow_windows,
            "red_windows": red_windows,
        },
        "baseline_v1": v1,
        "rows": rows,
    }


def blind_test_dashboard() -> dict:
    """Return read-only blind-test results for baseline and cross-scenario candidate models."""
    baseline = None
    if BASELINE_BLIND_PATH.is_file():
        raw = json.loads(BASELINE_BLIND_PATH.read_text(encoding="utf-8"))
        baseline = {key: value for key, value in raw.items() if key != "scored_rows"}
    candidate = None
    if CANDIDATE_BLIND_PATH.is_file():
        candidate = json.loads(CANDIDATE_BLIND_PATH.read_text(encoding="utf-8"))
    from .quality_cases import REPORT
    new_holdout = None
    if REPORT.is_file():
        document = json.loads(REPORT.read_bytes())
        new_holdout = {k:v for k,v in document.items() if k not in ("runs", "failures")}
        new_holdout["run_count"] = len(document["runs"])
    return {
        "holdout_policy": "留出盲测池（42 次扩展留出 80000001–80000042 + 12 次强扰动未见留出 80000043–80000054）仅用于最终只读评估，严禁参与任何训练或调参。",
        "baseline": baseline,
        "candidate": candidate,
        "new_holdout": new_holdout,
    }


def export_improvement_markdown(improvement: dict, quality: dict, dashboard: dict) -> str:
    """Build an auditable Markdown verification report for R&D/Quality review."""
    profiles = rule_profile_details()
    lines = [
        f"# 研发改进复验评审报告 · {improvement['id']}",
        "",
        f"- **改进单状态**：`{improvement.get('status', 'open')}`",
        f"- **关联质量线索**：`{improvement['signal_id']}`（异常批次 `{improvement['batch']}` vs 对照批次 `{improvement['baseline_batch']}`）",
        f"- **负责人**：{improvement['owner']}",
        f"- **创建时间**：{improvement['created_at']}",
        f"- **数据口径声明**：仿真对照与盲测数据均来自确定性本地仿真器，不代表实车 BMS 标定或生产准确率。",
        "",
        "## 一、待核查假设与改进措施",
        "",
        f"- **待核查假设**：{improvement['hypothesis']}",
        f"- **计划措施**：{improvement['action']}",
        f"- **复验结论**：{improvement.get('result') or '（待研发填写）'}",
        "",
        "## 二、默认规则基线参数",
        "",
        "| 规则版本 | 温升边距 (°C/min) | 温升限值 (°C/min) | 压差边距 (mV) | 压差限值 (mV) |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for ver, p in profiles["profiles"].items():
        lines.append(
            f"| {ver} | {p['temperature_margin_c_per_min']} | {p['slope_limit_c_per_min']} | "
            f"{p['spread_margin_mv']} | {p['spread_limit_mv']} |"
        )
    lines.extend(["", "## 三、标准规则对照复验（原种子 + 留出派生种子）", ""])
    comp = improvement.get("comparison") or []
    if comp:
        lines.extend([
            "| 规则版本 | 种子 | 预期 | 检出 | 漏报 | 误报 | 平均延迟 (s) | 平均提前量 (s) |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for r in comp:
            lines.append(
                f"| {r['rule_version']} | {r['seed']} | {r['expected']} | {r['detected']} | "
                f"{r['missed']} | {r['false_alarms']} | {r['mean_delay_seconds']} | {r['mean_lead_seconds']} |"
            )
    else:
        lines.append("暂未运行标准规则对照。")

    sandbox_runs = improvement.get("sandbox_runs") or []
    if sandbox_runs:
        latest = sandbox_runs[-1]
        cand = latest["candidate"]
        lines.extend([
            "",
            "## 四、最近一次沙盒参数与扩展压力对照",
            "",
            f"- 候选配置：温升限值 `{cand['slope_limit_c_per_min']} °C/min`，压差限值 `{cand['spread_limit_mv']} mV`，"
            f"黄警连续 `{cand['yellow_windows']}` 窗，红警连续 `{cand['red_windows']}` 窗",
            "",
            "| 场景 | 规则 | 种子 | 预期 | 检出 | 漏报 | 误报 | 延迟 (s) | 提前量 (s) |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for r in latest.get("rows", []):
            lines.append(
                f"| {r['scenario_label']} | {r['rule_label']} | {r['seed']} | {r['expected']} | "
                f"{r['detected']} | {r['missed']} | {r['false_alarms']} | "
                f"{r.get('mean_delay_seconds') if r.get('mean_delay_seconds') is not None else '—'} | "
                f"{r.get('mean_lead_seconds') if r.get('mean_lead_seconds') is not None else '—'} |"
            )

    if dashboard.get("baseline"):
        lines.extend(["", "## 五、P1 预测模型留出池盲测对照（42 次独立扩展留出运行）", ""])
        lines.extend([
            "| 轨道 | 模型 | 阈值 | TP | FP | FN | TN | 精确率 | 召回率 | F1 |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for name, m in dashboard["baseline"].get("models", {}).items():
            lines.append(
                f"| 基线 | {m['model_id']} | {m['threshold']:.4f} | {m['true_positive']} | {m['false_positive']} | "
                f"{m['false_negative']} | {m['true_negative']} | "
                f"{'—' if m['precision'] is None else f'{m['precision']:.3f}'} | "
                f"{'—' if m['recall'] is None else f'{m['recall']:.3f}'} | "
                f"{'—' if m['f1'] is None else f'{m['f1']:.3f}'} |"
            )
        if dashboard.get("candidate"):
            for name, m in dashboard["candidate"].get("extended_holdout", {}).get("models", {}).items():
                lines.append(
                    f"| 跨工况候选 | {m['model_id']} | {m['threshold']:.4f} | {m['true_positive']} | {m['false_positive']} | "
                    f"{m['false_negative']} | {m['true_negative']} | "
                    f"{'—' if m['precision'] is None else f'{m['precision']:.3f}'} | "
                    f"{'—' if m['recall'] is None else f'{m['recall']:.3f}'} | "
                    f"{'—' if m['f1'] is None else f'{m['f1']:.3f}'} |"
                )
            hard = dashboard["candidate"].get("hard_perturbed_holdout") or {}
            if hard.get("baseline") or hard.get("models"):
                lines.extend([
                    "",
                    f"## 六、P1 跨工况强扰动未见留出对照（{hard.get('runs', 12)} 次运行，{hard.get('windows', 0)} 可评窗）",
                    "",
                    "| 轨道 | 模型 | 阈值 | TP | FP | FN | TN | 精确率 | 召回率 | F1 |",
                    "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
                ])
                for track_label, bucket in (("冻结基线", hard.get("baseline", {})), ("跨工况候选", hard.get("models", {}))):
                    for _, m in bucket.items():
                        lines.append(
                            f"| {track_label} | {m['model_id']} | {m['threshold']:.4f} | {m['true_positive']} | {m['false_positive']} | "
                            f"{m['false_negative']} | {m['true_negative']} | "
                            f"{'—' if m['precision'] is None else f'{m['precision']:.3f}'} | "
                            f"{'—' if m['recall'] is None else f'{m['recall']:.3f}'} | "
                            f"{'—' if m['f1'] is None else f'{m['f1']:.3f}'} |"
                        )
    return "\n".join(lines) + "\n"
