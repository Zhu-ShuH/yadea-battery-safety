"""Comprehensive integration tests for the 3-stage platform upgrades:
- Ops admin role, /api/health, self-service password change, CLI/Bearer compatibility & --demo-guide
- Owner portal upgrades (public ticket transparency, SOH riding, charging tips, multi-turn feedback)
- Analyst <-> Dispatch dual-channel handoff (review tickets + shadow prediction leads)
- Dispatch <-> Station collaboration (workload counts, reassign, checklist/public_summary, feedback escalation)
- Quality <-> Engineering bidirectional loop, custom rule sandbox, blind-test dashboard & report export
- Online CSV and zero-dependency multi-sheet XLSX import workbench (isolated read-only replays)
- Dual-track P1 cross-scenario candidate model integrity
"""

from __future__ import annotations

import base64
import io
import json
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from battery_demo import __main__ as cli
from battery_demo import engine, forecast_models as fm, prediction
from battery_demo.app import create_app


REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_CSV = REPO_ROOT / "data" / "samples" / "frames_anomaly_a01_seed20261204.csv"
CANDIDATE_DIR = REPO_ROOT / "docs" / "课程报告" / "机器学习" / "预测模型"


def _read_first_passwords(login_dir: Path) -> dict[str, str]:
    out = {}
    for line in (login_dir / "首次登录.txt").read_text(encoding="utf-8").splitlines():
        if "\t" in line:
            name, pw = line.split("\t", 1)
            out[name] = pw
    return out


