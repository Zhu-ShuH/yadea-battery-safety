"""Exercise the same work order from an owner, another owner, and the employee console."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from battery_demo import engine
from battery_demo.app import create_app
from battery_demo.store import Store


OWNER = "/api/owner"
STAFF = "/api/battery"
A = {"Authorization": "Bearer owner-a-test"}
B = {"Authorization": "Bearer owner-b-test"}
EMPLOYEE = {"Authorization": "Bearer staff-test"}


@pytest.fixture
def enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("BATTERY_STAFF_TOKEN", "staff-test")
    monkeypatch.setenv("BATTERY_OWNER_BINDINGS", json.dumps([
        {"token": "owner-a-test", "batteries": ["A01"]},
        {"token": "owner-b-test", "batteries": ["B01"]},
    ]))
    return tmp_path / "shared.db"


def at_yellow(client):
    run = client.get(STAFF + "/state", headers=EMPLOYEE).json()["replay"]["id"]
    for _ in range(2):
        step = client.post(f"{STAFF}/replays/{run}/control", headers=EMPLOYEE, json={"action": "step"})
        assert step.status_code == 200
    overview = client.get(OWNER + "/overview", headers=A).json()
    assert [p["battery_id"] for p in overview["batteries"]] == ["A01"]
    assert overview["batteries"][0]["severity"] == "yellow"
    assert overview["tickets"] == []
    return run, overview["batteries"][0]["event_id"]


def test_owner_web_entry_is_separate_from_the_employee_console(enabled):
    with TestClient(create_app(enabled, auto_tick=False)) as client:
        page = client.get("/owner")
        assert page.status_code == 200 and "text/html" in page.headers["content-type"]
        assert "/static/owner.js" in page.text and "/static/owner.css" in page.text
        assert "/static/app.js" not in page.text and "/static/prediction.js" not in page.text
        for asset in ("owner.js", "owner.css"):
            client.get("/static/" + asset).raise_for_status()
        console = client.get("/console")
        assert 'href="/owner"' in console.text and "/static/app.js" in console.text
        assert client.get(OWNER + "/overview").status_code == 401


def test_owner_applies_employee_processes_owner_tracks(enabled):
    with TestClient(create_app(enabled, auto_tick=False)) as client:
        run, event_id = at_yellow(client)
        apply_url = f"{OWNER}/events/{event_id}/request"
        ticket = client.post(apply_url, headers=A).json()
        ticket_id = ticket["id"]
        assert ticket["status"] == "pending" and ticket["replay_id"] == run
        assert client.post(apply_url, headers=A).json() == ticket
        detail = f"{OWNER}/tickets/{ticket_id}"
        # The owner can keep tracking after the staff starts a different replay.
        client.post(STAFF + "/replays", headers=EMPLOYEE, json={"scenario": "normal"}).raise_for_status()
        assert client.get(STAFF + "/tickets", headers=EMPLOYEE).json()["tickets"] == []
        assert [r["id"] for r in client.get(STAFF + "/tickets?scope=all", headers=EMPLOYEE).json()["tickets"]] == [ticket_id]
        states = ["pending"]
        for state, action in [
            ("assigned", {"action": "assign", "request_id": "dispatch-1", "site": "north"}),
            ("reviewed", {"action": "review", "request_id": "review-1", "outcome": "confirmed",
                          "evidence": "internal evidence", "measure": "internal action"}),
            ("closed", {"action": "close", "request_id": "close-1"}),
        ]:
            states.append(state)
            url = f"{STAFF}/tickets/{ticket_id}/action"
            accepted = client.post(url, headers=EMPLOYEE, json=action)
            assert accepted.status_code == 200
            assert client.post(url, headers=EMPLOYEE, json=action).json() == accepted.json()
            public = client.get(detail, headers=A).json()
            assert public["id"] == ticket_id and public["status"] == state
            assert [entry["status"] for entry in public["history"]] == states
            assert all(set(entry) == {"status", "ts"} for entry in public["history"])
            assert not ({"evidence", "measure", "outcome", "score", "prediction", "site"} & public.keys())
            assert "internal" not in json.dumps(public)
        assert client.post(apply_url, headers=A).json() == public
        assert client.get(OWNER + "/overview", headers=A).json()["tickets"] == [public]
    with TestClient(create_app(enabled, auto_tick=False)) as client:
        assert client.get(detail, headers=A).json() == public


def test_owner_identity_controls_all_ticket_routes(enabled):
    with TestClient(create_app(enabled, auto_tick=False)) as client:
        _, event_id = at_yellow(client)
        ticket = client.post(f"{OWNER}/events/{event_id}/request", headers=A).json()
        assert client.get(OWNER + "/overview", headers=B).json()["tickets"] == []
        denied = client.get(f"{OWNER}/tickets/{ticket['id']}", headers=B)
        unknown = client.get(f"{OWNER}/tickets/missing", headers=B)
        assert denied.status_code == unknown.status_code == 404 and denied.json() == unknown.json()
        denied = client.post(f"{OWNER}/events/{event_id}/request", headers=B)
        unknown = client.post(f"{OWNER}/events/missing/request", headers=B)
        assert denied.status_code == unknown.status_code == 404 and denied.json() == unknown.json()
        for path in ("/state", "/tickets?scope=all", f"/events/{event_id}", "/quality"):
            assert client.get(STAFF + path).status_code == 401
            assert client.get(STAFF + path, headers=A).status_code == 403
        assert client.post(f"{STAFF}/events/{event_id}/request", headers=B).status_code == 403
        assert client.post(f"{STAFF}/tickets/{ticket['id']}/action", headers=A,
                           json={"action": "assign", "site": "north", "request_id": "owner"}).status_code == 403
        assert client.get(OWNER + "/overview", headers=EMPLOYEE).status_code == 403
        assert client.get(OWNER + "/overview").status_code == 401
        assert client.get(OWNER + "/overview", headers=A).headers["cache-control"] == "private, no-store"
        assert client.get(f"{OWNER}/tickets/{ticket['id']}", headers=A).json()["status"] == "pending"


@pytest.mark.parametrize("next_readings", ["calm", "upgrade"])
def test_closing_yellow_ticket_does_not_clear_telemetry(enabled, monkeypatch, next_readings):
    with TestClient(create_app(enabled, auto_tick=False)) as client:
        run, event = at_yellow(client)
        ticket = client.post(f"{OWNER}/events/{event}/request", headers=A).json()["id"]
        for action in [
            {"action": "assign", "site": "north"},
            {"action": "review", "outcome": "confirmed", "evidence": "第 5 窗", "measure": "完成核查"},
            {"action": "close"},
        ]:
            client.post(f"{STAFF}/tickets/{ticket}/action", headers=EMPLOYEE,
                        json={**action, "request_id": action["action"]}).raise_for_status()

        def check_risk(severity):
            pack, = client.get(OWNER + "/overview", headers=A).json()["batteries"]
            assert pack["severity"] == severity
            assert client.get(STAFF + "/state", headers=EMPLOYEE).json()["selected"]["severity"] == severity

        def advance():
            client.post(f"{STAFF}/replays/{run}/control", headers=EMPLOYEE, json={"action": "step"}).raise_for_status()

        check_risk("yellow")
        assert client.get(f"{OWNER}/tickets/{ticket}", headers=A).json()["status"] == "closed"
        if next_readings == "upgrade":
            advance()
            check_risk("red")
            reopened, = client.get(OWNER + "/overview", headers=A).json()["tickets"]
            assert reopened["id"] == ticket and reopened["status"] == "pending"
        else:
            # Supply healthy readings after the incident using the existing normal scenario.
            original = engine.evaluate_window

            def healthy(scenario, seed, battery, *args):
                return original("normal" if battery == "A01" else scenario, seed, battery, *args)

            monkeypatch.setattr(engine, "evaluate_window", healthy)
            for expected in ("yellow", "yellow", "normal"):
                advance()
                check_risk(expected)
            assert client.get(f"{OWNER}/tickets/{ticket}", headers=A).json()["status"] == "closed"


def test_protected_database_stays_private_without_config(enabled, monkeypatch):
    with TestClient(create_app(enabled, auto_tick=False)) as client:
        assert client.get(STAFF + "/state", headers=EMPLOYEE).status_code == 200
    monkeypatch.delenv("BATTERY_STAFF_TOKEN")
    monkeypatch.delenv("BATTERY_OWNER_BINDINGS")
    with TestClient(create_app(enabled, auto_tick=False)) as client:
        assert client.get(STAFF + "/tickets?scope=all").status_code == 503
        assert client.get(OWNER + "/overview").status_code == 503


def test_ambiguous_credentials_are_rejected_at_startup(enabled, monkeypatch):
    monkeypatch.setenv("BATTERY_STAFF_TOKEN", A["Authorization"].split()[1])
    with pytest.raises(ValueError, match="不同身份"):
        create_app(enabled, auto_tick=False)


def test_prediction_keeps_its_own_credential_in_two_device_mode(enabled, monkeypatch):
    monkeypatch.setenv("BATTERY_ANALYST_TOKEN", "forecast-test")
    with TestClient(create_app(enabled, auto_tick=False)) as client:
        run = client.get(STAFF + "/state", headers=EMPLOYEE).json()["replay"]["id"]
        url = STAFF + "/prediction"
        params = {"replay_id": run, "battery_id": "A01"}
        for headers in (A, EMPLOYEE):
            assert client.get(url, headers=headers, params=params).status_code == 401
        analysis = {"Authorization": "Bearer forecast-test"}
        assert client.get(url, headers=analysis, params=params).json()["status"] == "available"


def test_parallel_owner_requests_and_staff_retries(enabled):
    with TestClient(create_app(enabled, auto_tick=False)) as client:
        _, event_id = at_yellow(client)
        def apply(_):
            with closing(Store(enabled, bootstrap=False)) as store:
                return store.owner_request(("A01",), event_id)["id"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            ids = list(pool.map(apply, range(8)))
        assert len(set(ids)) == 1
        def assign(_):
            with closing(Store(enabled, bootstrap=False)) as store:
                return store.ticket_action(ids[0], {"action": "assign", "site": "north", "request_id": "same"})["status"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            assert set(pool.map(assign, range(8))) == {"assigned"}
        history = client.get(f"{OWNER}/tickets/{ids[0]}", headers=A).json()["history"]
        assert [entry["status"] for entry in history] == ["pending", "assigned"]


def test_old_console_observes_protection_enabled_on_the_same_database(enabled, monkeypatch):
    protected = create_app(enabled, auto_tick=False)
    monkeypatch.delenv("BATTERY_STAFF_TOKEN")
    monkeypatch.delenv("BATTERY_OWNER_BINDINGS")
    with TestClient(create_app(enabled, auto_tick=False)) as old:
        assert old.get(STAFF + "/state").status_code == 200
        with TestClient(protected) as current:
            assert current.get(OWNER + "/overview", headers=A).status_code == 200
            assert old.get(STAFF + "/state").status_code == 503
