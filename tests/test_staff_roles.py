"""Verify the employee workspaces and the owner-to-service-station handoff."""

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from battery_demo.app import create_app
from battery_demo.store import Store


API = "/api/battery"
OWNER = "/api/owner"
ACCOUNTS = {
    "analyst": {"role": "analysis"},
    "dispatch": {"role": "service"},
    "north": {"role": "service", "site": "north"},
    "east": {"role": "service", "site": "east"},
    "quality": {"role": "quality"},
    "engineer": {"role": "engineering"},
}


def auth(account):
    return {"Authorization": f"Bearer test-{account}"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    for key in ("BATTERY_STAFF_TOKEN", "BATTERY_ANALYST_TOKEN", "BATTERY_MODEL_URL"):
        monkeypatch.delenv(key, raising=False)
    accounts = [{"token": f"test-{name}", **info} for name, info in ACCOUNTS.items()]
    monkeypatch.setenv("BATTERY_STAFF_ACCOUNTS", json.dumps(accounts))
    monkeypatch.setenv("BATTERY_OWNER_BINDINGS", json.dumps([
        {"token": "test-owner-a", "batteries": ["A01"]},
        {"token": "test-owner-b", "batteries": ["B01"]},
    ]))
    with TestClient(create_app(tmp_path / "roles.db", auto_tick=False)) as app:
        yield app


def get_json(client, path, account, **params):
    response = client.get(path, params=params, headers=auth(account))
    assert response.status_code == 200, response.text
    return response.json()


def post(client, path, account, data, status=200):
    response = client.post(path, headers=auth(account), json=data)
    assert response.status_code == status, response.text
    return response.json()


@pytest.mark.parametrize("close_first", [False, True])
def test_risk_upgrade_requires_current_review_and_retains_yellow_review(client, close_first):
    run = get_json(client, API + "/state", "dispatch")["replay"]["id"]
    step = API + f"/replays/{run}/control"
    for _ in range(2):
        post(client, step, "dispatch", {"action": "step"})
    pack = get_json(client, OWNER + "/overview", "owner-a")["batteries"][0]
    event = pack["event_id"]
    case = post(client, API + f"/events/{event}/request", "analyst", {"note": "请对照第5窗"})
    path = API + f"/tickets/{case['id']}/action"
    post(client, path, "dispatch", {"action": "assign", "request_id": "assign", "site": "north"})
    review = {"action": "review", "request_id": "yellow-opinion", "expected_revision": 1,
              "outcome": "not_found", "evidence": "内部黄警意见", "measure": "复测充电", "public_summary": "首次核查结束"}
    post(client, path, "north", review)
    if close_first:
        post(client, path, "north", {"action": "close", "expected_revision": 1, "request_id": "closed-first"})
    post(client, step, "dispatch", {"action": "step"})
    current = get_json(client, OWNER + f"/tickets/{case['id']}", "owner-a")
    assert current["status"] == ("pending" if close_first else "assigned")
    assert current["review_required"] and current["risk_revision"] == 2 and not current["public_summary"]
    post(client, path, "dispatch", {"action": "close", "expected_revision": 1, "request_id": "stale"}, 409)
    if close_first:
        post(client, path, "dispatch", {"action": "assign", "request_id": "new-assignment", "site": "north"})
    post(client, path, "north", {**review, "request_id": "stale-red-review"}, 409)
    post(client, path, "north", {**review, "request_id": "red-review", "outcome": "confirmed", "expected_revision": 2})
    post(client, path, "north", {"action": "close", "request_id": "stale"}, 409)
    closed = post(client, path, "north", {"action": "close", "request_id": "close-red", "expected_revision": 2})
    assert [(r["revision"], r["trigger_window"]) for r in closed["review_history"]] == [(1, 4), (2, 5)]
    handoff = get_json(client, API + "/state", "analyst")["handoffs"]["tickets"][0]
    assert handoff["id"] == case["id"] and handoff["outcome"] == "confirmed" and handoff["window_index"] == 4
    assert "内部黄警意见" not in json.dumps(handoff, ensure_ascii=False)
    assert "内部黄警意见" not in json.dumps(get_json(client, OWNER + f"/tickets/{case['id']}", "owner-a"), ensure_ascii=False)


def test_urgent_feedback_merge_and_owner_retry_do_not_create_alert(client):
    url = OWNER + "/batteries/B01/feedback"
    before = get_json(client, API + "/quality", "quality")
    body = {"category": "电池异常", "urgency": "涉及安全，请尽快处理", "description": "现场反馈" * 60 + "尾部重要信息",
            "contact": "13800138000", "request_id": "report-one"}
    f1 = post(client, url, "owner-b", body, 201)["id"]
    f2 = post(client, url, "owner-b", {**body, "request_id": "report-two"}, 201)["id"]
    case = post(client, API + f"/feedback/{f1}/escalate", "dispatch", {}, 201)
    tid = case["id"]
    second = API + f"/feedback/{f2}/escalate"
    post(client, second, "dispatch", {"ticket_id": tid}, 201)
    assert post(client, second, "dispatch", {"ticket_id": tid}, 201)["id"] == tid
    path = API + "/tickets/" + tid + "/action"
    post(client, path, "dispatch", {"action": "assign", "site": "north", "request_id": "dispatch"})
    supplement = {"action": "followup", "body": "稍后发现新现象，请联系 13800138000", "request_id": "add-1"}
    url2 = OWNER + f"/feedback/{f2}/action"
    post(client, url2, "owner-b", supplement)
    assert len(post(client, url2, "owner-b", supplement)["messages"]) == 1
    post(client, url2, "owner-b", {**supplement, "body": "不同内容"}, 409)
    post(client, path, "dispatch", {"action": "reassign", "site": "east", "request_id": "change"})
    assert not get_json(client, API + "/tickets", "north", scope="all")["tickets"]
    case = get_json(client, API + "/tickets", "east", scope="all")["tickets"][0]
    assert case["rule_severity"] is case["event_id"] is None and case["owner_urgency"] == body["urgency"]
    assert len(case["feedback_materials"]) == 2 and "尾部重要信息" in case["feedback_materials"][0]["description"]
    assert len(case["feedback_materials"][1]["messages"]) == 1
    assert "13800138000" not in json.dumps(case, ensure_ascii=False)
    assert sum(h["action"] == "link_feedback" for h in case["history"]) == 2
    post(client, path, "east", {"action": "review", "request_id": "review", "outcome": "confirmed",
                                "evidence": "网点证据", "measure": "专业核查"})
    post(client, path, "east", {"action": "close", "request_id": "done"})
    fb = get_json(client, OWNER + "/overview", "owner-b")["batteries"][0]["feedback"]
    assert {f["ticket_id"] for f in fb} == {tid} and {f["status"] for f in fb} == {"resolved"}
    post(client, url, "owner-b", {**body, "related_ticket_id": tid, "request_id": "recur"}, 201)
    post(client, OWNER + "/batteries/A01/feedback", "owner-a", {**body, "related_ticket_id": tid}, 404)
    after = get_json(client, API + "/quality", "quality")
    assert before["batches"] == after["batches"]


def test_legacy_ticket_history_foreign_key_survives_migration(tmp_path):
    path = tmp_path / "legacy.db"
    initial = Store(path)
    run = initial._latest()["id"]
    initial.control(run, "step")
    initial.control(run, "step")
    event = initial.owner_overview(["A01"])["batteries"][0]["event_id"]
    ticket = initial.owner_request(["A01"], event)["id"]
    initial.close()
    # Recreate the original strict-event ticket table with its populated history.
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA legacy_alter_table=ON")
        db.execute("ALTER TABLE tickets RENAME TO recent")
        db.execute("""CREATE TABLE tickets(id TEXT PRIMARY KEY,event_id TEXT NOT NULL UNIQUE,status TEXT NOT NULL,
                    site TEXT,outcome TEXT,evidence TEXT,measure TEXT,created_at TEXT NOT NULL)""")
        db.execute("INSERT INTO tickets SELECT id,event_id,status,site,outcome,evidence,measure,created_at FROM recent")
        db.execute("DROP TABLE recent")
    migrated = Store(path)
    try:
        assert not migrated.db.execute("PRAGMA foreign_key_check").fetchall()
        result = migrated.ticket_action(ticket, {"action": "assign", "request_id": "after-migration", "site": "north"})
        assert result["risk_revision"] == 1 and [r["action"] for r in result["history"]] == ["create", "assign"]
    finally:
        migrated.close()


def test_session_names_only_the_authenticated_workspace(client):
    session = API + "/session"
    assert client.get(session).status_code == 401
    assert client.get(session, headers=auth("owner-a")).status_code == 403
    for name, account in ACCOUNTS.items():
        current = get_json(client, session, name)
        assert current["role"] == account["role"]
        assert current["views"] == [account["role"]]
        assert current["site"] == account.get("site")
        assert current["can_control_replay"] is (name == "dispatch")
        assert current["can_predict"] is (name == "analyst")
        assert current["can_configure_model"] is False


def test_legacy_demo_remains_available_only_on_its_own_database(client, monkeypatch, tmp_path):
    assert get_json(client, API + "/session", "north")["site"] == "north"
    monkeypatch.delenv("BATTERY_STAFF_ACCOUNTS")
    monkeypatch.setenv("BATTERY_STAFF_TOKEN", "test-legacy")
    with TestClient(create_app(tmp_path / "roles.db", auto_tick=False)) as previous_config:
        assert previous_config.get(API + "/tickets", headers=auth("legacy")).status_code == 503

    monkeypatch.delenv("BATTERY_STAFF_TOKEN")
    monkeypatch.delenv("BATTERY_OWNER_BINDINGS")
    with TestClient(create_app(tmp_path / "demo.db", auto_tick=False)) as single_pc:
        session = single_pc.get(API + "/session")
        assert session.status_code == 200
        assert {"user", "analysis", "service", "quality", "engineering"} == set(session.json()["views"])
        assert single_pc.get(API + "/state").json()["packs"]


def test_department_endpoints_follow_the_session(client):
    replay_id = get_json(client, API + "/state", "dispatch")["replay"]["id"]
    prediction = API + "/prediction"
    params = {"replay_id": replay_id, "battery_id": "A01"}
    forecast = get_json(client, prediction, "analyst", **params)
    assert forecast["status"] == "available"
    model_ids = [item["model_id"] for item in forecast["models"]]
    assert model_ids == ["p1-logit-v2", "p1-ols-v1", "p1-gradient-v1"]
    for name in ("dispatch", "north", "engineer", "quality", "owner-a"):
        denied = client.get(prediction, headers=auth(name), params=params)
        assert denied.status_code == 403 and "models" not in denied.json()
    overview = get_json(client, OWNER + "/overview", "owner-a")
    encoded = json.dumps(overview)
    for term in ["models", "model_id", "score", "threshold", "flagged", *model_ids]:
        assert json.dumps(term) not in encoded
    post(client, f"{API}/replays/{replay_id}/control", "analyst", {"action": "step"}, 403)

    for name in ("engineer", "quality"):
        assert "batches" in get_json(client, API + "/quality", name)
    assert "improvements" in get_json(client, API + "/improvements", "engineer")
    for name in ("north", "analyst", "dispatch"):
        assert client.get(API + "/quality", headers=auth(name)).status_code == 403
    for name in ("quality", "engineer", "analyst"):
        assert client.get(API + "/tickets", headers=auth(name)).status_code == 403


def test_quality_submits_a_batch_signal_and_engineering_records_its_result(client):
    replay = get_json(client, API + "/state", "dispatch")["replay"]
    step = f"{API}/replays/{replay['id']}/control"
    for _ in range(replay["completed_windows"], replay["total_windows"]):
        post(client, step, "dispatch", {"action": "step"})
    signal, = get_json(client, API + "/quality", "quality")["signals"]
    improvements = API + "/improvements"
    draft = {"signal_id": signal["id"], "owner": "研发工程师", "hypothesis": "复核电芯一致性",
             "action": "比较固定种子的规则回放"}
    post(client, improvements, "north", draft, 403)
    post(client, improvements, "quality", {**draft, "result": "未经研发复验"}, 403)
    assert get_json(client, improvements, "engineer")["improvements"] == []
    record = post(client, improvements, "quality", draft, 201)
    second = post(client, improvements, "quality", {**draft, "owner": "另一负责人", "hypothesis": "复核温度测点"}, 201)
    ids = [second["id"], record["id"]]
    for role in ("quality", "engineer"):
        linked, = get_json(client, API + "/quality", role)["signals"]
        assert linked["improvement_ids"] == ids
        assert linked["improvement_id"] == second["id"]
    assert [row["id"] for row in get_json(client, improvements, "engineer")["improvements"]] == ids
    detail = f"{improvements}/{record['id']}"
    assert post(client, detail + "/compare", "engineer", {})["comparison"]
    result = {"result": "已记录模拟规则复验"}
    assert client.patch(detail, headers=auth("quality"), json=result).status_code == 403
    saved = client.patch(detail, headers=auth("engineer"), json=result)
    assert saved.status_code == 200 and saved.json()["result"] == result["result"]
    assert get_json(client, improvements, "engineer")["improvements"][0]["result"] == ""


def test_owner_request_upgrades_and_only_the_assigned_station_processes_it(client):
    replay = get_json(client, API + "/state", "dispatch")["replay"]
    step = f"{API}/replays/{replay['id']}/control"
    for _ in range(replay["completed_windows"], 5):
        post(client, step, "dispatch", {"action": "step"})

    overview = OWNER + "/overview"
    yellow = get_json(client, overview, "owner-a")["batteries"][0]
    assert (yellow["battery_id"], yellow["severity"]) == ("A01", "yellow")
    request = f"{OWNER}/events/{yellow['event_id']}/request"
    ticket = post(client, request, "owner-a", {})["id"]
    # Retry the original owner action after losing its response, at the red window.
    post(client, step, "dispatch", {"action": "step"})
    red = get_json(client, overview, "owner-a")["batteries"][0]
    assert (red["severity"], red["event_id"], red["ticket_id"]) == ("red", yellow["event_id"], ticket)
    assert post(client, request, "owner-a", {})["id"] == ticket
    assert [item["id"] for item in get_json(client, overview, "owner-a")["tickets"]] == [ticket]

    queue = API + "/tickets"
    public_detail = f"{OWNER}/tickets/{ticket}"
    action = f"{API}/tickets/{ticket}/action"
    event = f"{API}/events/{red['event_id']}"
    assert any(item["id"] == ticket for item in get_json(client, queue, "dispatch", scope="all")["tickets"])
    assert get_json(client, queue, "north", scope="all")["tickets"] == []
    assert client.get(public_detail, headers=auth("owner-b")).status_code == 404
    assert client.get(event, headers=auth("north")).status_code == 404
    assert get_json(client, event, "analyst")["ticket_id"] == ticket
    assert get_json(client, event + "/explain", "analyst")["citations"]

    assign = {"action": "assign", "site": "north", "request_id": "dispatch-a01"}
    assert [s["id"] for s in get_json(client, queue, "dispatch", scope="all")["sites"]] == ["north", "east"]
    post(client, action, "dispatch", {**assign, "site": "south"}, 422)
    assert get_json(client, public_detail, "owner-a")["status"] == "pending"
    assert post(client, action, "dispatch", assign)["status"] == "assigned"
    north_queue = get_json(client, queue, "north", scope="all")
    assert [item["id"] for item in north_queue["tickets"]] == [ticket]
    assert [site["id"] for site in north_queue["sites"]] == ["north"]
    assert get_json(client, queue, "east", scope="all")["tickets"] == []
    state = get_json(client, API + "/state", "east")
    assert not state["packs"] and state["selected"] is None and not state["counts"]
    assert not state["notifications"]
    assert client.get(API + "/state", params={"battery_id": "A01"}, headers=auth("east")).status_code == 404
    evidence = get_json(client, event, "north")
    assert evidence["id"] == red["event_id"] and evidence["trigger"] and evidence["timeline"]
    assert get_json(client, event + "/explain", "north")["citations"]
    for path in (event, event + "/explain"):
        assert client.get(path, headers=auth("east")).status_code == 404

    post(client, action, "north", assign, 403)
    review = {"action": "review", "request_id": "review-a01", "outcome": "confirmed",
              "evidence": "检查模拟检测记录", "measure": "复核触发窗口"}
    post(client, action, "east", review, 404)
    assert post(client, action, "north", review)["status"] == "reviewed"
    close = {"action": "close", "request_id": "close-a01"}
    assert post(client, action, "north", close)["status"] == "closed"
    public = get_json(client, public_detail, "owner-a")
    assert public["id"] == ticket
    assert [entry["status"] for entry in public["history"]] == ["pending", "assigned", "reviewed", "closed"]
    assert review["evidence"] not in json.dumps(public, ensure_ascii=False)
def test_owner_feedback_is_idempotent_private_and_answerable_by_dispatch(client):
    url = OWNER + "/batteries/A01/feedback"
    payload = {"category":"电池异常","urgency":"一般咨询","description":"模拟充电提醒复核","request_id":"case-1"}
    item = post(client, url, "owner-a", payload, 201)
    assert post(client, url, "owner-a", payload, 201) == item
    post(client, url, "owner-b", payload, 404)
    assert client.get(API + "/feedback",headers=auth("east")).status_code == 403
    feedback, = get_json(client, API + "/feedback", "dispatch")
    assert feedback["id"] == item["id"]
    post(client, API + "/feedback/" + item["id"] + "/reply", "dispatch", {"reply":"已核对模拟记录"})
    mine = get_json(client, OWNER + "/overview", "owner-a")["batteries"][0]["feedback"]
    assert len(mine) == 1 and mine[0]["reply"] == "已核对模拟记录"
    assert get_json(client, OWNER + "/overview", "owner-b")["batteries"][0]["feedback"] == []
