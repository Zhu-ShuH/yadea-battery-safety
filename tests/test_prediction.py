"""End-to-end regression checks for the analyst-only 120-second forecast."""

import csv
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from battery_demo.app import create_app


API = "/api/battery"
PREDICTION = API + "/prediction"
AUTH = {"Authorization": "Bearer test-analyst-only"}
BASELINE = Path(__file__).resolve().parents[1] / "docs" / "课程报告" / "机器学习"
FROZEN = BASELINE / "逻辑回归基线"
MODEL_IDS = ["p1-logit-v2", "p1-ols-v1", "p1-gradient-v1"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("BATTERY_ANALYST_TOKEN", "test-analyst-only")
    with TestClient(create_app(tmp_path / "prediction.db", auto_tick=False)) as test_client:
        yield test_client


def replay(client, scenario, seed=None):
    payload = {"scenario": scenario}
    if seed is not None:
        payload["seed"] = seed
    response = client.post(API + "/replays", json=payload)
    assert response.status_code == 201
    return response.json()["id"]


def advance(client, replay_id, steps):
    for _ in range(steps):
        response = client.post(API + f"/replays/{replay_id}/control", json={"action": "step"})
        assert response.status_code == 200


def predict(client, replay_id, battery="A01", window=None):
    params = {"replay_id": replay_id, "battery_id": battery}
    if window is not None:
        params["window_index"] = window
    response = client.get(PREDICTION, params=params, headers=AUTH)
    assert response.status_code == 200, response.text
    return response.json()


def assert_unscored(body, status="insufficient_data"):
    assert body["status"] == status
    assert body["score"] is None
    assert body["flagged"] is None
    if status in ("insufficient_data", "outside_model_scope"):
        assert [m["model_id"] for m in body["models"]] == MODEL_IDS
        for model in body["models"]:
            assert model["status"] == status
            assert model["score"] is None and model["threshold"] is None and model["flagged"] is None


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def test_bearer_required_even_for_analysis_view(client):
    run = replay(client, "normal")
    params = {"replay_id": run, "battery_id": "A01", "role": "analysis"}
    for header in ({}, {"Authorization": "Basic wrong"}, {"Authorization": "Bearer wrong"}):
        response = client.get(PREDICTION, params=params, headers=header)
        assert response.status_code == 401
        assert "score" not in response.json()
    assert client.get(PREDICTION, params=params, headers=AUTH).status_code == 200


def test_missing_analyst_configuration_fails_closed(tmp_path, monkeypatch):
    monkeypatch.delenv("BATTERY_ANALYST_TOKEN", raising=False)
    with TestClient(create_app(tmp_path / "unconfigured.db", auto_tick=False)) as test_client:
        run = replay(test_client, "fleet")
        params = {"replay_id": run, "battery_id": "A01"}
        assert test_client.get(PREDICTION, params=params).status_code == 401
        assert test_client.get(PREDICTION, params=params, headers=AUTH).status_code == 503


def test_probability_and_three_evidence_windows_match_frozen_test_exports(client):
    model = json.loads((FROZEN / "模型参数.json").read_text(encoding="utf-8-sig"))
    scored = {(int(r["root_seed"]), r["battery_id"], int(r["end_seq_excl"])): r
              for r in csv_rows(FROZEN / "测试集预测.csv")}
    features = {(r["replay_key"], r["battery_id"], int(r["end_seq_excl"])): r
                for r in csv_rows(BASELINE / "充电窗口特征表.csv")}
    seeds = (526660992, 797503066)
    ids = {}
    for seed in seeds:
        ids[seed] = replay(client, "fleet", seed)
        advance(client, ids[seed], 5)

    # Both replays share the same battery IDs and clock. Query the older replay
    # after creating the newer one, including an earlier-than-current window.
    cases = [(seeds[0], "A01", 90), (seeds[1], "A01", 90),
             (seeds[0], "B20", 90), (seeds[0], "A01", 120)]
    for seed, battery, end in cases:
        official = scored[seed, battery, end]
        observation = features[official["replay_key"], battery, end]
        idx = end // 30 - 1
        body = predict(client, ids[seed], battery, idx)
        assert body["status"] == "available"
        assert body["first_red_end_seq"] is None
        assert body["model_id"] == model["model_id"]
        assert body["threshold"] == pytest.approx(model["threshold"], abs=1e-12, rel=0)
        assert body["horizon_seconds"] == 120
        assert body["end_seq_excl"] == end
        assert body["score"] == pytest.approx(float(official["probability"]), abs=1e-10, rel=0)
        assert body["flagged"] is bool(int(official["predicted"]))
        assert len(body["windows"]) == 3
        for offset, record in enumerate(body["windows"]):
            index, lag = idx - 2 + offset, f"l{2 - offset}"
            assert (record["window_index"], record["start_seq"], record["end_seq"]) == (
                index, index * 30, (index + 1) * 30
            )
            assert record["valid_count"] == int(observation["n_valid_" + lag])
            for field, column in (("temp_max", "temp_c"), ("slope", "slope_cmin"), ("spread", "spread_mv")):
                assert record[field] == pytest.approx(float(observation[f"{column}_{lag}"]), abs=1e-9)


def test_only_committed_consecutive_windows_from_same_pack_are_scored(client):
    run = replay(client, "fleet")
    assert_unscored(predict(client, run))
    advance(client, run, 2)
    assert_unscored(predict(client, run))
    future = {"replay_id": run, "battery_id": "A01", "window_index": 2}
    assert client.get(PREDICTION, params=future, headers=AUTH).status_code == 422
    advance(client, run, 4)
    # The first two windows still have insufficient history now that later
    # windows exist. The default target is the last committed one.
    assert_unscored(predict(client, run, window=1))
    assert predict(client, run)["end_seq_excl"] == 180
    assert predict(client, run, window=2)["end_seq_excl"] == 90
    for params in ({"replay_id": run, "battery_id": "absent"},
                   {"replay_id": "missing-replay", "battery_id": "A01"}):
        assert client.get(PREDICTION, params=params, headers=AUTH).status_code == 404
    assert client.get(PREDICTION, params={**future, "window_index": -1}, headers=AUTH).status_code == 422


def test_three_online_models_match_scores_frozen_on_a_new_root(client):
    run = replay(client, "fleet", 2149731463)
    advance(client, run, 5)
    # Offline predictions from the eight-root validation. The tree score at
    # its inclusive threshold and OLS outputs on both sides of [0,1] matter.
    cases = [
        ("A01", 90,  [5.634692512387741e-05, 0.002877271571808444, 0.0001953963560144354]),
        ("A01", 120, [0.9971782934356049, 0.9825020282859761, 0.9965317146779828]),
        ("B01", 90,  [0.00015950473347310735, -0.011845737973304757, 0.0001953963560144354]),
        ("B01", 150, [0.9980466570644291, 1.0400619752696452, 0.9965317146779828]),
    ]
    thresholds = [0.9875031491475961, 0.9426065800930337, 0.9965317146779828]
    for battery, end, expected in cases:
        body = predict(client, run, battery, end // 30 - 1)
        assert [window["end_seq"] for window in body["windows"]] == [end - 60, end - 30, end]
        models = body["models"]
        assert [m["model_id"] for m in models] == MODEL_IDS
        assert [m["output_kind"] for m in models] == ["probability", "linear_score", "probability"]
        for model, score, threshold in zip(models, expected, thresholds, strict=True):
            assert model["status"] == "available"
            assert model["score"] == pytest.approx(score, abs=1e-12, rel=0)
            assert model["threshold"] == threshold
            assert model["flagged"] is (score >= threshold)
        for key in ("model_id", "status", "score", "threshold", "flagged"):
            assert body[key] == models[0][key]


def test_first_event_predictions_match_all_held_out_replays(client):
    exported = csv_rows(FROZEN / "测试集预测.csv")
    runs = {}
    prior_count = 0
    for row in exported:
        seed = int(row["root_seed"])
        if seed not in runs:
            runs[seed] = replay(client, "fleet", seed)
            advance(client, runs[seed], 12)
        end = int(row["end_seq_excl"])
        # Score historical windows after all future observations are committed.
        result = client.app.state.store.prediction(runs[seed], row["battery_id"], as_of_window=end // 30 - 1)
        assert result["status"] == row["prediction_status"]
        if row["label_status"] == "prior_event":
            prior_count += 1
            assert result["status"] == "outside_model_scope"
        if result["status"] == "outside_model_scope":
            assert_unscored(result, "outside_model_scope")
            assert result["first_red_end_seq"] == int(row["first_red_end_seq"]) <= end
            assert result["threshold"] is None and row["probability"] == row["predicted"] == ""
        else:
            assert result["score"] == pytest.approx(float(row["probability"]), abs=1e-10, rel=0)
            assert result["flagged"] is bool(int(row["predicted"]))
    assert len(exported) == 1200 and prior_count == 87
    case = predict(client, runs[526660992], window=6)
    assert_unscored(case, "outside_model_scope")
    assert case["end_seq_excl"] == 210 and case["first_red_end_seq"] == 150


def test_replay_gap_does_not_hide_red_alert_or_backfill_old_score(client):
    run = replay(client, "gap")
    advance(client, run, 8)
    state_params = {"replay_id": run, "battery_id": "A01"}
    before = client.get(API + "/state", params=state_params).json()
    tickets = client.get(API + "/tickets", params={"replay_id": run}).json()
    assert before["selected"]["severity"] == "red"
    assert before["selected"]["data_status"] == "insufficient"
    gap = predict(client, run)
    assert_unscored(gap)
    assert gap["first_red_end_seq"] == 180
    assert client.get(API + "/state", params=state_params).json() == before
    assert client.get(API + "/tickets", params={"replay_id": run}).json() == tickets
    # Verify that prediction-only fields do not leak into nested owner-state records.
    encoded = json.dumps(before)
    for key in ("prediction", "score", "flagged", "model_id", "models", "output_kind", "horizon_seconds"):
        assert f'"{key}":' not in encoded
    advance(client, run, 3)
    for idx in (7, 8, 9):
        assert_unscored(predict(client, run, window=idx))
    recovered = predict(client, run)
    assert_unscored(recovered, "outside_model_scope")
    assert [w["window_index"] for w in recovered["windows"]] == [8, 9, 10]


def test_first_observed_red_survives_closure_recovery_and_another_alert(client, monkeypatch):
    from battery_demo import engine

    run = replay(client, "anomaly")
    advance(client, run, 6)
    ticket, = client.get(API + "/tickets", params={"replay_id": run}).json()["tickets"]
    for body in ({"action": "assign", "site": "north"},
                 {"action": "review", "outcome": "confirmed", "evidence": "复核记录", "measure": "继续跟踪"},
                 {"action": "close"}):
        response = client.post(API + f"/tickets/{ticket['id']}/action",
                               json={**body, "request_id": "test-" + body["action"]})
        assert response.status_code == 200, response.text

    samples = engine._sample_window

    def with_recovery(scenario, seed, battery, index):
        return samples("normal" if 6 <= index <= 8 else scenario, seed, battery, index)

    monkeypatch.setattr(engine, "_sample_window", with_recovery)
    advance(client, run, 6)
    first = client.get(API + f"/events/{ticket['event_id']}").json()
    assert first["status"] == "resolved" and first["episode_ended"] == 1
    later = client.get(API + "/state", params={"replay_id": run, "battery_id": "A01"}).json()["selected"]
    assert later["severity"] == "red" and later["current_event_id"] != first["id"]
    for index in (5, 8, 11):
        reading = predict(client, run, window=index)
        assert_unscored(reading, "outside_model_scope")
        assert reading["first_red_end_seq"] == 180
    earlier = predict(client, run, window=4)
    assert earlier["status"] == "available" and earlier["first_red_end_seq"] is None


def test_missing_committed_window_cannot_be_replaced_by_older_or_future_windows(client, tmp_path):
    run = replay(client, "fleet")
    advance(client, run, 7)
    # Create a storage gap in A01 only; raw frames and other packs' windows
    # remain. There is sufficient history on both sides to catch LIMIT-3 bugs.
    with closing(sqlite3.connect(tmp_path / "prediction.db")) as db, db:
        db.execute("DELETE FROM windows WHERE replay_id=? AND battery_id=? AND idx=?",
                   (run, "A01", 3))
    assert_unscored(predict(client, run, "A01", 5))
    assert predict(client, run, "B01", 5)["status"] == "available"
    assert_unscored(predict(client, run, "A01", 6), "outside_model_scope")


def test_current_window_with_fewer_than_24_raw_frames_is_not_scored(client, tmp_path):
    run = replay(client, "anomaly")
    advance(client, run, 7)
    assert_unscored(predict(client, run, window=5), "outside_model_scope")
    with closing(sqlite3.connect(tmp_path / "prediction.db")) as db, db:
        deleted = db.execute("DELETE FROM samples WHERE replay_id=? AND battery_id=? AND seq BETWEEN ? AND ?",
                             (run, "A01", 173, 179)).rowcount
        assert deleted == 7  # 23/30 remain; the stored window still claims 30.
    assert_unscored(predict(client, run, window=5))
    assert predict(client, run, window=4)["status"] == "available"


def test_idle_window_breaks_history_even_with_30_frames(client):
    run = replay(client, "normal")
    advance(client, run, 4)
    assert_unscored(predict(client, run, window=2))  # Window zero was idle.
    assert [w["window_index"] for w in predict(client, run)["windows"]] == [1, 2, 3]
    advance(client, run, 8)
    assert_unscored(predict(client, run, window=11))  # Final window is idle too.


def test_unreadable_frozen_model_keeps_existing_risk_and_owner_flow(client, tmp_path, monkeypatch):
    from battery_demo import prediction

    run = replay(client, "anomaly")
    advance(client, run, 6)
    params = {"replay_id": run, "battery_id": "A01"}
    previous = client.get(API + "/state", params=params).json()["selected"]
    assert previous["severity"] == "red"
    original = predict(client, run, window=4)
    corrupt = tmp_path / "corrupt-model.json"
    corrupt.write_text("{invalid", encoding="utf-8")
    monkeypatch.setattr(prediction, "MODEL_PATH", corrupt)
    failed = predict(client, run, window=4)
    assert_unscored(failed, "model_unavailable")
    assert failed["models"][0]["status"] == "model_unavailable"
    assert failed["models"][0]["score"] is None
    assert failed["models"][1:] == original["models"][1:]
    assert_unscored(predict(client, run), "outside_model_scope")
    assert client.get(API + "/state", params=params).json()["selected"] == previous
    response = client.post(API + f"/events/{previous['current_event_id']}/request", json={})
    assert response.status_code == 200 and response.json()["status"] == "pending"


@pytest.mark.parametrize(("path_name", "failed_id"), [
    ("LINEAR_MODEL_PATH", "p1-ols-v1"), ("TREE_MODEL_PATH", "p1-gradient-v1"),
])
def test_one_unavailable_candidate_preserves_other_model_scores(client, tmp_path, monkeypatch, path_name, failed_id):
    from battery_demo import prediction

    run = replay(client, "fleet", 2149731463)
    advance(client, run, 4)
    original = predict(client, run)
    monkeypatch.setattr(prediction, path_name, tmp_path / "missing.json")
    result = predict(client, run)
    assert result["score"] == original["score"]
    for previous, current in zip(original["models"], result["models"], strict=True):
        if previous["model_id"] == failed_id:
            assert current["model_id"] == failed_id and current["status"] == "model_unavailable"
            assert current["score"] is None and current["threshold"] is None and current["flagged"] is None
        else:
            assert previous == current
