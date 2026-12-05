"""Tests for the extended scenario simulation (battery_demo/extended.py)."""

from __future__ import annotations

import json

import pytest

from battery_demo import extended as ext


def _row(scenario_id):
    table = {row["scenario_id"]: row for row in ext.scenario_rows()}
    return table[scenario_id]


def _run(scenario_id):
    row = _row(scenario_id)
    profile = {**ext.DEFAULT_PROFILE, **row["overrides"]}
    return ext.score_run(scenario_id, row["family"], profile, row["seed"])


def test_scenario_table_has_73_runs_with_the_documented_seed_accounts():
    rows = ext.scenario_rows()
    assert len(rows) == ext.TOTAL_RUNS == 73
    holdout = [row for row in rows if row["holdout"]]
    assert len(holdout) == ext.HOLDOUT_TOTAL == 42
    assert {row["seed"] for row in holdout} == {
        ext.HOLDOUT_SEED_BASE + index
        for index in range(ext.HOLDOUT_TOTAL)
    }
    fault_holdout = {row["scenario_id"] for row in holdout if row["family"] in ext.FAULT_HOLDOUT_FAMILIES}
    assert fault_holdout == {f"{family}-hold{n}" for family in ext.FAULT_HOLDOUT_FAMILIES for n in range(1, 7)}
    tuning = [row for row in rows if not row["holdout"]]
    assert all(ext.TUNING_SEED_BASE <= row["seed"] < ext.TUNING_SEED_BASE + 96 for row in tuning)
    seeds = [row["seed"] for row in rows]
    assert len(set(seeds)) == ext.TOTAL_RUNS
    assert not set(seeds) & ext.RESERVED_ROOT_SEEDS


def test_same_profile_and_seed_reproduce_byte_identical_output(tmp_path):
    row = _row("oat-base")
    profile = {**ext.DEFAULT_PROFILE, **row["overrides"]}
    first = ext.build_bytes(row["scenario_id"], row["family"], profile, row["seed"])
    second = ext.build_bytes(row["scenario_id"], row["family"], profile, row["seed"])
    assert first == second


def test_baseline_anomaly48_trips_yellow_then_red_after_the_onset():
    frames, windows, truth = _run("oat-base")
    signals = [(window["window_no"], window["signal"]) for window in windows if window["signal"]]
    first_yellow = signals[0][0]
    first_red = next(number for number, signal in signals if signal == "red")
    assert first_yellow >= ext.DEFAULT_PROFILE["onset_window"]
    assert first_red > first_yellow
    risks = [window["event_risk"] for window in windows]
    assert risks[0] == "normal"
    assert "red" in risks
    assert risks.index("red") >= risks.index("yellow")


def test_hot_normal_stays_calm_under_high_ambient():
    frames, windows, truth = _run("hot_normal-base")
    assert all(not window["signal"] for window in windows)
    assert all(window["event_risk"] == "normal" for window in windows)
    assert all(window["data_status"] == "ok" for window in windows)
    assert truth["anchors"] == {}


def test_noisy_weak_fault_delays_the_red_confirmation():
    _, windows, _ = _run("cross-x5")
    signals = [(window["window_no"], window["signal"]) for window in windows if window["signal"]]
    first_yellow = next(number for number, signal in signals if signal == "yellow")
    first_red = next(number for number, signal in signals if signal == "red")
    assert first_red > first_yellow


def test_handoff_files_carry_no_injection_anchors(tmp_path):
    row = _row("probe_frozen-base")
    documents = ext.build_bytes(
        row["scenario_id"], row["family"], {**ext.DEFAULT_PROFILE, **row["overrides"]}, row["seed"]
    )
    handoff = documents["frames.csv"] + documents["windows.csv"] + documents["SHA256SUMS"]
    text = handoff.decode("utf-8")
    for token in ext._ANCHOR_TOKENS:
        assert token not in text
    truth = json.loads(documents["truth.json"].decode("utf-8"))
    assert truth["anchors"]["frozen_probe"]["from_seq"] == 20 * ext.WINDOW_SECONDS


