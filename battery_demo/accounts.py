"""Local demo accounts. Password hashes are persistent; browser sessions expire in memory."""
import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from .ticket_access import Employee, PRIVATE

ROSTER = {
    "admin": Employee("admin"),
    "analyst": Employee("analysis"), "dispatch": Employee("service"),
    "north": Employee("service", "north"), "east": Employee("service", "east"),
    "quality": Employee("quality"), "engineering": Employee("engineering"),
    "owner-a": ("A01",), "owner-b": ("B01",),
}
INITIAL_PASSWORD = "12345678"


class Accounts:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.db_path = self.directory / "accounts.sqlite3"
        self.lock = threading.RLock()
        self.users = {}
        self.sessions = {}
        db = sqlite3.connect(self.db_path)
        try:
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS accounts (name TEXT PRIMARY KEY, salt BLOB, digest BLOB)")
                db.execute("BEGIN IMMEDIATE")
                issued = []
                for name in ROSTER:
                    row = db.execute("SELECT salt,digest FROM accounts WHERE name=?", (name,)).fetchone()
                    if row is None:
                        password = INITIAL_PASSWORD
                        salt = secrets.token_bytes(16)
                        row = salt, self.hash(password, salt)
                        db.execute("INSERT INTO accounts VALUES(?,?,?)", (name, *row))
                        issued.append(f"{name}\t{password}")
                    self.users[name] = row
                if issued:
                    with (self.directory / "首次登录.txt").open("a", encoding="utf-8") as stream:
                        stream.write("\n".join(issued) + "\n")
        finally:
            db.close()
        self._db_mtime_ns = self._mtime_ns()

    def _mtime_ns(self):
        try:
            return self.db_path.stat().st_mtime_ns
        except OSError:
            return 0

    def _sync_from_db(self):
        """Reload hashed credentials if accounts.sqlite3 was updated externally."""
        mtime = self._mtime_ns()
        if mtime == self._db_mtime_ns:
            return
        db = sqlite3.connect(self.db_path)
        try:
            for name, salt, digest in db.execute("SELECT name,salt,digest FROM accounts").fetchall():
                if name in ROSTER:
                    self.users[name] = (salt, digest)
        finally:
            db.close()
        self._db_mtime_ns = mtime

    @staticmethod
    def hash(password, salt):
        return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600000)

    def username(self, request, area):
        with self.lock:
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

    def _issue_session(self, request, area, name):
        now = time.monotonic()
        with self.lock:
            for key, (_, expiry) in list(self.sessions.items()):
                if expiry <= now:
                    self.sessions.pop(key, None)
            self.sessions.pop(request.cookies.get("battery_" + area), None)
            key = secrets.token_urlsafe(32)
            self.sessions[key] = (name, now + 28800)
        response = JSONResponse({"ok": True, "username": name}, headers=PRIVATE)
        response.set_cookie("battery_" + area, key, httponly=True, samesite="strict", max_age=28800,
                            secure=request.url.scheme == "https")
        return response

    def login(self, request, area, name, password):
        with self.lock:
            self._sync_from_db()
            row = self.users.get(name, self.users["analyst"])
            known = name in self.users
        if not hmac.compare_digest(self.hash(password, row[0]), row[1]) or not known or self.area(name) != area:
            raise HTTPException(401, "账号、密码或登录入口不正确。", headers=PRIVATE)
        return self._issue_session(request, area, name)

    def change_password(self, request, area, current_password, new_password):
        name = self.username(request, area)
        if not name or request.headers.get("authorization"):
            raise HTTPException(401, "请先登录后再修改密码。", headers=PRIVATE)
        if len(new_password) < 8 or len(new_password) > 256 or any(ch.isspace() for ch in new_password):
            raise HTTPException(422, "新密码需为 8 至 256 位且不含空白字符。", headers=PRIVATE)
        if new_password == current_password:
            raise HTTPException(422, "新密码不能与当前密码相同。", headers=PRIVATE)
        with self.lock:
            self._sync_from_db()
            row = self.users[name]
            if not hmac.compare_digest(self.hash(current_password, row[0]), row[1]):
                raise HTTPException(401, "当前密码不正确。", headers=PRIVATE)
            salt = secrets.token_bytes(16)
            digest = self.hash(new_password, salt)
            db = sqlite3.connect(self.db_path)
            try:
                with db:
                    db.execute("UPDATE accounts SET salt=?, digest=? WHERE name=?", (salt, digest, name))
            finally:
                db.close()
            self.users[name] = (salt, digest)
            self._db_mtime_ns = self._mtime_ns()
            for key, (owner_name, _) in list(self.sessions.items()):
                if owner_name == name:
                    self.sessions.pop(key, None)
        return self._issue_session(request, area, name)

    def logout(self, request, area):
        with self.lock:
            self.sessions.pop(request.cookies.get("battery_" + area), None)
        response = JSONResponse({"ok": True}, headers=PRIVATE)
        response.delete_cookie("battery_" + area)
        return response
