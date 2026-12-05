"""Exercise the real APIs and a failed transaction/restart against temporary databases."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from battery_demo import engine, store as store_module
from battery_demo.app import create_app
from battery_demo.evaluation import run_metrics
from battery_demo.store import Store

API = "/api/battery"


def test_qwen_distinguishes_reply_format_from_network_failure():
    import json
    from battery_demo.qwen_vision import parse_readings
    from battery_demo.store import StoreError
    def envelope(content):
        return json.dumps({"choices": [{"message": {"content": content}}]}).encode()
    reply = parse_readings(envelope('```json\n{"readings":[{"kind":"number","value":42}]}\n```'))
    assert reply == [{"label": "可见数字", "value": "42", "unit": ""}]
    with pytest.raises(StoreError, match="HTTP 200"):
        parse_readings(envelope("回复不符合结构"))


def test_qwen_config_requires_successful_image_probe_and_never_returns_key(tmp_path, monkeypatch):
    from battery_demo import qwen_vision
    from battery_demo.attachments import problem

    with TestClient(create_app(tmp_path / "vision.db", auto_tick=False)) as client:
        url = API + "/qwen"
        cfg = {"region": "beijing", "model": "qwen3-vl-plus", "key": "sample-credential"}
        assert not client.get(url).json()["configured"]
        monkeypatch.setattr(qwen_vision, "test_key", lambda cfg: None)
        response = client.put(url, json=cfg)
        assert response.json()["configured"] and cfg["key"] not in response.text

        def reject(cfg):
            raise problem(502, "百炼鉴权失败")

        monkeypatch.setattr(qwen_vision, "test_key", reject)
        assert client.put(url, json={**cfg, "region": "us"}).status_code == 502
        assert client.get(url).json()["region"] == "beijing"
        assert not client.delete(url).json()["configured"]


def get(client, path):
    response = client.get(API + path)
    assert response.status_code == 200, response.text
    return response.json()


def post(client, path, payload, status=200):
    response = client.post(API + path, json=payload)
    assert response.status_code == status, response.text
    return response.json()


def finish(client, replay):
    for _ in range(replay["completed_windows"], replay["total_windows"]):
        replay = post(client, f"/replays/{replay['id']}/control", {"action": "step"})
    return replay


def test_workspace_controls_reject_a_replay_replaced_by_another_window(tmp_path):
    with TestClient(create_app(tmp_path / "replay.db", auto_tick=False)) as client:
        original = get(client, "/state")["replay"]
        current = post(client, "/replays", {"scenario": "normal", "expected_current_id": original["id"]}, 201)

        # The first window is still displaying the old replay when the action reaches the server.
        post(client, f"/replays/{original['id']}/control", {"action": "step", "current_only": True}, 409)
        post(client, "/replays", {"scenario": "spike", "expected_current_id": original["id"]}, 409)
        assert get(client, "/state")["replay"] == current
        assert get(client, f"/state?replay_id={original['id']}")["replay"] == original

        advanced = post(client, f"/replays/{current['id']}/control", {"action": "step", "current_only": True})
        assert advanced["id"] == current["id"] and advanced["completed_windows"] == 1


def test_five_role_closed_loop_and_dedup(tmp_path, monkeypatch):
    monkeypatch.delenv("BATTERY_MODEL_URL", raising=False)
    with TestClient(create_app(tmp_path / "demo.db", auto_tick=False)) as client:
        initial = get(client, "/state")
        assert len(initial["packs"]) == 40
        assert initial["replay"]["completed_windows"] == 3
        assert initial["selected"]["alerts"] == []
        assert initial["selected"]["samples"][-1]["seq"] == 89
        assert finish(client, initial["replay"])["status"] == "complete"
        user = get(client, "/state?battery_id=A01")
        assert user["selected"]["severity"] == "red"
        assert [a["severity"] for a in user["selected"]["alerts"]] == ["red", "yellow"]
        event_id = user["selected"]["current_event_id"]
        event = get(client, f"/events/{event_id}")
        assert event["trigger"]["window_index"] == 5
        assert event["cause"] == "charge_dual_signal"
        assert "severe_seq" not in event
        assert "rule_version" in event["trigger"]
        analysis = get(client, f"/events/{event_id}/explain")
        assert analysis["mode"] == "rules"
        assert analysis["facts"] and analysis["citations"]
        ticket = post(client, f"/events/{event_id}/request", {})
        assert ticket["id"] == post(client, f"/events/{event_id}/request", {})["id"]
        assert len(get(client, "/tickets")["tickets"]) == 6

        path = f"/tickets/{ticket['id']}/action"
        assignment = {"action": "assign", "site": "north", "request_id": "dispatch-first"}
        assert post(client, path, assignment)["status"] == "assigned"
        assert len(post(client, path, assignment)["history"]) == 2
        post(client, path, {**assignment, "site": "east"}, 409)
        post(client, path, {"action": "close", "request_id": "too-early"}, 409)
        post(client, path, {"action": "review", "request_id": "missing", "outcome": "confirmed"}, 422)
        reviewed = post(client, path, {"action": "review", "request_id": "review-first",
                        "outcome": "confirmed", "evidence": "模拟遥测与网点检测记录", "measure": "复测并记录电池状态"})
        assert reviewed["status"] == "reviewed"
        assert post(client, path, {"action": "close", "request_id": "closed-first"})["status"] == "closed"
        assert get(client, f"/events/{event_id}")["status"] == "resolved"
        selected = get(client, "/state?battery_id=A01")["selected"]
        assert selected["ticket_status"] == "closed"
        assert selected["severity"] == "red"  # Workflow closure leaves continuing telemetry evidence visible.

        quality = get(client, "/quality")
        batch_a, batch_b = quality["batches"]
        assert (batch_a["affected"], batch_a["observed"], batch_a["confirmed"]) == (5, 20, 1)
        assert (batch_b["affected"], batch_b["observed"]) == (1, 20)
        signal, = quality["signals"]
        assert signal["status"] == "investigate"
        assert event_id in signal["event_ids"] and ticket["id"] in signal["ticket_ids"]
        record = post(client, "/improvements", {
            "signal_id": signal["id"], "owner": "质量工程师", "hypothesis": "复核电芯一致性",
            "action": "对比两版规则与保留种子回放",
        }, status=201)
        assert record["event_ids"] == signal["event_ids"]
        comparison = post(client, f"/improvements/{record['id']}/compare", {})["comparison"]
        assert len({row["seed"] for row in comparison}) == 2
        assert len({row["rule_version"] for row in comparison}) == 2
        assert all(row["detected"] == row["expected"] == 6 and row["false_alarms"] == 0 for row in comparison)
        updated = client.patch(API + f"/improvements/{record['id']}", json={"result": "复验完成"})
        assert updated.json()["result"] == "复验完成"
        assert get(client, "/improvements")["improvements"][0]["comparison"] == comparison


def test_missing_data_stays_red_and_has_no_duplicate_work(tmp_path):
    database = tmp_path / "gap.db"
    with TestClient(create_app(database, auto_tick=False)) as client:
        replay = post(client, "/replays", {"scenario": "gap"}, status=201)
        path = f"/replays/{replay['id']}/control"
        for _ in range(8):
            post(client, path, {"action": "step"})
        missing = get(client, "/state")["selected"]
        assert missing["latest"]["valid_count"] == 0
        assert missing["data_status"] == "insufficient"
        assert missing["severity"] == "red"
        assert len(missing["alerts"]) == 2
    with TestClient(create_app(database, auto_tick=False)) as client:
        assert get(client, "/state")["selected"] == missing
        finish(client, get(client, "/state")["replay"])
        assert len(get(client, "/tickets")["tickets"]) == 1
        assert len(get(client, "/state")["selected"]["alerts"]) == 2


def test_replay_clock_changes_speed_and_pauses(tmp_path, monkeypatch):
    tick = [100.0]
    monkeypatch.setattr(store_module, "time", SimpleNamespace(time=lambda: tick[0]))
    store = Store(tmp_path / "controlled.db")
    try:
        replay = store.state()["replay"]
        identifier = replay["id"]
        assert store.control(identifier, "speed", 30)["speed"] == 30
        assert store.control(identifier, "resume")["status"] == "running"
        store.tick()
        store.tick()
        assert store.state()["replay"]["completed_windows"] == 4
        store.control(identifier, "pause")
        tick[0] += 100
        store.tick()
        assert store.state()["replay"]["completed_windows"] == 4
        store.control(identifier, "resume")
        store.tick()
        assert store.state()["replay"]["completed_windows"] == 5
    finally:
        store.close()


def test_window_commit_rolls_back_and_retries_without_partial_samples(tmp_path, monkeypatch):
    database = tmp_path / "resume.db"
    store = Store(database)
    replay = store.state()["replay"]
    original = engine.evaluate_window

    def interrupted(scenario, seed, battery_id, index, previous, version):
        if battery_id == "A02":
            raise RuntimeError("interrupted")
        return original(scenario, seed, battery_id, index, previous, version)

    with monkeypatch.context() as patch:
        patch.setattr(engine, "evaluate_window", interrupted)
        with pytest.raises(RuntimeError):
            store.control(replay["id"], "step")
    assert len(store.state("A01")["selected"]["samples"]) == 90
    assert store.state()["replay"]["completed_windows"] == 3
    store.close()
    store = Store(database)
    try:
        store.control(replay["id"], "step")
        assert len(store.state("A01")["selected"]["samples"]) == 120
        assert store.state()["replay"]["completed_windows"] == 4
    finally:
        store.close()


def test_model_settings_remain_offline_until_configured_and_token_is_memory_only(tmp_path, monkeypatch):
    monkeypatch.delenv("BATTERY_MODEL_URL", raising=False)
    database = tmp_path / "model.db"
    with TestClient(create_app(database, auto_tick=False)) as client:
        assert not get(client, "/model")["configured"]
        assert post(client, "/model/test", {})["mode"] == "rules"
        body = {"endpoint": "https://contest-model.invalid/v1/chat/completions",
                "protocol": "chat_completions", "model": "yadea-test", "token": "demo-test-token"}
        invalid = client.put(API + "/model", json={**body, "endpoint": "http://not-https.invalid"})
        assert invalid.status_code == 422
        invalid = client.put(API + "/model", json={**body, "token": "x" * 2001})
        assert invalid.status_code == 422
        assert ("x" * 100) not in invalid.text
        response = client.put(API + "/model", json=body)
        assert response.status_code == 200
        assert "demo-test-token" not in response.text
        assert response.json()["has_token"]
        assert get(client, "/model")["has_token"]
        assert get(client, "/state")["model_available"]
    with TestClient(create_app(database, auto_tick=False)) as client:
        assert get(client, "/model")["endpoint"] == body["endpoint"]
        assert not get(client, "/model")["has_token"]
        assert not client.delete(API + "/model").json()["configured"]
    with TestClient(create_app(database, auto_tick=False)) as client:
        assert not get(client, "/model")["configured"]


def test_scenario_evaluation_lead_time_uses_first_alarm():
    metric = run_metrics("anomaly", engine.DEFAULT_SEED, engine.DEFAULT_RULE)
    assert metric["mean_lead_seconds"] == 75
    assert metric["mean_delay_seconds"] == 90
