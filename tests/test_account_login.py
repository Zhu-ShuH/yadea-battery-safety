from fastapi.testclient import TestClient

from battery_demo.app import create_app


def test_password_roles_owner_scope_and_revocation(tmp_path, monkeypatch):
    monkeypatch.setenv("BATTERY_PASSWORD_LOGIN", "1")
    monkeypatch.setenv("BATTERY_ACCOUNT_DIR", str(tmp_path / "login"))
    with TestClient(create_app(tmp_path / "demo.db", auto_tick=False)) as client:
        keys = dict(line.split() for line in (tmp_path / "login" / "首次登录.txt").read_text(encoding="utf-8").splitlines())
        assert keys and set(keys.values()) == {"12345678"}
        def login(name, area):
            return client.post("/api/login/" + area, json={"username":name, "password":keys[name]})
        assert client.get("/api/battery/session").status_code == 401
        assert client.post("/api/login/staff", json={"username": "analyst", "password": "wrong-password"}).status_code == 401
        assert login("owner-a", "staff").status_code == 401
        for name, pack in [("owner-a", "A01"), ("owner-b", "B01")]:
            assert login(name, "owner").status_code == 200
            assert [x["battery_id"] for x in client.get("/api/owner/overview").json()["batteries"]] == [pack]
        for name, role in [("analyst","analysis"), ("dispatch","service"), ("north","service"), ("east","service"), ("quality","quality"), ("engineering","engineering")]:
            assert login(name,"staff").status_code == 200
            identity=client.get("/api/battery/session").json()
            assert identity["role"] == role
            assert identity["site"] == (name if name in ("north","east") else None)
        assert client.get("/api/battery/tickets").status_code == 403
        assert client.get("/api/battery/session",headers={"Authorization":"Bearer obsolete"}).status_code == 401
        saved=client.cookies.get("battery_staff")
        assert client.post("/api/logout/staff").status_code == 200
        assert client.get("/api/battery/session",headers={"cookie":f"battery_staff={saved}"}).status_code == 401


def test_accounts_reload_external_sqlite_password_update(tmp_path, monkeypatch):
    import os
    import secrets
    import sqlite3
    from battery_demo.accounts import Accounts

    monkeypatch.setenv("BATTERY_PASSWORD_LOGIN", "1")
    monkeypatch.setenv("BATTERY_ACCOUNT_DIR", str(tmp_path / "login"))
    with TestClient(create_app(tmp_path / "demo.db", auto_tick=False)) as client:
        assert client.post("/api/login/staff", json={"username": "analyst", "password": "12345678"}).status_code == 200
        db_path = tmp_path / "login" / "accounts.sqlite3"
        old_mtime = db_path.stat().st_mtime_ns
        salt = secrets.token_bytes(16)
        digest = Accounts.hash("87654321", salt)
        db = sqlite3.connect(db_path)
        with db:
            db.execute("UPDATE accounts SET salt=?, digest=? WHERE name='analyst'", (salt, digest))
        db.close()
        os.utime(db_path, ns=(old_mtime + 2_000_000_000, old_mtime + 2_000_000_000))
        assert client.post("/api/login/staff", json={"username": "analyst", "password": "12345678"}).status_code == 401
        assert client.post("/api/login/staff", json={"username": "analyst", "password": "87654321"}).status_code == 200
