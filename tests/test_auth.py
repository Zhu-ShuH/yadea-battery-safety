"""Exercise the dual-entry authentication and authorization (owner / staff)."""

import pytest
from fastapi.testclient import TestClient

from battery_demo.app import create_app

APP = "/api/app"
CONSOLE = "/api/console"


def login(client, username, password):
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["token"]


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_login_and_session_validation(tmp_path, monkeypatch):
    monkeypatch.delenv("BATTERY_MODEL_URL", raising=False)
    with TestClient(create_app(tmp_path / "auth.db", auto_tick=False)) as client:
        # 错误密码 -> 401
        assert client.post("/api/auth/login",
                           json={"username": "owner01", "password": "wrong"}).status_code == 401
        # 不存在的用户 -> 401
        assert client.post("/api/auth/login",
                           json={"username": "nobody", "password": "x"}).status_code == 401

        token = login(client, "owner01", "yadea-owner-01")

        # 无会话访问车主端 -> 401
        assert client.get(APP + "/summary").status_code == 401
        # 无效 token -> 401
        assert client.get(APP + "/summary", headers=auth("bad-token")).status_code == 401

        # 登出后会话失效 -> 401
        assert client.post("/api/auth/logout", headers=auth(token)).json()["ok"]
        assert client.get(APP + "/summary", headers=auth(token)).status_code == 401


def test_owner_device_binding_and_cross_owner_isolation(tmp_path, monkeypatch):
    monkeypatch.delenv("BATTERY_MODEL_URL", raising=False)
    with TestClient(create_app(tmp_path / "bind.db", auto_tick=False)) as client:
        owner_a = login(client, "owner01", "yadea-owner-01")
        owner_b = login(client, "owner02", "yadea-owner-02")

        # 车主甲绑定 A01
        bind = client.post(APP + "/bind", json={"battery_id": "A01"}, headers=auth(owner_a))
        assert bind.status_code == 200
        assert "A01" in bind.json()["bindings"]

        # 甲可查看本人已绑定的电池
        summary = client.get(APP + "/summary", headers=auth(owner_a))
        assert summary.status_code == 200
        ids = [b["battery_id"] for b in summary.json()["batteries"]]
        assert "A01" in ids
        assert client.get(APP + "/battery/A01", headers=auth(owner_a)).status_code == 200

        # 乙未绑定 A01 -> 跨车访问返回 404（不暴露设备是否存在）
        assert client.get(APP + "/battery/A01", headers=auth(owner_b)).status_code == 404
        assert client.get(APP + "/summary", headers=auth(owner_b)).json()["batteries"] == []

        # 绑定不存在的电池 -> 404
        assert client.post(APP + "/bind", json={"battery_id": "ZZ99"}, headers=auth(owner_a)).status_code == 404


def test_role_isolation_owner_cannot_use_console(tmp_path, monkeypatch):
    monkeypatch.delenv("BATTERY_MODEL_URL", raising=False)
    with TestClient(create_app(tmp_path / "role.db", auto_tick=False)) as client:
        owner = login(client, "owner01", "yadea-owner-01")
        staff = login(client, "staff01", "yadea-staff-01")

        # 车主用后台接口 -> 403
        assert client.get(CONSOLE + "/tickets", headers=auth(owner)).status_code == 403
        # 员工用车主接口 -> 403
        assert client.get(APP + "/summary", headers=auth(staff)).status_code == 403
        # 员工可正常访问后台工单列表
        assert client.get(CONSOLE + "/tickets", headers=auth(staff)).status_code == 200


def test_staff_closes_ticket_and_owner_sees_progress(tmp_path, monkeypatch):
    monkeypatch.delenv("BATTERY_MODEL_URL", raising=False)
    with TestClient(create_app(tmp_path / "flow.db", auto_tick=False)) as client:
        # 推进回放到出现红警并建单
        replay = client.get("/api/battery/state").json()["replay"]
        for _ in range(replay["completed_windows"], replay["total_windows"]):
            client.post(f"/api/battery/replays/{replay['id']}/control", json={"action": "step"})
        user_state = client.get("/api/battery/state?battery_id=A01").json()["selected"]
        event_id = user_state["current_event_id"]

        owner = login(client, "owner01", "yadea-owner-01")
        staff = login(client, "staff01", "yadea-staff-01")

        # 车主绑定 A01 并申请核查
        client.post(APP + "/bind", json={"battery_id": "A01"}, headers=auth(owner))
        req = client.post(APP + f"/request-review/{event_id}", headers=auth(owner))
        assert req.status_code == 200
        ticket_id = req.json()["id"]

        # 员工指派 -> 核查 -> 结案
        path = CONSOLE + f"/tickets/{ticket_id}/action"
        assert client.post(path, json={"action": "assign", "site": "north", "request_id": "a1"},
                           headers=auth(staff)).status_code == 200
        assert client.post(path, json={"action": "review", "request_id": "a2", "outcome": "confirmed",
                                       "evidence": "网点检测", "measure": "复测记录"},
                           headers=auth(staff)).status_code == 200
        assert client.post(path, json={"action": "close", "request_id": "a3"},
                           headers=auth(staff)).status_code == 200

        # 车主刷新看到工单已结案
        battery = client.get(APP + "/battery/A01", headers=auth(owner)).json()
        assert battery["ticket_status"] == "closed"


def test_retry_after_interruption_does_not_duplicate_ticket(tmp_path, monkeypatch):
    """验收点：断网重试不重复建单——同一事件重复申请核查返回同一工单号。"""
    monkeypatch.delenv("BATTERY_MODEL_URL", raising=False)
    with TestClient(create_app(tmp_path / "retry.db", auto_tick=False)) as client:
        replay = client.get("/api/battery/state").json()["replay"]
        for _ in range(replay["completed_windows"], replay["total_windows"]):
            client.post(f"/api/battery/replays/{replay['id']}/control", json={"action": "step"})
        event_id = client.get("/api/battery/state?battery_id=A01").json()["selected"]["current_event_id"]

        owner = login(client, "owner01", "yadea-owner-01")
        client.post(APP + "/bind", json={"battery_id": "A01"}, headers=auth(owner))

        # 模拟网络中断后客户端多次重试同一申请，必须始终返回同一工单号
        first = client.post(APP + f"/request-review/{event_id}", headers=auth(owner)).json()["id"]
        for _ in range(3):
            assert client.post(APP + f"/request-review/{event_id}", headers=auth(owner)).json()["id"] == first
        # 全库该事件仅一张工单
        tickets = client.get(CONSOLE + "/tickets", headers=auth(login(client, "staff01", "yadea-staff-01"))).json()["tickets"]
        assert sum(1 for t in tickets if t["event_id"] == event_id) == 1
