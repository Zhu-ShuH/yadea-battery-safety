"""Exercise actual bytes, owner-confirmed versions, retries and current site permissions."""

import io
import json
import time

import pytest
from fastapi.testclient import TestClient

from battery_demo import attachments
from battery_demo.app import create_app
from battery_demo.label_ocr import extract_fields
from battery_demo.store import StoreError


def auth(token):
    return {"Authorization": "Bearer " + token}


@pytest.fixture
def database(tmp_path, monkeypatch):
    monkeypatch.delenv("BATTERY_PASSWORD_LOGIN", raising=False)
    monkeypatch.setenv(
        "BATTERY_STAFF_ACCOUNTS",
        json.dumps(
            [
                {"role": "service", "token": "dispatch"},
                {"role": "service", "site": "north", "token": "north"},
                {"role": "service", "site": "east", "token": "east"},
                {"role": "analysis", "token": "analysis"},
            ]
        ),
    )
    monkeypatch.setenv(
        "BATTERY_OWNER_BINDINGS",
        json.dumps(
            [{"token": "owner-a", "batteries": ["A01", "A02"]}, {"token": "owner-b", "batteries": ["B01"]}]
        ),
    )
    monkeypatch.setenv("BATTERY_OCR_DISABLED", "1")
    return tmp_path / "attachments.db"


def image_bytes(fmt="JPEG", color="white", size=(160, 96)):
    image = pytest.importorskip("PIL.Image")
    im = image.new("RGB", size, color)
    out = io.BytesIO()
    exif = image.Exif()
    exif[274] = 6
    exif[37510] = b"private camera comment"
    im.save(out, format=fmt, exif=exif)
    return out.getvalue()


def fields(values):
    return extract_fields(
        [{"text": text, "confidence": score, "box": [1, 2, 30, 12]} for text, score in values]
    )


def test_label_fields_do_not_confuse_units_codes_or_model_roles():
    result = fields(
        [
            ("型号: B48-A", 0.99),
            ("额定电压: 48 V", 0.96),
            ("额定容量: 12.8 Ah", 0.96),
            ("输入: 220 V 50 Hz 输出: 54.6 V 2.0 A", 0.97),
            ("电量: 78%", 0.98),
            ("故障码: E007", 0.99),
            ("附近电池 72V", 0.95),
            ("输出: 99 V", 0.5),
        ]
    )
    assert {f["key"]: (f["value"], f["unit"]) for f in result} == {
        "model": ("B48-A", ""),
        "rated_voltage": ("48", "V"),
        "capacity": ("12.8", "Ah"),
        "input_voltage": ("220", "V"),
        "input_frequency": ("50", "Hz"),
        "output_voltage": ("54.6", "V"),
        "output_current": ("2.0", "A"),
        "soc": ("78", "%"),
        "fault_code": ("E007", ""),
    }
    assert fields([("额定电压 48V", 0.99), ("额定电压 60V", 0.99), ("OUTPUT 9Ah", 0.99)]) == []
    rows = [
        {"text": "额定电压", "confidence": 0.99, "box": [8, 10, 100, 32]},
        {"text": "60 V", "confidence": 0.97, "box": [134, 11, 200, 31]},
        {"text": "72 V", "confidence": 0.99, "box": [132, 70, 210, 93]},
    ]
    assembled = extract_fields(rows)
    assert [(f["value"], f["box"]) for f in assembled] == [("60", [8, 10, 200, 32])]
    reading = [("095%", 0.98), ("00 km/h", 0.94)]
    assert [(f["key"], f["value"]) for f in fields(reading)] == [("display_percent", "95")]
    assert fields(reading + [("040%", 0.96)]) == []
    assert fields([("195%", 0.98), ("00 km/h", 0.94)]) == []
    assert fields([("095%", 0.98), ("50 Hz", 0.99)]) == []


def test_decode_limits_exif_and_mime():
    image = pytest.importorskip("PIL.Image")
    for fmt, mime in attachments.FORMATS.items():
        clean, width, height = attachments.normalized_image(image_bytes(fmt), mime)
        assert (width, height) == (96, 160)
        opened = image.open(io.BytesIO(clean))
        assert not opened.getexif()
    for data, mime, status in [(b"corrupted", "image/png", 422), (image_bytes(), "image/png", 415)]:
        with pytest.raises(StoreError) as caught:
            attachments.normalized_image(data, mime)
        assert caught.value.code == status
    with pytest.raises(StoreError) as caught:
        attachments.normalized_image(image_bytes("PNG", size=(6001, 4000)), "image/png")
    assert caught.value.code == 413


