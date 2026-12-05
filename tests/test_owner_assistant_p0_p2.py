"""End-to-end verification for Battery Assistant P0-P2 upgrades."""

import hashlib
import io
import json
import time

import pytest
from fastapi.testclient import TestClient

from battery_demo import owner_chat, owner_knowledge, qwen_vision
from battery_demo.app import create_app


def make_overview(severity="normal", quality="valid", *, soc=75.0, temp=28.5, outlook="below_threshold"):
    return {
        "batteries": [
            {
                "battery_id": "A01",
                "model": "DEMO-48V",
                "nickname": "通勤小白车",
                "severity": severity,
                "data_status": quality,
                "telemetry": {"soc": soc, "temperature": temp, "mode": "charge", "time": "2026-12-05T10:00:00Z"},
                "charge_outlook": {"status": outlook, "windows": []},
                "aging": {"status": "available", "soh": 90.0, "months": 14.0, "rated_ah": 12.8,
                          "cycles_per_day": 0.75, "temperature_c": 26.5, "days_band": [365, 480],
                          "history": [{"day": 180, "discharge_ah": 11.52}]},
                "charging_tips": ["近期使用频次较高：建议保持浅充浅放（电量 20%–80% 区间补电）。"],
                "rides": [],
                "feedback": [{"id": "FB-1", "category": "充电异常", "status": "replied", "reply": "已安排核查",
                              "updated_at": "2026-12-05T09:50:00Z"}],
                "unread_feedback_count": 1,
            }
        ],
        "tickets": [
            {
                "id": "WO-DEMO0001",
                "battery_id": "A01",
                "status": "assigned",
                "site_label": "城北服务站（模拟）",
                "public_outcome": "",
                "public_summary": "已安排技师复测",
                "updated_at": "2026-12-05T09:55:00Z",
            }
        ],
    }


