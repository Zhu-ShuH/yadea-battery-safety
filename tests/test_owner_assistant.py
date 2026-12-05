"""Owner answers must remain attributable, read-only, and independent of uploaded observations."""
import pytest
from fastapi.testclient import TestClient

from battery_demo.app import create_app
from battery_demo.owner_assistant import answer


def snapshot(severity="normal", quality="valid"):
    return {"batteries": [{"battery_id": "A01", "severity": severity, "data_status": quality,
                           "telemetry": {"temperature": 28.5, "time": "2026-01-01T00:00:00Z"}}], "tickets": []}


def test_emergency_first_and_missing_data():
    reply = answer(snapshot("red", "insufficient"), "怎么看充电风险")
    assert "红警" in reply["warning"] and "未知" in reply["answer"]
    mixed = answer(snapshot(), "电池冒烟，问一下续航")
    assert "远离" in mixed["warning"] and "补拍" in mixed["warning"]
    assert "暂无当前行程" in mixed["answer"]


@pytest.mark.parametrize(("question", "expected"), [
    ("为什么提醒", "未见规则提醒"), ("能用多久，电池寿命呢", "六次"),
    ("维修到哪了", "暂无工单"), ("报销额度", "资料不足")])
def test_local_templates(question, expected):
    reply = answer(snapshot(), question)
    assert expected in reply["answer"] and reply["source"] and reply["battery_id"] == "A01"


def test_assistant_authorization_and_no_implicit_submission(tmp_path, monkeypatch):
    monkeypatch.setenv("BATTERY_PASSWORD_LOGIN", "1")
    monkeypatch.setenv("BATTERY_ACCOUNT_DIR", str(tmp_path / "login"))
    with TestClient(create_app(tmp_path / "demo.db", auto_tick=False)) as client:
        passwords = dict(row.split() for row in (tmp_path / "login" / "首次登录.txt").read_text("utf8").splitlines())
        assert client.post("/api/login/owner", json={"username": "owner-a", "password": passwords["owner-a"]}).is_success
        url = "/api/owner/batteries/{}/assistant"
        before = client.get("/api/owner/overview").json()
        reply = client.post(url.format("A01"), json={"question": "帮我预约网点"}).json()
        assert {"source", "answer", "action"} <= reply.keys()
        assert "score" not in reply and "evidence" not in reply
        assert client.post(url.format("B01"), json={"question": "安全吗"}).status_code == 404
        assert client.post(url.format("A01"), json={"question": "   "}).status_code == 422
        assert client.get("/api/owner/overview").json() == before
