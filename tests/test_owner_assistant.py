"""Owner answers must remain attributable, read-only, and independent of uploaded observations."""
import pytest
from fastapi.testclient import TestClient

from battery_demo import owner_chat
from battery_demo.app import create_app
from battery_demo.owner_assistant import answer, reports_hazard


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


@pytest.mark.parametrize("question", [
    "我没有鼓包，只想问电池寿命", "电池没有鼓包，寿命还能用多久", "鼓包是什么意思", "什么是鼓包",
    "鼓包指的是什么", "没有冒烟，只是想问续航", "电池未见漏液", "电池不烫", "电池摸着不烫",
    "电池没有焦糊味", "鼓包倒是没有", "没有鼓包，没有漏液，也没有异味",
])
def test_denied_or_asked_hazards_are_not_reported(question):
    """A denial or a question about the word itself must not demand that the owner stop using the battery."""
    assert not reports_hazard(question)
    reply = answer(snapshot(), question)
    assert reply["warning"] == "" and "emergency_steps" not in reply
    chat = owner_chat.consult(snapshot(), question)
    assert chat["reason"] != "safety" and chat["warning"] == ""
    assert chat["feedback_draft"]["urgency"] == "一般咨询"


@pytest.mark.parametrize("question", [
    "电池有焦糊味", "电池很烫", "电池发烫", "电池摸着烫", "电池漏液", "电池有异响", "电池开裂",
    "电池不冒烟但是很烫", "电池没有鼓包但是有焦糊味", "我不确定有没有鼓包", "不是没有鼓包", "不停的冒烟",
])
def test_reported_hazards_keep_the_emergency_warning(question):
    assert reports_hazard(question)
    reply = answer(snapshot(), question)
    assert "远离" in reply["warning"] and "emergency_steps" in reply
    chat = owner_chat.consult(snapshot(), question)
    assert chat["reason"] == "safety"
    assert chat["feedback_draft"]["urgency"] == "涉及安全，请尽快处理"