def completion(content):
    return {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": content}}]}


def sample_png():
    image = pytest.importorskip("PIL.Image")
    im = image.new("RGB", (80, 60), "white")
    out = io.BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()


def test_p0_negation_guard_and_knowledge_number_whitelist():
    assert owner_chat.has_unsupported("可以继续充电，绝对安全")
    assert owner_chat.has_unsupported("已为你预约网点")
    assert not owner_chat.has_unsupported("当前电池异常，不可以继续充电。")
    assert not owner_chat.has_unsupported("出现鼓包时请勿继续使用，切勿自行拆解。")

    # Validated knowledge-base numbers (e.g. 20-30 分钟) should not be rejected as hallucination.
    reply = owner_chat.consult(
        make_overview(),
        "刚骑完车能马上充电吗？",
        transport=lambda *_: completion("刚骑完电池偏热，建议先停在阴凉通风处静置 20–30 分钟降温后再充电。"),
    )
    assert reply["mode"] == "local_model"
    assert "20–30 分钟" in reply["answer"]

    # Unattested vehicle readings must still be strictly blocked.
    blocked = owner_chat.consult(
        make_overview(),
        "刚骑完车能马上充电吗？",
        transport=lambda *_: completion("当前电量 98%，可以静置 20–30 分钟后充电。"),
    )
    assert blocked["mode"] == "local_rules" and blocked["reason"] == "ungrounded_value"


def test_p0_enriched_public_facts_emergency_and_feedback_draft():
    facts = owner_chat.public_facts(make_overview(outlook="review_suggested"))
    assert facts["车辆昵称"] == "通勤小白车"
    assert facts["当前工况"] == "充电中"
    assert "提前复核提醒线" in facts["未来120秒充电风险提示"]
    assert facts["承办服务站"] == "城北服务站（模拟）"
    assert facts["网点公开说明"] == "已安排技师复测"
    assert facts["最近问题反馈"]["未读回复数"] == 1
    assert facts["本车充电养护建议"]
    assert "车型型号" not in facts

    # Insufficient telemetry must remain strictly unknown.
    missing = owner_chat.public_facts(make_overview("yellow", "insufficient"))
    assert "本窗最高温度" not in missing and "当前遥测电量" not in missing

    # Hazard triggers structured 1-2-3 emergency steps and high-urgency feedback draft.
    hazard = owner_chat.consult(make_overview(), "充电器接口冒烟发烫了")
    assert hazard["reason"] == "safety"
    assert len(hazard["emergency_steps"]) == 3
    assert hazard["feedback_draft"]["urgency"] == "涉及安全，请尽快处理"
    assert hazard["feedback_draft"]["category"] == "充电异常"


def test_p0_no_engineering_error_banner_when_cloud_unconfigured():
    reply = owner_chat.consult(make_overview(), "平时怎么充电更安全？", cloud_only=True)
    assert "千问尚未连接" not in reply["answer"]
    assert reply["reason"] == "knowledge_base"
    assert any(c["type"] == "knowledge" for c in reply.get("cards", []))


def test_p1_qwen_vision_extended_schema_and_merge_confirm(tmp_path, monkeypatch):
    raw = json.dumps({
        "choices": [{
            "finish_reason": "stop",
            "message": {
                "content": json.dumps({
                    "readings": [
                        {"kind": "model", "value": "YD-4820", "unit": ""},
                        {"kind": "input_voltage", "value": "100-240", "unit": "V"},
                        {"kind": "input_frequency", "value": "50", "unit": "Hz"},
                        {"kind": "output_voltage", "value": "54.6", "unit": "V"},
                        {"kind": "output_current", "value": "2.5", "unit": "A"},
                        {"kind": "fault_code", "value": "E03", "unit": ""},
                    ]
                })
            }
        }]
    }).encode("utf-8")
    parsed = qwen_vision.parse_readings(raw)
    assert {r["label"]: (r["value"], r["unit"]) for r in parsed} == {
        "型号": ("YD-4820", ""),
        "输入电压": ("100-240", "V"),
        "输入频率": ("50", "Hz"),
        "输出电压": ("54.6", "V"),
        "输出电流": ("2.5", "A"),
        "显示故障码": ("E03", ""),
    }

    # Verify vision fields merge into attachment metadata and can be confirmed into feedback.
    monkeypatch.delenv("BATTERY_PASSWORD_LOGIN", raising=False)
    monkeypatch.setenv("BATTERY_OWNER_BINDINGS", json.dumps([{"token": "owner-a", "batteries": ["A01"]}]))
    monkeypatch.setenv("BATTERY_STAFF_ACCOUNTS", json.dumps([{"role": "service", "token": "dispatch"}]))
    monkeypatch.setenv("BATTERY_OCR_DISABLED", "1")
    with TestClient(create_app(tmp_path / "vision.db", auto_tick=False)) as client:
        headers = {"Authorization": "Bearer owner-a"}
        up = client.post(
            "/api/owner/batteries/A01/attachments?request_id=vis1",
            headers={**headers, "Content-Type": "image/png"},
            content=sample_png(),
        )
        assert up.status_code == 202
        aid = up.json()["id"]
        # Wait for OCR worker to finish (disabled -> failed)
        for _ in range(100):
            st = client.get(f"/api/owner/attachments/{aid}", headers=headers).json()
            if st["status"] not in ("queued", "processing"):
                break
            time.sleep(0.02)
        store = client.app.state.store
        with store.lock, store.db:
            store.db.execute(
                "INSERT INTO attachment_vision VALUES(?,?,?)",
                (aid, "qwen3-vl-plus", json.dumps(parsed, ensure_ascii=False)),
            )
        merged = client.get(f"/api/owner/attachments/{aid}", headers=headers).json()
        keys = {f["key"] for f in merged["fields"]}
        assert {"model", "input_voltage", "output_voltage", "output_current", "fault_code"} <= keys
        # Owner edits a vision-read field and confirms version 1.
        conf = client.post(
            f"/api/owner/attachments/{aid}/confirm",
            headers=headers,
            json={"request_id": "conf1", "fields": {"output_voltage": "54.8"}},
        )
        assert conf.status_code == 200
        assert conf.json()["confirmed_version"] == 1
        assert any(f["key"] == "output_voltage" and f["value"] == "54.8" and f["corrected"] for f in conf.json()["fields"])
        # Attach confirmed vision photo to feedback.
        fb = client.post(
            "/api/owner/batteries/A01/feedback",
            headers=headers,
            json={
                "category": "充电异常",
                "urgency": "希望尽快回复",
                "description": "请核对充电器铭牌电压",
                "request_id": "fb-vis1",
                "attachments": [{"id": aid, "version": 1}],
            },
        )
        assert fb.status_code == 201


def test_p2_nameplate_compatibility_and_destination_range():
    battery_photo = {"核对状态": "待车主核对", "图片字段": ["额定电压 48V", "额定容量 20Ah"]}
    mismatch_charger = {"核对状态": "待车主核对", "图片字段": ["输出电压 67.2V", "输出电流 3.0A"]}
    aligned_charger = {"核对状态": "待车主核对", "图片字段": ["输出电压 54.6V", "输出电流 2.5A"]}

    bad = owner_chat.consult(make_overview(), "这两张铭牌配不配？", photos=[battery_photo, mismatch_charger])
    assert bad["cards"][0]["type"] == "compatibility"
    assert bad["cards"][0]["status"] == "mismatch_warning"
    assert "切勿混用" in bad["cards"][0]["title"] or "请勿混用" in bad["answer"]

    ok = owner_chat.consult(make_overview(), "这两张铭牌配不配？", photos=[battery_photo, aligned_charger])
    assert ok["cards"][0]["type"] == "compatibility"
    assert ok["cards"][0]["status"] == "nominal_aligned"
    assert "不替代正式配件兼容性认证" in ok["cards"][0]["note"]

    # Destination round-trip range quick estimate.
    rng = owner_chat.consult(make_overview(soc=75.0), "去 10 公里外接娃能跑个来回吗？")
    assert rng["cards"][0]["type"] == "range"
    assert rng["cards"][0]["round_trip"] is True and rng["cards"][0]["target_km"] == 20.0
    assert rng["cards"][0]["verdict"] in ("reachable", "tight", "insufficient")

    # Fault code lookup and unknown fault code honesty.
    fc = owner_chat.consult(make_overview(), "仪表盘显示故障码 E03 是什么意思？")
    assert "过温" in fc["answer"] and any(c["type"] == "knowledge" for c in fc["cards"])
    unknown_fc = owner_chat.consult(make_overview(), "仪表盘报错代码 E99 是啥意思？")
    assert "未收录" in unknown_fc["answer"] or "联系" in unknown_fc["answer"]


def test_p1_p2_chat_persistence_stream_sites_nicknames_and_demo_guide(tmp_path, monkeypatch):
    monkeypatch.delenv("BATTERY_PASSWORD_LOGIN", raising=False)
    monkeypatch.setenv("BATTERY_OWNER_BINDINGS", json.dumps([
        {"token": "owner-a", "batteries": ["A01"]},
        {"token": "owner-b", "batteries": ["B01"]},
    ]))
    monkeypatch.setenv("BATTERY_STAFF_ACCOUNTS", json.dumps([{"role": "service", "token": "dispatch"}]))
    monkeypatch.setenv("BATTERY_DEMO_GUIDE", "0")

    with TestClient(create_app(tmp_path / "full.db", auto_tick=False)) as client:
        ha = {"Authorization": "Bearer owner-a"}
        hb = {"Authorization": "Bearer owner-b"}

        # Demo guide flag is hidden by default.
        owner_html = client.get("/owner").text
        assert 'data-demo-guide="1"' not in owner_html

        # Vehicle nickname set, read via overview, and cross-account isolation.
        assert client.put("/api/owner/batteries/B01/nickname", headers=ha, json={"nickname": "偷改"}).status_code == 404
        nick = client.put("/api/owner/batteries/A01/nickname", headers=ha, json={"nickname": "外卖小蓝车"})
        assert nick.status_code == 200 and nick.json()["nickname"] == "外卖小蓝车"
        ov_a = client.get("/api/owner/overview", headers=ha).json()
        assert ov_a["batteries"][0]["nickname"] == "外卖小蓝车"
        ov_b = client.get("/api/owner/overview", headers=hb).json()
        assert "nickname" not in ov_b["batteries"][0]

        # Authorized service sites endpoint and chat query card.
        sites = client.get("/api/owner/sites", headers=ha)
        assert sites.status_code == 200 and len(sites.json()["sites"]) == 3
        site_ans = client.post("/api/owner/batteries/A01/assistant", headers=ha,
                               json={"question": "附近哪家服务站空闲？", "persist": True}).json()
        assert any(c["type"] == "sites" for c in site_ans.get("cards", []))

        # Chat history persisted for owner-a/A01 only, isolated from owner-b and clearable.
        hist = client.get("/api/owner/batteries/A01/chat-history", headers=ha).json()
        assert len(hist["messages"]) == 2
        assert hist["messages"][0]["role"] == "user" and hist["messages"][1]["role"] == "assistant"
        assert client.get("/api/owner/batteries/A01/chat-history", headers=hb).status_code == 404
        assert client.delete("/api/owner/batteries/A01/chat-history", headers=ha).json()["cleared"] is True
        assert client.get("/api/owner/batteries/A01/chat-history", headers=ha).json()["messages"] == []

        # SSE streaming endpoint returns status -> delta -> done and supports persistence.
        assert client.post("/api/owner/batteries/B01/assistant/stream", headers=ha, json={"question": "状态"}).status_code == 404
        with client.stream("POST", "/api/owner/batteries/A01/assistant/stream", headers=ha,
                           json={"question": "冬天为什么掉电这么快？", "persist": True}) as resp:
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers["content-type"]
            body_text = "".join(resp.iter_text())
        assert "event: status" in body_text
        assert "event: delta" in body_text
        assert "event: done" in body_text
        assert len(client.get("/api/owner/batteries/A01/chat-history", headers=ha).json()["messages"]) == 2

    # Demo guide flag appears when enabled.
    monkeypatch.setenv("BATTERY_DEMO_GUIDE", "1")
    with TestClient(create_app(tmp_path / "guide.db", auto_tick=False)) as client:
        assert 'data-demo-guide="1"' in client.get("/owner").text