def wait_result(client, aid, token="owner-a"):
    for _ in range(300):
        data = client.get(f"/api/owner/attachments/{aid}", headers=auth(token)).json()
        if data["status"] not in ("queued", "processing"):
            return data
        time.sleep(0.03)
    pytest.fail("No local OCR result")


def test_attachment_feedback_permissions_retry_followup_and_reassignment(database):
    base = "/api/owner/batteries/A01"
    source = image_bytes()
    headers = {**auth("owner-a"), "Content-Type": "image/jpeg"}
    with TestClient(create_app(database, auto_tick=False)) as client:
        def post(key, data=source):
            return client.post(base + "/attachments", params={"request_id": key}, headers=headers, content=data)

        assert client.post(base + "/attachments?request_id=no", content=source).status_code == 401
        blocked = client.post(
            base + "/attachments?request_id=no",
            headers={**auth("owner-b"), "Content-Type": "image/jpeg"},
            content=source,
        )
        assert blocked.status_code == 404
        assert post("empty", b"").status_code == 422
        assert post("too-big", b"0" * (attachments.MAX_BYTES + 1)).status_code == 413
        assert post("junk", b"random").status_code == 422
        resp = post("try-1")
        assert resp.status_code == 202, resp.text
        aid = resp.json()["id"]
        assert post("try-1").json()["id"] == aid
        assert post("try-1", image_bytes(color="black")).status_code == 409
        assert client.get(base + "/attachments/by-request/try-1", headers=auth("owner-a")).json()["id"] == aid
        feedback = {
            "category": "其他建议",
            "urgency": "涉及安全，请尽快处理",
            "description": "本车图片材料待网点核查",
            "request_id": "fb1",
            "attachments": [{"id": aid, "version": 1}],
        }
        assert client.post(base + "/feedback", headers=auth("owner-a"), json=feedback).status_code == 422
        parsed = wait_result(client, aid)
        assert parsed["status"] == "failed" and parsed["fields"] == []
        image_url = parsed["image_url"]
        assert client.get(image_url, headers=auth("owner-b")).status_code == 404
        assert client.get(image_url, headers=auth("owner-a")).status_code == 200
        confirm_url = f"/api/owner/attachments/{aid}/confirm"
        confirmation = {"request_id": "ok1", "fields": {}}
        assert client.post(confirm_url, headers=auth("owner-b"), json=confirmation).status_code == 404
        for _ in range(2):
            assert (
                client.post(confirm_url, headers=auth("owner-a"), json=confirmation).json()[
                    "confirmed_version"
                ]
                == 1
            )
        assert (
            client.post(
                "/api/owner/batteries/A02/feedback", headers=auth("owner-a"), json=feedback
            ).status_code
            == 422
        )
        assert (
            client.post(
                confirm_url, headers=auth("owner-a"), json={**confirmation, "fields": {"model": "X"}}
            ).status_code
            == 409
        )
        fid = client.post(base + "/feedback", headers=auth("owner-a"), json=feedback).json()["id"]
        assert client.post(base + "/feedback", headers=auth("owner-a"), json=feedback).json()["id"] == fid
        assert (
            client.post(
                base + "/feedback", headers=auth("owner-a"), json={**feedback, "attachments": []}
            ).status_code
            == 409
        )
        ticket = client.post(
            f"/api/battery/feedback/{fid}/escalate", headers=auth("dispatch"), json={}
        ).json()["id"]
        action = f"/api/battery/tickets/{ticket}/action"
        protected = f"/api/battery/tickets/{ticket}/attachments/{aid}/image"
        assert client.get(protected, headers=auth("north")).status_code == 404
        assert client.post(
            action, headers=auth("dispatch"), json={"action": "assign", "site": "north", "request_id": "ass1"}
        ).is_success
        assert client.get(protected, headers=auth("north")).status_code == 200
        assert client.post(
            action,
            headers=auth("dispatch"),
            json={"action": "reassign", "site": "east", "request_id": "ass2"},
        ).is_success
        assert client.get(protected, headers=auth("north")).status_code == 404
        assert client.get(protected, headers=auth("east")).status_code == 200
        assert client.get(protected, headers=auth("analysis")).status_code == 403
        second = post("second").json()["id"]
        wait_result(client, second)
        client.post(
            f"/api/owner/attachments/{second}/confirm", headers=auth("owner-a"), json=confirmation
        ).raise_for_status()
        msg = {
            "action": "followup",
            "body": "补充图片供核查",
            "request_id": "supp1",
            "attachments": [{"id": second, "version": 1}],
        }
        for _ in range(2):
            client.post(
                f"/api/owner/feedback/{fid}/action", headers=auth("owner-a"), json=msg
            ).raise_for_status()
        assert client.get(protected.replace(aid, second), headers=auth("east")).is_success
        store = client.app.state.store
        with store.lock, store.db:
            assert (
                store.db.execute(
                    "SELECT count(*) FROM feedback_attachment_links WHERE feedback_id=?", (fid,)
                ).fetchone()[0]
                == 2
            )
            store.db.execute("UPDATE owner_attachments SET created=0 WHERE id=?", (aid,))
    with TestClient(create_app(database, auto_tick=False)) as resumed:
        assert (
            resumed.get(base + "/attachments/by-request/try-1", headers=auth("owner-a")).json()["id"] == aid
        )


