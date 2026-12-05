"""Quality snapshots, immutable experiment decisions and independent shadow checks."""

import json
import sqlite3
import time
from pathlib import Path
from datetime import datetime, timedelta, timezone

import pytest

from fastapi.testclient import TestClient

from battery_demo import aging, aging_sim, engine, quality_cases, riding
from battery_demo.app import create_app
from battery_demo.store import SCHEMA, Store
from tools.evaluate_owner_holdout import generate


API = "/api/battery"


def request(client, verb, endpoint, data=None, code=200, role=None):
    headers = {"Authorization": f"Bearer test-{role}"} if role else {}
    response = client.request(verb, API + endpoint, json=data, headers=headers)
    assert response.status_code == code, response.text
    return response.json()


def test_frozen_quality_and_engineering_review(tmp_path, monkeypatch):
    monkeypatch.setenv("BATTERY_STAFF_ACCOUNTS", json.dumps([
        {"token": f"test-{role}", "role": role} for role in ("quality","engineering","service")] +
        [{"token":"test-north","role":"service","site":"north"}]))
    monkeypatch.setenv("BATTERY_OWNER_BINDINGS", '[{"token":"test-owner","batteries":["A01"]}]')
    app = create_app(tmp_path / "research.db", auto_tick=False)
    with TestClient(app) as client:
        quality = request(client,"GET","/quality",role="quality")
        run = quality["replay_id"]
        for _ in range(quality["observed_window_range"][1], engine.TOTAL_WINDOWS):
            request(client,"POST", f"/replays/{run}/control", {"action":"step"}, role="service")
        q = request(client,"GET","/quality",role="quality")
        form = {"request_id":"compare-ab","replay_id":run,"model":q["model"],"firmware":q["firmware"],
                "batch":"A","baseline_batch":"B","start_window":0,"end_window":engine.TOTAL_WINDOWS}
        request(client,"POST","/quality/investigations",form,403,"engineering")
        snap = request(client,"POST","/quality/investigations",form,201,"quality")
        assert request(client,"POST","/quality/investigations",form,201,"quality") == snap
        request(client,"POST","/quality/investigations",{**form,"start_window":1},409,"quality")
        a,b = snap["groups"]
        assert (a["affected"],a["observed"],b["affected"],b["observed"]) == (5,20,1,20)
        assert abs(snap["difference"] - 0.20) < 1e-12
        assert (a["confirmed"],b["confirmed"]) == (0,0)
        t = a["references"][0]["ticket_id"]
        for body in ({"action":"assign","request_id":"assign-site","site":"north"},
                     {"action":"review","request_id":"review-1","outcome":"confirmed","evidence":"复核双信号",
                      "measure":"记录检查结果","public_summary":"完成检查"}):
            request(client,"POST",f"/tickets/{t}/action",body,role="service" if body["action"] == "assign" else "north")
        newer = request(client,"POST","/quality/investigations",{**form,"request_id":"new"},201,"quality")
        assert newer["groups"][0]["confirmed"] == 1
        assert request(client,"GET","/quality/investigations/"+snap["id"],role="quality") == snap
        case = request(client,"POST","/improvements", {"investigation_id":snap["id"],"owner":"研一",
                       "hypothesis":"核对弱故障","action":"比较配对提前量"},201,"quality")
        path = "/improvements/"+case["id"]+"/experiments"
        experiment = {"request_id":"negative", "candidate":"p1-logit-v3-cross",
                      "min_paired":6,"min_lead_gain_seconds":60}
        ex = request(client,"POST",path,experiment,201,"engineering")
        assert (ex["gate"],ex["status"],ex["decision"]) == ("not_met","completed",None)
        assert ex["failures"] and ex["investigation"]["sha256"] == snap["sha256"]
        assert request(client,"POST",path,experiment,201,"engineering") == ex
        destination = "/engineering/experiments/"+ex["id"]
        decision = {"request_id":"freeze","choice":"collect_more","reason":"需更多弱故障配对证据"}
        request(client,"POST",destination+"/decision",{**decision,"choice":"internal_review"},409,"engineering")
        record = request(client,"POST",destination+"/decision",decision,role="engineering")
        request(client,"POST",destination+"/decision",decision,role="engineering")
        request(client,"POST",destination+"/decision",{**decision,"choice":"abandon"},409,"engineering")
        assert record["decision"]["choice"] == "collect_more"
        archived = client.get(API+destination+"/report?format=markdown",headers={"Authorization":"Bearer test-quality"}).content
        assert snap["sha256"].encode() in archived
        second = request(client,"POST",path,{**experiment,"request_id":"other","min_paired":100},201,"engineering")
        assert second["id"] != ex["id"] and second["gate"] == "insufficient_evidence"
        assert request(client,"GET",destination+"/report",role="quality") == record
        assert client.get(API+destination+"/report?format=markdown",headers={"Authorization":"Bearer test-quality"}).content == archived
        request(client,"GET",destination+"/report",code=403,role="service")