def test_frozen_probe_holds_one_constant_value_from_the_anchor_on():
    row = _row("probe_frozen-base")
    profile = {**ext.DEFAULT_PROFILE, **row["overrides"]}
    samples = ext.generate_samples(row["family"], profile, row["seed"])
    from_seq = ext.FAMILY_ANCHORS["probe_frozen"]["from_window"] * ext.WINDOW_SECONDS
    frozen = {sample["temperatures"][1] for sample in samples if sample["seq"] >= from_seq}
    assert len(frozen) == 1
    before = {sample["temperatures"][1] for sample in samples if sample["seq"] < from_seq}
    assert len(before) > 1


def test_missing_cell_degrades_spread_instead_of_crashing():
    frames, windows, truth = _run("missing_cell_voltage-base")
    from_seq = ext.FAMILY_ANCHORS["missing_cell_voltage"]["from_window"] * ext.WINDOW_SECONDS
    empty_cells = [
        row for row in frames if row["seq"] >= from_seq and row["cell_07_v"] == ""
    ]
    assert empty_cells
    full_cells = [row for row in frames if row["seq"] < from_seq]
    assert all(row["cell_07_v"] != "" for row in full_cells)
    degraded_windows = [window for window in windows if window["data_status"] == "degraded"]
    assert degraded_windows and degraded_windows[0]["window_no"] == from_seq // ext.WINDOW_SECONDS + 1
    assert all(window["spread_mv"] not in ("", None) for window in windows)


def test_disorder_and_duplicate_windows_are_visible_in_the_frames():
    frames, windows, _ = _run("disorder_duplicates-base")
    anchors = ext.FAMILY_ANCHORS["disorder_duplicates"]
    ooo_start = anchors["ooo_window"] * ext.WINDOW_SECONDS
    ooo_rows = [row["seq"] for row in frames if ooo_start <= row["seq"] < ooo_start + ext.WINDOW_SECONDS]
    assert ooo_rows == sorted(ooo_rows, reverse=True)
    dup_start = anchors["dup_window"] * ext.WINDOW_SECONDS
    dup_rows = [row["seq"] for row in frames if dup_start <= row["seq"] < dup_start + ext.WINDOW_SECONDS]
    assert len(dup_rows) == ext.WINDOW_SECONDS + anchors["dup_count"]
    assert len(frames) == 48 * ext.WINDOW_SECONDS + anchors["dup_count"]
    statuses = {window["window_no"]: window["data_status"] for window in windows}
    assert statuses[anchors["ooo_window"] + 1] == "degraded"
    assert statuses[anchors["dup_window"] + 1] == "degraded"


def test_reinstall_switches_identity_with_a_continuous_stream():
    frames, windows, truth = _run("reinstall_id-base")
    at_seq = ext.FAMILY_ANCHORS["reinstall_id"]["at_window"] * ext.WINDOW_SECONDS
    ids_by_seq = {row["seq"]: row["battery_id"] for row in frames}
    assert ids_by_seq[at_seq - 1] == "A01"
    assert ids_by_seq[at_seq] == "C01"
    voltages = [row["pack_voltage_v"] for row in frames if at_seq - 5 <= row["seq"] <= at_seq + 5]
    assert max(voltages) - min(voltages) < 0.2  # no jump across the swap
    swap_status = {window["window_no"]: window["data_status"] for window in windows}
    assert swap_status[at_seq // ext.WINDOW_SECONDS + 1] == "degraded"
    assert truth["anchors"]["reinstall"]["new_id"] == "C01"


def test_export_and_check_round_trip(tmp_path):
    row = _row("oat-amb41")
    result = ext.export_run(row, tmp_path)
    directory = result["directory"]
    assert ext.check_directory(directory) == []
    registry = tmp_path / "registry.jsonl"
    ext._append_registry(tmp_path, result["registry_line"])
    lines = [json.loads(line) for line in registry.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 1 and lines[0]["holdout"] is False
    (directory / "windows.csv").write_bytes(b"tampered\n")
    assert ext.check_directory(directory)


def test_exported_holdout_run_is_flagged_in_the_registry(tmp_path):
    row = _row("hot_normal-hold1")
    result = ext.export_run(row, tmp_path)
    ext._append_registry(tmp_path, result["registry_line"])
    entry = json.loads((tmp_path / "registry.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert entry["holdout"] is True
    assert ext.HOLDOUT_SEED_BASE <= entry["seed"] < ext.HOLDOUT_SEED_BASE + ext.HOLDOUT_TOTAL
    assert ext.check_directory(result["directory"]) == []
