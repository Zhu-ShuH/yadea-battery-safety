"""Tests for the blind evaluation over the extended holdout pool."""

import json

import pytest

from battery_demo import blind_test as bt
from battery_demo import extended as ext
from battery_demo import prediction


def test_label_covers_all_four_truth_outcomes():
    horizon = prediction.HORIZON
    coverage = set(range(100, 300))
    # positive: event inside (end, end + horizon]
    assert bt._label(150, 260, coverage) == (1, "positive", 120)
    # negative: event beyond the horizon
    assert bt._label(150, 320, coverage) == (0, "negative", 120)
    # no event at all
    assert bt._label(150, None, coverage) == (0, "negative", 120)
    # event at or before the scoring point is excluded
    assert bt._label(150, 150, coverage)[1] == "prior_event"
    assert bt._label(150, 100, coverage)[1] == "prior_event"
    # the 120 s follow-up must be fully covered
    broken = coverage - {200}
    assert bt._label(150, None, broken)[1] == "incomplete_followup"


def test_confusion_matches_a_known_two_by_two():
    labels = [1, 1, 0, 0, 1, 0]
    flags = [1, 0, 1, 0, 1, 0]
    result = bt._confusion(labels, flags)
    assert result["positives"] == 3 and result["negatives"] == 3
    assert result["true_positive"] == 2
    assert result["false_negative"] == 1
    assert result["false_positive"] == 1
    assert result["true_negative"] == 2
    assert result["precision"] == pytest.approx(2 / 3)
    assert result["recall"] == pytest.approx(2 / 3)
    assert result["f1"] == pytest.approx(2 / 3)


def test_severe_event_seq_follows_the_deterministic_plan():
    profile = {**ext.DEFAULT_PROFILE}
    assert bt._severe_event_seq("oat", profile) == profile["onset_window"] * ext.WINDOW_SECONDS + 135
    assert bt._severe_event_seq("cross", profile) == profile["onset_window"] * ext.WINDOW_SECONDS + 135
    assert bt._severe_event_seq("hot_normal", profile) is None


def test_full_blind_pass_over_one_exported_holdout_run(tmp_path, monkeypatch):
    row = {item["scenario_id"]: item for item in ext.scenario_rows()}["oat-hold1"]
    result = ext.export_run(row, tmp_path)
    (tmp_path / "registry.jsonl").write_text(json.dumps(result["registry_line"], ensure_ascii=False) + "\n",
                                             encoding="utf-8")
    monkeypatch.setattr(bt, "EXTENDED_ROOT", tmp_path)
    report = bt.generate()
    assert report["holdout_runs"] == 1
    scored = report["scored_rows"]
    assert scored, "故障留出运行必须产生可评窗口"
    positives = [row for row in scored if row["label_120s"] == 1]
    assert positives, "oat-hold1 注入了故障，必须有正样本"
    for row in scored:
        assert set(prediction.FEATURES) <= set(row)
        assert row["family"] == "oat"
    logistic = report["models"]["logistic_shadow"]
    assert logistic["false_positive"] == 0, "留出池盲测不应出现误报"
    assert logistic["true_positive"] + logistic["false_negative"] == len(positives)


def test_observe_run_lag_order_matches_prediction_pipeline(tmp_path):
    """Ensure history[0] maps to l2 (oldest), history[2] to l0 (newest), and delta == l0 - l2."""
    row = {item["scenario_id"]: item for item in ext.scenario_rows()}["oat-hold1"]
    ext.export_run(row, tmp_path)
    obs, _ = bt._observe_run(tmp_path / row["scenario_id"])
    avail = [item for item in obs if item["prediction_status"] == "available"]
    assert avail
    for item in avail:
        assert item["d_temp_c"] == pytest.approx(round(item["temp_c_l0"] - item["temp_c_l2"], 3))
        assert item["d_slope_cmin"] == pytest.approx(round(item["slope_cmin_l0"] - item["slope_cmin_l2"], 3))
        assert item["d_spread_mv"] == pytest.approx(round(item["spread_mv_l0"] - item["spread_mv_l2"], 3))
    # Verify latest positive window sees rising spread at l0 (not inverted into l2)
    last_avail = avail[-1]
    assert last_avail["spread_mv_l0"] >= last_avail["spread_mv_l2"]
