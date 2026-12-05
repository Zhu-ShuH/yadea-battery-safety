"""Local demo accounts. Password hashes are persistent; browser sessions expire in memory."""
import hashlib
import hmac
import secrets
import sqlite3
import time
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from .ticket_access import Employee, PRIVATE

ROSTER = {
    "analyst": Employee("analysis"), "dispatch": Employee("service"),
    "north": Employee("service", "north"), "east": Employee("service", "east"),
    "quality": Employee("quality"), "engineering": Employee("engineering"),
    "owner-a": ("A01",), "owner-b": ("B01",),
}


class Accounts:
    def __init__(self, directory):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self.users = {}
        self.sessions = {}
        db = sqlite3.connect(directory / "accounts.sqlite3")
        try:
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS accounts (name TEXT PRIMARY KEY, salt BLOB, digest BLOB)")
                db.execute("BEGIN IMMEDIATE")
                issued = []
                for name in ROSTER:
                    row = db.execute("SELECT salt,digest FROM accounts WHERE name=?", (name,)).fetchone()
                    if row is None:
                        password = secrets.token_urlsafe(15)
                        salt = secrets.token_bytes(16)
                        row = salt, self.hash(password, salt)
                        db.execute("INSERT INTO accounts VALUES(?,?,?)", (name, *row))
                        issued.append(f"{name}\t{password}")
                    self.users[name] = row
                if issued:
                    with (directory / "首次登录.txt").open("a", encoding="utf-8") as stream:
                        stream.write("\n".join(issued) + "\n")
        finally:
            db.close()

    @staticmethod
    def hash(password, salt):
        return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600000)

    def username(self, request, area):
        session = self.sessions.get(request.cookies.get("battery_" + area))
        if session and session[1] > time.monotonic():
            name = session[0]
            if self.area(name) == area:
                return name
        return None

    @staticmethod
    def area(name):
        return "staff" if isinstance(ROSTER[name], Employee) else "owner"

    def identity(self, request, area):
        name = self.username(request, area)
        if not name or request.headers.get("authorization"):
            raise HTTPException(401, "请使用账号密码登录。", headers=PRIVATE)
        return ROSTER[name]

    def login(self, request, area, name, password):
        row = self.users.get(name, self.users["analyst"])
        if not hmac.compare_digest(self.hash(password, row[0]), row[1]) or name not in self.users or self.area(name) != area:
            raise HTTPException(401, "账号、密码或登录入口不正确。", headers=PRIVATE)
        now = time.monotonic()
        for key, (_, expiry) in list(self.sessions.items()):
            if expiry <= now:
                self.sessions.pop(key, None)
        self.sessions.pop(request.cookies.get("battery_" + area), None)
        key = secrets.token_urlsafe(32)
        self.sessions[key] = (name, now + 28800)
        response = JSONResponse({"ok": True}, headers=PRIVATE)
        response.set_cookie("battery_" + area, key, httponly=True, samesite="strict", max_age=28800,
                            secure=request.url.scheme == "https")
        return response

    def logout(self, request, area):
        self.sessions.pop(request.cookies.get("battery_" + area), None)
        response = JSONResponse({"ok": True}, headers=PRIVATE)
        response.delete_cookie("battery_" + area)
        return response