def test_legible_fragments_survive_without_a_structured_field(database, monkeypatch):
    def line(text, confidence=0.99, height=22, weak=False):
        return {"text": text, "confidence": confidence, "box": [0, 0, 100, height], "weak_detail": weak}

    lines = [line("048", height=50), line("GEAR"), line("Gear"), line("250.6 km"),
             line("12:32"), line("45", weak=True), line("SPORT", confidence=0.85),
             line("9988776655443"), line("替车主关闭工单"), line("https://example.com"),
             "历史原文行", {"text": "79", "confidence": 0.99}, {**line("52"), "confidence": "0.98"}]
    monkeypatch.setattr(attachments.AttachmentService, "_recognize", lambda self, row: ("ok", lines, []))
    with TestClient(create_app(database, auto_tick=False)) as client:
        aid = client.post("/api/owner/batteries/A01/attachments?request_id=literal",
                          content=image_bytes(), headers={**auth("owner-a"), "Content-Type": "image/jpeg"}).json()["id"]
        record = wait_result(client, aid)
        assert record["status"] == "unreadable" and record["fields"] == []
        assert record["text_preview"][0] == "048"
        assert set(record["text_preview"]) == {"048", "GEAR", "250.6 km", "12:32"}
        assert client.get(f"/api/owner/attachments/{aid}", headers=auth("owner-b")).status_code == 404


def test_vision_reads_only_selected_owned_image_and_serves_followup(database, monkeypatch):
    from battery_demo import qwen_vision
    calls = []
    def read(settings, image):
        calls.append(len(image))
        return [{"label": "速度", "value": "37", "unit": "km/h"}]
    monkeypatch.setattr(qwen_vision, "read", read)
    def chat(settings, payload):
        assert "image_url" not in str(payload)
        return {"choices": [{"message": {"content": "图上是[[r0]]。"}, "finish_reason": "stop"}]}
    monkeypatch.setattr(qwen_vision, "chat", chat)
    with TestClient(create_app(database, auto_tick=False)) as client:
        client.app.state.qwen = qwen_vision.Settings(region="beijing", model="qwen3-vl-plus", key="demo")
        aid = client.post("/api/owner/batteries/A01/attachments?request_id=vision",
                          content=image_bytes(), headers={**auth("owner-a"), "Content-Type": "image/jpeg"}).json()["id"]
        url = f"/api/owner/attachments/{aid}/vision"
        assert client.post(url, headers=auth("owner-b")).status_code == 404
        assert calls == []
        assert client.post(url, headers=auth("owner-a")).json()["readings"][0]["value"] == "37"
        answer = client.post("/api/owner/batteries/A01/assistant", headers=auth("owner-a"),
                             json={"attachment_id": aid, "question": "这张图片车速是多少？"}).json()
        assert "37 km/h" in answer["answer"] and answer["mode"] == "qwen"
        assert len(calls) == 1