def test_three_imported_batches_require_source_and_independent_denominators(tmp_path):
    store = Store(tmp_path/"third.db", bootstrap=False)
    origin = datetime(2026, 9, 2, tzinfo=timezone.utc)
    frames = []
    for bid, offset in (("A01",0), ("A02",0), ("B01",60)):
        for i in range(180):
            frames.append({"battery_id":bid,"source_row":len(frames)+2,"mode":"charge","soc":70,
                           "current":3.2,"pack_voltage":48,"temperatures":[24+i%3/10],
                           "cell_voltages":[3.8]*engine._CELL_COUNT,
                           "ts":(origin+timedelta(seconds=i+offset)).isoformat()})
    imported = store.commit_import(frames,{"file":{"name":"three.csv","sha256":quality_cases.digest(frames)},"report":{}},
                                   [],{"verified":True,"origin":"合成三批验收","version":"资料v9"},"qa")
    run = imported["replay"]["id"]
    form = {"request_id":"one","replay_id":run,"model":"M","firmware":"v3","batch":"third","baseline_batch":"first",
            "start_window":0,"end_window":6}
    from battery_demo.store import StoreError
    with pytest.raises(StoreError, match="firmware"):
        quality_cases.create_investigation(store, form, "qa")
    for bid, batch in (("A01","first"),("A02","second"),("B01","third")):
        quality_cases.verify_metadata(store,run,bid,{key:{"value":val,"source":"授权表第3页","verified":True}
            for key,val in (("batch",batch),("model","M"),("firmware","v3"))},"qa")
    result = quality_cases.create_investigation(store,form,"qa")
    assert [row["batch"] for row in result["groups"]] == ["third","first"]
    assert set(result["metadata"]) == {"B01","A01"}
    late, full = result["groups"]
    assert late["registered"] == 1 and late["observed"] == 0 and late["excluded"][0]["valid_windows"] == 4
    assert full["registered"] == full["observed"] == 1 and full["valid_window_indices"]["A01"] == list(range(6))
    assert result["difference"] is None and result["observation_times"]
    # Two distinct rule episodes on one observed battery remain separate references and one affected pack.
    with store.db:
        for window in (2,5):
            store.db.execute("""INSERT INTO events(id,replay_id,battery_id,severity,status,cause,trigger_window,created_at)
                VALUES(?,?,'A01','red','active','charge_dual_signal',?,?)""",
                             (f"EV-{window}",run,window,origin.isoformat()))
    two = quality_cases.create_investigation(store,{**form,"batch":"first","baseline_batch":"second","request_id":"two"},"qa")
    assert two["groups"][0]["affected"] == 1 and len(two["groups"][0]["references"]) == 2
    store.close()