def _login(client: TestClient, area: str, username: str, password: str):
    resp = client.post(f"/api/login/{area}", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp


def _account_client(tmp_path: Path, monkeypatch, *, demo_guide: bool = False):
    monkeypatch.setenv("BATTERY_PASSWORD_LOGIN", "1")
    monkeypatch.setenv("BATTERY_ACCOUNT_DIR", str(tmp_path / "login"))
    if demo_guide:
        monkeypatch.setenv("BATTERY_DEMO_GUIDE", "1")
    else:
        monkeypatch.delenv("BATTERY_DEMO_GUIDE", raising=False)
    for key in ("BATTERY_STAFF_TOKEN", "BATTERY_STAFF_ACCOUNTS", "BATTERY_OWNER_BINDINGS", "BATTERY_ANALYST_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    app = create_app(str(tmp_path / "demo.sqlite3"), auto_tick=False)
    return app, tmp_path / "login"


def _build_minimal_xlsx(sheets: dict[str, list[list[object]]]) -> bytes:
    """Build a valid multi-sheet OOXML .xlsx file purely with stdlib zipfile."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        wb_sheets = []
        rels = []
        for idx, (name, rows) in enumerate(sheets.items(), start=1):
            wb_sheets.append(f'<sheet name="{name}" sheetId="{idx}" r:id="rId{idx}"/>')
            rels.append(
                f'<Relationship Id="rId{idx}" '
                f'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="worksheets/sheet{idx}.xml"/>'
            )
            row_xml = []
            for r_idx, row in enumerate(rows, start=1):
                cells = []
                for c_idx, val in enumerate(row):
                    col = chr(ord("A") + c_idx)
                    ref = f"{col}{r_idx}"
                    if val is None or val == "":
                        continue
                    if isinstance(val, (int, float)) and not isinstance(val, bool):
                        cells.append(f'<c r="{ref}"><v>{val}</v></c>')
                    else:
                        esc = str(val).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                        cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{esc}</t></is></c>')
                row_xml.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
            sheet_xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f'<sheetData>{"".join(row_xml)}</sheetData></worksheet>'
            )
            zf.writestr(f"xl/worksheets/sheet{idx}.xml", sheet_xml)

        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets>{"".join(wb_sheets)}</sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'{"".join(rels)}</Relationships>',
        )
    return buf.getvalue()


def test_admin_ops_role_health_password_change_and_demo_guide(tmp_path, monkeypatch):
    app, login_dir = _account_client(tmp_path, monkeypatch, demo_guide=True)
    with TestClient(app) as client:
        # /api/health works without auth and leaks no credentials
        health = client.get("/api/health")
        assert health.status_code == 200
        hdata = health.json()
        assert hdata["ok"] is True
        assert hdata["auth_mode"] == "password"
        assert hdata["demo_guide"] is True
        assert "token" not in json.dumps(hdata)

        # --demo-guide injects flag into HTML but NEVER bypasses 401 on protected APIs
        plat = client.get("/platform")
        assert plat.status_code == 200
        assert 'data-demo-guide="1"' in plat.text
        assert client.get("/api/battery/state").status_code == 401

        passwords = _read_first_passwords(login_dir)
        assert "admin" in passwords

        # Admin logs in and owns model config + ops status + imports, but NOT tickets/improvements/leads
        _login(client, "staff", "admin", passwords["admin"])
        sess = client.get("/api/battery/session").json()
        assert sess["role"] == "admin"
        assert sess["can_configure_model"] is True
        assert sess["can_import_data"] is True
        assert sess["can_control_replay"] is False

        ops = client.get("/api/battery/ops/status")
        assert ops.status_code == 200
        assert ops.json()["counts"]["replays"] >= 1
        assert client.get("/api/battery/model").status_code == 200
        assert client.get("/api/battery/imports").status_code == 200
        assert client.get("/api/battery/tickets").status_code == 403
        assert client.get("/api/battery/improvements").status_code == 403
        assert client.get("/api/battery/leads").status_code == 403
        assert client.get("/api/battery/feedback").status_code == 403

        # Self-service password change
        bad_cur = client.post("/api/account/password/staff", json={
            "current_password": "wrong-password", "new_password": "NewStrongPassword123",
        })
        assert bad_cur.status_code == 401
        short_pw = client.post("/api/account/password/staff", json={
            "current_password": passwords["admin"], "new_password": "short",
        })
        assert short_pw.status_code == 422
        ok_pw = client.post("/api/account/password/staff", json={
            "current_password": passwords["admin"], "new_password": "NewStrongPassword123",
        })
        assert ok_pw.status_code == 200

        # Old password rejected, new password works
        client.post("/api/logout/staff")
        assert client.post("/api/login/staff", json={"username": "admin", "password": passwords["admin"]}).status_code == 401
        _login(client, "staff", "admin", "NewStrongPassword123")
        assert client.get("/api/battery/ops/status").status_code == 200

        # Non-admin (analyst) cannot configure cloud model or view ops status
        client.post("/api/logout/staff")
        _login(client, "staff", "analyst", passwords["analyst"])
        assert client.get("/api/battery/model").status_code == 403
        assert client.get("/api/battery/ops/status").status_code == 403


def test_cli_configure_environment_modes(monkeypatch):
    parser = cli.build_parser()

    # Default mode -> password login enabled, --host and --demo-guide honored
    env_default: dict[str, str] = {}
    args = parser.parse_args(["--host", "0.0.0.0", "--demo-guide"])
    assert args.host == "0.0.0.0"
    assert args.demo_guide is True
    mode = cli.configure_environment(args, parser, env=env_default)
    assert mode == "password"
    assert env_default["BATTERY_PASSWORD_LOGIN"] == "1"
    assert env_default["BATTERY_DEMO_GUIDE"] == "1"

    # Explicit --staff-roles switches to Bearer compatibility mode (with mocked getpass)
    monkeypatch.setattr(cli, "read_key", lambda prompt, p: f"tok-{abs(hash(prompt)) % 10000}")
    env_roles: dict[str, str] = {}
    args_roles = parser.parse_args(["--staff-roles"])
    mode_roles = cli.configure_environment(args_roles, parser, env=env_roles)
    assert mode_roles == "token"
    assert "BATTERY_PASSWORD_LOGIN" not in env_roles
    assert "BATTERY_STAFF_ACCOUNTS" in env_roles
    assert "BATTERY_OWNER_BINDINGS" in env_roles


def test_owner_analyst_dispatch_station_end_to_end_workflows(tmp_path, monkeypatch):
    app, login_dir = _account_client(tmp_path, monkeypatch)
    with TestClient(app) as client:
        passwords = _read_first_passwords(login_dir)

        # Dispatch advances replay 2 windows (pre-warmed 3 -> 5) to trigger yellow alert on A01 (before red auto-ticket)
        _login(client, "staff", "dispatch", passwords["dispatch"])
        state = client.get("/api/battery/state").json()
        replay_id = state["replay"]["id"]
        for _ in range(2):
            client.post(f"/api/battery/replays/{replay_id}/control", json={"action": "step"})

        # Check analyst workbench: prediction has Top-5 contributions & validation_scope; analyst can submit shadow lead
        client.post("/api/logout/staff")
        _login(client, "staff", "analyst", passwords["analyst"])
        st_a = client.get("/api/battery/state", params={"battery_id": "A01"}).json()
        assert st_a["selected"]["current_event_id"], "expected yellow alert on A01 at window 5"
        assert st_a["selected"]["alerts"]

        # Check prediction payload at window 4 (before red)
        pred = client.get("/api/battery/prediction", params={
            "replay_id": replay_id, "battery_id": "A01", "window_index": 4,
        })
        assert pred.status_code == 200
        pdata = pred.json()
        assert "validation_scope" in pdata and "validation_note" in pdata
        if pdata["status"] == "available":
            assert len(pdata["contributions"]) <= 5

        # Create shadow prediction lead (must NOT create fake events or tickets)
        before_alerts = len(st_a["selected"]["alerts"])
        lead_resp = client.post("/api/battery/leads", json={
            "replay_id": replay_id, "battery_id": "A02", "window_index": 4, "note": "预测概率连续上升，请调度重点留意",
        })
        assert lead_resp.status_code == 201
        lead = lead_resp.json()
        assert lead["status"] == "open"
        after_alerts = len(client.get("/api/battery/state", params={"battery_id": "A01"}).json()["selected"]["alerts"])
        assert after_alerts == before_alerts

        # Analyst submits a review ticket with analysis_note on A01 yellow alert
        ev_id = st_a["selected"]["current_event_id"]
        req_resp = client.post(f"/api/battery/events/{ev_id}/request", json={"note": "分析岗复核：建议网点实测温升与接头"})
        assert req_resp.status_code == 200
        ev_ticket = req_resp.json()
        assert ev_ticket["source"] == "analyst"
        assert "建议网点实测" in ev_ticket["analysis_note"]

        # Station north cannot access /leads
        client.post("/api/logout/staff")
        _login(client, "staff", "north", passwords["north"])
        assert client.get("/api/battery/leads").status_code == 403

        # Owner-B (normal battery B01, zero alerts) starts SOH-adjusted ride + submits feedback -> multi-turn -> escalate
        _login(client, "owner", "owner-b", passwords["owner-b"])
        ov_b = client.get("/api/owner/overview").json()
        b01 = ov_b["batteries"][0]
        assert b01["battery_id"] == "B01"
        assert b01["charging_tips"]

        ride_start = client.post("/api/owner/batteries/B01/ride", json={"action": "start"})
        assert ride_start.status_code == 200, ride_start.text
        rdata = ride_start.json()
        assert 0 < rdata["capacity_wh"] <= 480.0

        fb_create = client.post("/api/owner/batteries/B01/feedback", json={
            "category": "充电异常",
            "urgency": "希望尽快回复",
            "description": "充电器接口偶尔偏热，请安排网点协助核查",
            "request_id": "fb-req-b01-1",
        })
        assert fb_create.status_code == 201, fb_create.text
        fid = fb_create.json()["id"]

        # Dispatch replies to feedback, acknowledges shadow lead, and escalates no-alert feedback to ticket
        client.post("/api/logout/staff")
        _login(client, "staff", "dispatch", passwords["dispatch"])
        ack = client.patch(f"/api/battery/leads/{lead['id']}", json={"status": "acknowledged", "ack_note": "已列入巡检名单"})
        assert ack.status_code == 200
        assert ack.json()["status"] == "acknowledged"

        pending_url = "/api/battery/feedback/pending-count"
        pending_before = client.get(pending_url).json()["pending"]
        assert pending_before >= 1
        rep = client.post(f"/api/battery/feedback/{fid}/reply", json={"reply": "收到，请先暂停充电，我们将安排网点复查。"})
        assert rep.status_code == 200
        assert rep.json()["status"] == "replied"
        assert client.get(pending_url).json()["pending"] == pending_before - 1

        # Owner sees unread reply, marks read, and posts follow-up
        ov_b2 = client.get("/api/owner/overview").json()
        assert ov_b2["batteries"][0]["unread_feedback_count"] == 1
        assert len(ov_b2["batteries"][0]["feedback"][0]["messages"]) == 1
        mr = client.post(f"/api/owner/feedback/{fid}/action", json={"action": "mark_read"})
        assert mr.status_code == 200 and mr.json()["owner_unread"] == 0
        fu = client.post(f"/api/owner/feedback/{fid}/action", json={"action": "followup", "body": "已拔掉充电器，请问何时可进店？"})
        assert fu.status_code == 200 and len(fu.json()["messages"]) == 2
        assert client.get(pending_url).json()["pending"] == pending_before

        # Escalate B01 feedback to a ticket (NO fake events fabricated!)
        esc1 = client.post(f"/api/battery/feedback/{fid}/escalate")
        assert esc1.status_code == 201
        fb_ticket = esc1.json()
        assert fb_ticket["source"] == "feedback"
        assert fb_ticket["event_id"] is None
        assert fb_ticket["feedback_id"] == fid
        assert fb_ticket["battery_id"] == "B01"
        # Idempotent second escalation returns same ticket
        esc2 = client.post(f"/api/battery/feedback/{fid}/escalate")
        assert esc2.json()["id"] == fb_ticket["id"]

        # Dispatch workload counts + assign -> reassign (idempotent + conflict 409)
        t_list = client.get("/api/battery/tickets").json()
        assert all("active_count" in s for s in t_list["sites"])

        t_id = fb_ticket["id"]
        assert client.post(f"/api/battery/tickets/{t_id}/action", json={
            "action": "assign", "site": "north", "request_id": "req-assign-1",
        }).status_code == 200

        # Station north CANNOT reassign
        client.post("/api/logout/staff")
        _login(client, "staff", "north", passwords["north"])
        assert client.post(f"/api/battery/tickets/{t_id}/action", json={
            "action": "reassign", "site": "east", "request_id": "req-north-reassign",
        }).status_code == 403

        # Dispatch reassigns north -> east (idempotent repeat + 409 conflict)
        client.post("/api/logout/staff")
        _login(client, "staff", "dispatch", passwords["dispatch"])
        r1 = client.post(f"/api/battery/tickets/{t_id}/action", json={
            "action": "reassign", "site": "east", "request_id": "req-reassign-1",
        })
        assert r1.status_code == 200 and r1.json()["site"] == "east"
        r1_dup = client.post(f"/api/battery/tickets/{t_id}/action", json={
            "action": "reassign", "site": "east", "request_id": "req-reassign-1",
        })
        assert r1_dup.status_code == 200
        r1_conflict = client.post(f"/api/battery/tickets/{t_id}/action", json={
            "action": "reassign", "site": "north", "request_id": "req-reassign-1",
        })
        assert r1_conflict.status_code == 409

        # East station reviews with checklist + public_summary, then closes
        client.post("/api/logout/staff")
        _login(client, "staff", "east", passwords["east"])
        rev = client.post(f"/api/battery/tickets/{t_id}/action", json={
            "action": "review",
            "outcome": "not_found",
            "evidence": "内部热成像测得端口最高 34°C，单体压差 18mV，未见异常",
            "measure": "内部清洁插头并建议更换老化插座",
            "public_summary": "经城东网点检测电池本体正常，已清理充电接口，可放心使用。",
            "checklist": ["核对外观与接线端口", "红外测温与单体压差复测"],
            "request_id": "req-review-east-1",
        })
        assert rev.status_code == 200, rev.text
        assert "红外测温与单体压差复测" in rev.json()["checklist"]

        # Owner-B views public ticket: sees site_label, public_outcome, public_summary — NEVER internal fields!
        pub_t = client.get(f"/api/owner/tickets/{t_id}")
        assert pub_t.status_code == 200
        pt = pub_t.json()
        assert pt["site_label"] == "城东服务站（模拟）"
        assert pt["public_outcome"] == "本次核查未复现异常，建议继续留意后续充电提醒"
        assert pt["public_summary"] == "经城东网点检测电池本体正常，已清理充电接口，可放心使用。"
        forbidden = {"evidence", "measure", "outcome", "score", "prediction", "site"}
        assert not (forbidden & set(pt.keys()))
        assert "内部热成像" not in json.dumps(pt, ensure_ascii=False)
        for h in pt["history"]:
            assert set(h.keys()) == {"status", "ts"}

        # Owner marks feedback resolved
        res_fb = client.post(f"/api/owner/feedback/{fid}/action", json={"action": "resolve"})
        assert res_fb.status_code == 200 and res_fb.json()["status"] == "resolved"
        assert ev_ticket["id"] != t_id


def test_quality_engineering_loop_sandbox_blind_test_and_reports(tmp_path, monkeypatch):
    app, login_dir = _account_client(tmp_path, monkeypatch)
    with TestClient(app) as client:
        passwords = _read_first_passwords(login_dir)
        _login(client, "staff", "dispatch", passwords["dispatch"])
        replay_id = client.get("/api/battery/state").json()["replay"]["id"]
        for _ in range(18):
            client.post(f"/api/battery/replays/{replay_id}/control", json={"action": "step"})

        # Quality views outcome breakdown + de-identified trigger summary + creates improvement
        client.post("/api/logout/staff")
        _login(client, "staff", "quality", passwords["quality"])
        q = client.get("/api/battery/quality").json()
        assert q["signals"], "fleet scenario should produce a batch signal"
        batch_a = next(b for b in q["batches"] if b["batch"] == "A")
        assert "outcomes" in batch_a
        assert batch_a["deidentified_summary"]["red_event_count"] >= 3
        assert batch_a["deidentified_summary"]["mean_trigger_slope"] is not None

        sig_id = q["signals"][0]["id"]
        imp_resp = client.post("/api/battery/improvements", json={
            "signal_id": sig_id,
            "hypothesis": "2025-A 批次早衰温升斜率偏高，需验证候选规则提前量与误报控制",
            "owner": "研发一组",
            "action": "运行标准对比及高温/冻结/缺电压扩展沙盒复验",
        })
        assert imp_resp.status_code == 201
        imp_id = imp_resp.json()["id"]

        # Quality has read-only access to /improvements but cannot PATCH or run sandbox
        q_imps = client.get("/api/battery/improvements")
        assert q_imps.status_code == 200 and len(q_imps.json()["improvements"]) == 1
        assert client.patch(f"/api/battery/improvements/{imp_id}", json={"status": "verified"}).status_code == 403
        assert client.post(f"/api/battery/improvements/{imp_id}/sandbox", json={}).status_code == 403

        # Engineering reads rule baseline, blind-test dashboard, runs sandbox, updates status, exports reports
        client.post("/api/logout/staff")
        _login(client, "staff", "engineering", passwords["engineering"])
        rules = client.get("/api/battery/engineering/rules").json()
        assert engine.DEFAULT_RULE in rules["profiles"]
        assert engine.CANDIDATE_RULE in rules["profiles"]

        bt_dash = client.get("/api/battery/engineering/blind-test").json()
        assert bt_dash["baseline"]["holdout_runs"] == 42
        assert bt_dash["candidate"]["training_scope"]["holdout_overlap_count"] == 0
        assert bt_dash["candidate"]["hard_perturbed_holdout"]["runs"] == 12

        sb = client.post(f"/api/battery/improvements/{imp_id}/sandbox", json={
            "temperature_margin": 0.8,
            "spread_margin": 10.5,
            "yellow_windows": 2,
            "red_windows": 3,
            "extended_families": ["hot_normal", "probe_frozen", "missing_cell_voltage"],
        })
        assert sb.status_code == 200
        sb_data = sb.json()
        assert len(sb_data["sandbox_runs"]) == 1
        assert any(r["scope"] == "extended_tuning" for r in sb_data["sandbox_runs"][0]["rows"])

        upd = client.patch(f"/api/battery/improvements/{imp_id}", json={
            "status": "verified", "result": "沙盒与盲测通过：高温正常零误报，待进入评审。",
        })
        assert upd.status_code == 200 and upd.json()["status"] == "verified"

        md_resp = client.get(f"/api/battery/improvements/{imp_id}/report", params={"format": "markdown"})
        assert md_resp.status_code == 200
        assert "研发改进复验评审报告" in md_resp.text
        assert "沙盒参数与扩展压力对照" in md_resp.text
        assert "强扰动未见留出对照" in md_resp.text

        json_resp = client.get(f"/api/battery/improvements/{imp_id}/report", params={"format": "json"})
        assert json_resp.status_code == 200
        assert json_resp.json()["improvement"]["status"] == "verified"

        # Quality can also download the verification report
        client.post("/api/logout/staff")
        _login(client, "staff", "quality", passwords["quality"])
        assert client.get(f"/api/battery/improvements/{imp_id}/report", params={"format": "markdown"}).status_code == 200


def test_online_import_workbench_csv_and_multisheet_xlsx(tmp_path, monkeypatch):
    app, login_dir = _account_client(tmp_path, monkeypatch)
    with TestClient(app) as client:
        passwords = _read_first_passwords(login_dir)

        # Dispatch, quality, engineering get 403 on import
        for role_name in ("dispatch", "quality", "engineering"):
            _login(client, "staff", role_name, passwords[role_name])
            assert client.get("/api/battery/imports").status_code == 403
            client.post("/api/logout/staff")

        # Analyst imports real CSV sample -> isolated read-only replay
        _login(client, "staff", "analyst", passwords["analyst"])
        default_replay_id = client.get("/api/battery/state").json()["replay"]["id"]

        csv_bytes = SAMPLE_CSV.read_bytes()
        unverified_source = {
            "origin": "本地固定种子样例", "version": "v1.0", "obtained_on": "2026-12-05",
            "usage_scope": "内部核对", "verified": False,
        }
        source_meta = {**unverified_source, "verified": True}

        # Unverified preview -> unverified_source and commit rejected with 422
        prev_unv = client.post("/api/battery/import/preview", json={
            "filename": SAMPLE_CSV.name,
            "content_base64": base64.b64encode(csv_bytes).decode("ascii"),
            "source": unverified_source,
        })
        assert prev_unv.status_code == 200
        assert prev_unv.json()["status"] == "unverified_source"
        assert client.post("/api/battery/import/commit", json={
            "sha256": prev_unv.json()["file"]["sha256"], "source": unverified_source,
        }).status_code == 422

        prev_csv = client.post("/api/battery/import/preview", json={
            "filename": SAMPLE_CSV.name,
            "content_base64": base64.b64encode(csv_bytes).decode("ascii"),
            "source": source_meta,
        })
        assert prev_csv.status_code == 200, prev_csv.text
        pdata = prev_csv.json()
        assert pdata["status"] == "ready"
        sha = pdata["file"]["sha256"]

        # Wrong sha256 -> 404 (not staged)
        assert client.post("/api/battery/import/commit", json={
            "sha256": "0" * 64, "source": source_meta,
        }).status_code == 404

        # Commit CSV -> creates isolated imported replay without hijacking default replay or auto-creating tickets
        commit_csv = client.post("/api/battery/import/commit", json={"sha256": sha, "source": source_meta})
        assert commit_csv.status_code == 201, commit_csv.text
        cdata = commit_csv.json()
        imported_replay_id = cdata["replay"]["id"]
        assert imported_replay_id != default_replay_id

        # Default replay is untouched!
        assert client.get("/api/battery/state").json()["replay"]["id"] == default_replay_id

        # Imported replay is queryable by replay_id and tagged source_kind='imported'
        imp_state = client.get("/api/battery/state", params={"replay_id": imported_replay_id}).json()
        assert imp_state["replay"]["id"] == imported_replay_id
        assert imp_state["replay"]["source_kind"] == "imported"
        assert imp_state["replay"]["status"] == "complete"

        replays = client.get("/api/battery/replays").json()["replays"]
        assert any(r["id"] == imported_replay_id and r["source_kind"] == "imported" for r in replays)

        # No tickets were auto-dispatched for the imported replay
        client.post("/api/logout/staff")
        _login(client, "staff", "dispatch", passwords["dispatch"])
        imp_tickets = client.get("/api/battery/tickets", params={"replay_id": imported_replay_id}).json()["tickets"]
        assert imp_tickets == []

        # Admin imports multi-sheet .xlsx with missing cell_voltage on 2nd sheet -> spread must be None (NEVER 0!)
        client.post("/api/logout/staff")
        _login(client, "staff", "admin", passwords["admin"])
        headers = ["ts", "pack_id", "mode", "pack_voltage_v", "current_a", "soc_pct", "temp_1", "temp_2", "temp_3", "temp_4"]
        rows = [headers]
        for sec in range(60):
            ts_str = f"2026-12-05T10:{sec // 60:02d}:{sec % 60:02d}+08:00"
            rows.append([ts_str, "XLSX-PACK-01", "charge", 51.2, 3.2, round(40.0 + sec * 0.05, 2),
                         round(28.0 + sec * 0.01, 2), 28.2, 28.1, 28.3])
        xlsx_bytes = _build_minimal_xlsx({
            "说明页": [["备注", "此页非数据"]],
            "充电遥测": rows,
        })
        xlsx_source = {
            "origin": "实验室多表 Excel 样例", "version": "v1.0", "obtained_on": "2026-12-05",
            "usage_scope": "缺单体电压诚实性验收", "verified": True,
        }
        # Multi-sheet .xlsx previews as ready and preserves sheet list + selected sheet
        prev_xlsx = client.post("/api/battery/import/preview", json={
            "filename": "lab_cells_missing.xlsx",
            "content_base64": base64.b64encode(xlsx_bytes).decode("ascii"),
            "sheet": "充电遥测",
            "source": xlsx_source,
        })
        assert prev_xlsx.status_code == 200, prev_xlsx.text
        xprev = prev_xlsx.json()
        assert xprev["file"]["sheets"] == ["说明页", "充电遥测"]
        assert xprev["file"]["sheet_name"] == "充电遥测"
        assert xprev["status"] == "ready"

        commit_xlsx = client.post("/api/battery/import/commit", json={
            "sha256": xprev["file"]["sha256"],
            "sheet": "充电遥测",
            "source": xlsx_source,
        })
        assert commit_xlsx.status_code == 201, commit_xlsx.text
        xlsx_replay_id = commit_xlsx.json()["replay"]["id"]

        # Verify missing cell_voltage resulted in spread=None (never 0!)
        client.post("/api/logout/staff")
        _login(client, "staff", "analyst", passwords["analyst"])
        xstate = client.get("/api/battery/state", params={"replay_id": xlsx_replay_id}).json()
        assert xstate["selected"]["windows"]
        for win in xstate["selected"]["windows"]:
            assert win["spread"] is None, "缺单体电压不得以 0 填补"


def test_cross_scenario_p1_candidates_integrity_and_isolation():
    comp = json.loads((CANDIDATE_DIR / "跨工况候选盲测对照.json").read_text(encoding="utf-8"))
    assert comp["training_scope"]["holdout_seeds_excluded"] is True
    assert comp["training_scope"]["holdout_overlap_count"] == 0

    # Zero false positives across all three blind cohorts
    for cohort in ("prospective_8_roots", "extended_holdout", "hard_perturbed_holdout"):
        for _, m in comp[cohort]["models"].items():
            assert m["false_positive"] == 0
            assert m["recall"] == 1.0

    # Candidate JSON files load cleanly with forecast_models
    vec = [30.0, 0.2, 18.0, 30.2, 0.25, 19.0, 30.5, 0.3, 20.0, 0.5, 0.1, 2.0, 50.0, 3.2]
    assert len(vec) == len(prediction.FEATURES)
    log_m = json.loads((CANDIDATE_DIR / "跨工况候选_逻辑回归.json").read_text(encoding="utf-8"))
    lin_m = json.loads((CANDIDATE_DIR / "跨工况候选_线性回归.json").read_text(encoding="utf-8"))
    gb_m = json.loads((CANDIDATE_DIR / "跨工况候选_梯度提升树.json").read_text(encoding="utf-8"))
    assert 0.0 <= fm.logistic_probability(log_m, vec) <= 1.0
    assert isinstance(fm.linear_risk_score(lin_m, vec), float)
    assert 0.0 <= fm.tree_probability(gb_m, vec) <= 1.0