def test_vision_calls_are_limited_per_account(database, monkeypatch):
    from battery_demo import qwen_vision
    calls = []

    def read(settings, image):
        calls.append(len(image))
        return [{"label": "速度", "value": "37", "unit": "km/h"}]

    monkeypatch.setattr(qwen_vision, "read", read)
    monkeypatch.setenv("BATTERY_VISION_CALL_LIMIT", "2")
    with TestClient(create_app(database, auto_tick=False)) as client:
        client.app.state.qwen = qwen_vision.Settings(region="beijing", model="qwen3-vl-plus", key="demo")
        uploads = {}
        for token, battery in (("owner-a", "A01"), ("owner-b", "B01")):
            uploads[token] = client.post(f"/api/owner/batteries/{battery}/attachments?request_id=limit",
                                         content=image_bytes(),
                                         headers={**auth(token), "Content-Type": "image/jpeg"}).json()["id"]
        url = f"/api/owner/attachments/{uploads['owner-a']}/vision"
        # A refused read must not reach the paid model.
        assert client.post(url, headers=auth("owner-b")).status_code == 404
        assert client.post(url, headers=auth("owner-a")).status_code == 200
        assert client.post(url, headers=auth("owner-a")).status_code == 200
        blocked = client.post(url, headers=auth("owner-a"))
        assert blocked.status_code == 429 and int(blocked.headers["Retry-After"]) >= 1
        assert "频繁" in blocked.json()["detail"]
        assert len(calls) == 2
        # One account exhausting its budget leaves other accounts unaffected.
        other = f"/api/owner/attachments/{uploads['owner-b']}/vision"
        assert client.post(other, headers=auth("owner-b")).status_code == 200
        assert len(calls) == 3


def test_vision_budget_limits_concurrency_then_frequency():
    from battery_demo import qwen_vision

    budget = qwen_vision.CallBudget(limit=2, window=60)
    assert budget.acquire("a") is None
    assert budget.acquire("a") is not None  # 同账户并发
    assert budget.acquire("b") is None
    budget.release("a")
    budget.release("b")
    assert budget.acquire("a") is None
    budget.release("a")
    assert budget.acquire("a") is not None  # 窗口内次数用尽


def test_upgraded_reader_revisits_only_unconfirmed_old_misses_once(database, monkeypatch):
    pytest.importorskip("rapidocr_onnxruntime")
    attempts = []

    def no_fields(service, row):
        attempts.append(row["id"])
        return "ok", [], []

    monkeypatch.setattr(attachments.AttachmentService, "_recognize", no_fields)
    with TestClient(create_app(database, auto_tick=False)) as client:
        api = "/api/owner/batteries/A01/attachments?request_id="
        uploads = []
        for key in ("draft", "accepted"):
            aid = client.post(api + key, content=image_bytes(),
                              headers={**auth("owner-a"), "Content-Type": "image/jpeg"}).json()["id"]
            assert wait_result(client, aid)["status"] == "unreadable"
            uploads.append(aid)
        draft, accepted = uploads
        client.post(f"/api/owner/attachments/{accepted}/confirm", headers=auth("owner-a"),
                    json={"request_id": "confirm", "fields": {}}).raise_for_status()
        store = client.app.state.store
        with store.lock, store.db:
            store.db.execute("INSERT INTO settings(key,value) VALUES('dashboard_ocr_drafts_v2','1')")
    monkeypatch.delenv("BATTERY_OCR_DISABLED")
    for _ in range(2):
        with TestClient(create_app(database, auto_tick=False)) as client:
            assert wait_result(client, draft)["status"] == "unreadable"
            assert wait_result(client, accepted)["confirmed_version"] == 1
    assert attempts == [draft, accepted, draft]


def _stall_engine(channel):
    with channel:
        channel.recv_bytes()
        time.sleep(30)