def test_offline_acceptance_reproducible_and_frozen_regression():
    actual = generate()
    assert actual == quality_cases.holdout()
    runs = actual["runs"]
    assert len({r["seed"] for r in runs}) == 30
    assert sum(r["expected_rejections"] for r in runs) > 0
    assert not any(r["incorrectly_scored"] or r["scored_after_red"] for r in runs)
    assert {"constant_temperature_channel","incomplete_cell_voltages"} <= set(actual["rejection_reasons"])
    for name in ("early_frozen","early_missing_cell"):
        assert all(r["expected_rejections"] for r in runs if r["scenario"] == name)
    reg = actual["regression"]
    history = aging_sim.AgingCell("owner-acceptance-v1").observed_history()
    assert aging.forecast(history)["days"] == reg["rul_days"]
    assert reg["missing_history"] == "unavailable" and reg["empty_ride"] is None
    trip = riding.start(70)
    riding.advance(trip,"city")
    assert quality_cases.digest(trip["forecast"]) == reg["ride_forecast_hash"]


def test_existing_improvement_schema_migration(tmp_path):
    db_path = tmp_path/"legacy.db"
    old = SCHEMA.replace("signal_id TEXT REFERENCES signals(id), investigation_id TEXT,",
                         "signal_id TEXT NOT NULL REFERENCES signals(id),")
    conn = sqlite3.connect(db_path)
    conn.executescript(old)
    conn.close()
    store = Store(db_path)
    assert store._columns("improvements")["signal_id"]["notnull"] == 0
    assert store.db.execute("PRAGMA foreign_key_check").fetchall() == []
    store.close()


def test_assistant_and_confirmed_nameplate_cannot_change_health_range_or_p1(tmp_path, monkeypatch):
    pytest.importorskip("rapidocr_onnxruntime")
    monkeypatch.delenv("BATTERY_OCR_DISABLED", raising=False)
    monkeypatch.setenv("BATTERY_STAFF_ACCOUNTS",'[{"token":"qa-test","role":"quality"}]')
    monkeypatch.setenv("BATTERY_OWNER_BINDINGS",'[{"token":"owner-test","batteries":["A01"]}]')
    auth = {"Authorization":"Bearer owner-test"}
    base = "/api/owner/batteries/A01"
    fixture = Path(__file__).resolve().parents[1]/"outputs/验收/图片解析/样图/合成-电池铭牌.png"
    with TestClient(create_app(tmp_path/"photo-regression.db", auto_tick=False)) as client:
        store = client.app.state.store
        replay_id = store._latest()["id"]
        trip = client.post(base+"/ride", headers=auth,json={"action":"start"}).json()
        client.post(base+"/ride", headers=auth,json={"action":"advance","expected_id":trip["id"],"version":trip["version"]}).raise_for_status()

        def frozen_state():
            item = client.get("/api/owner/overview",headers=auth).json()["batteries"][0]
            return {key:item[key] for key in ("aging","rides","charge_outlook","telemetry")} | {
                "p1":store.prediction(replay_id,"A01")}

        before = frozen_state()
        assert before["aging"]["status"] == "available" and before["rides"][0]["forecast"]
        aid = client.post(base+"/attachments?request_id=img",content=fixture.read_bytes(),
                          headers={**auth,"Content-Type":"image/png"}).json()["id"]
        attachment = "/api/owner/attachments/"+aid
        for _ in range(400):
            data = client.get(attachment,headers=auth).json()
            if data["status"] not in ("queued","processing"):
                break
            time.sleep(.05)
        assert data["status"] == "ready", data
        confirmed = client.post(attachment+"/confirm",headers=auth,json={"request_id":"corrected","fields":{"capacity":"17.5"}})
        confirmed.raise_for_status()
        client.post(base+"/feedback",headers=auth,json={"request_id":"attach","category":"对提醒有疑问",
                    "urgency":"一般咨询","description":"确认铭牌容量，申请人工核对。",
                    "attachments":[{"id":aid,"version":confirmed.json()["confirmed_version"]}]}).raise_for_status()
        for q in ("电池寿命还有多久","我还能骑多远"):
            client.post(base+"/assistant",headers=auth,json={"question":q}).raise_for_status()
        assert frozen_state() == before