def test_bounded_ocr_timeout_expired_draft_and_interrupted_lease(database, monkeypatch):
    source = image_bytes()
    monkeypatch.delenv("BATTERY_OCR_DISABLED")
    monkeypatch.setenv("BATTERY_OCR_TIMEOUT_SECONDS", "1")
    monkeypatch.setattr(attachments, "_run_engine", _stall_engine)
    with TestClient(create_app(database, auto_tick=False)) as client:
        headers = {**auth("owner-a"), "Content-Type": "image/jpeg"}
        base = "/api/owner/batteries/A01/attachments"
        aid = client.post(base + "?request_id=slow", content=source, headers=headers).json()["id"]
        failed = wait_result(client, aid)
        assert failed["status"] == "failed" and "超时" in failed["detail"]
        old = client.post(base + "?request_id=expire", content=source, headers=headers).json()["id"]
        wait_result(client, old)
        db = client.app.state.store
        with db.lock, db.db as con:
            con.execute("UPDATE owner_attachments SET created=0 WHERE id=?", (old,))
            con.execute("UPDATE owner_attachments SET status='processing',lease_until=0 WHERE id=?", (aid,))
    monkeypatch.setenv("BATTERY_OCR_DISABLED", "1")
    with TestClient(create_app(database, auto_tick=False)) as client:
        assert client.get(base + "/by-request/expire", headers=auth("owner-a")).status_code == 404
        found = wait_result(client, aid)
        assert found["status"] == "failed" and "未启用" in found["detail"]
        for _ in range(2):
            response = client.post(
                f"/api/owner/attachments/{aid}/retry",
                headers=auth("owner-a"),
                json={"request_id": "try-again"},
            )
            assert response.status_code == 202 and response.json()["id"] == aid
        assert wait_result(client, aid)["retryable"]
        store = client.app.state.store
        with store.lock:
            assert (
                store.db.execute(
                    "SELECT count(*) FROM attachment_retries WHERE attachment_id=?", (aid,)
                ).fetchone()[0]
                == 1
            )


def test_local_ocr_value_correction_is_versioned_separately(database, monkeypatch):
    pytest.importorskip("rapidocr_onnxruntime")
    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[1] / "outputs/验收/图片解析/样图/合成-电池铭牌.png"
    ).read_bytes()
    monkeypatch.delenv("BATTERY_OCR_DISABLED")
    headers = {**auth("owner-a"), "Content-Type": "image/png"}
    with TestClient(create_app(database, auto_tick=False)) as client:
        aid = client.post(
            "/api/owner/batteries/A01/attachments?request_id=read", content=source, headers=headers
        ).json()["id"]
        result = wait_result(client, aid)
        assert result["status"] == "ready"
        matches = [f for f in result["fields"] if f["key"] == "rated_voltage"]
        assert [(f["value"], f["unit"]) for f in matches] == [("48", "V")]
        assert result["lines"] and matches[0]["box"][2] > matches[0]["box"][0]
        base = f"/api/owner/attachments/{aid}"
        first = {"request_id": "confirm-1", "fields": {"rated_voltage": "48.0"}}
        second = {"request_id": "confirm-2", "fields": {"model": "MX-300A"}}
        revised = client.post(base + "/confirm", headers=auth("owner-a"), json=first).json()
        assert revised["confirmed_version"] == 1
        assert (
            client.post(base + "/confirm", headers=auth("owner-a"), json=second).json()["confirmed_version"]
            == 2
        )
        assert client.post(base + "/confirm", headers=auth("owner-a"), json=first).json() == revised
        current = client.get(base, headers=auth("owner-a")).json()
        voltage = next(f for f in current["fields"] if f["key"] == "rated_voltage")
        assert (voltage["original_value"], voltage["value"], voltage["corrected"]) == ("48", "48.0", True)
        feedback = {
            "category": "其他建议",
            "urgency": "一般咨询",
            "request_id": "verified-image",
            "attachments": [{"id": aid, "version": 1}],
        }
        fid = client.post("/api/owner/batteries/A01/feedback", headers=auth("owner-a"), json=feedback).json()[
            "id"
        ]
        ticket = client.post(
            f"/api/battery/feedback/{fid}/escalate", headers=auth("dispatch"), json={}
        ).json()["id"]
        for idx, (act, site) in enumerate([("assign", "north"), ("reassign", "east")]):
            client.post(
                f"/api/battery/tickets/{ticket}/action",
                headers=auth("dispatch"),
                json={"action": act, "site": site, "request_id": f"route-{idx}"},
            ).raise_for_status()
        image_url = f"/api/battery/tickets/{ticket}/attachments/{aid}/image"
        assert client.get(image_url, headers=auth("north")).status_code == 404
        assert client.get(image_url, headers=auth("east")).status_code == 200
        assert client.get(
            f"/api/battery/feedback/{fid}/attachments/{aid}/image", headers=auth("dispatch")
        ).is_success
        station = client.get("/api/battery/tickets?scope=all", headers=auth("east")).json()["tickets"]
        linked = next(t for t in station if t["id"] == ticket)["feedback_materials"][0]["attachments"][0]
        assert linked["version"] == 1 and linked["id"] == aid
        assert next(f for f in linked["fields"] if f["key"] == "model")["value"] == "MX-300"
