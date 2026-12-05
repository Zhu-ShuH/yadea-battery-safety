"""Transactional storage, replay, risk events, and case workflow."""

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from . import engine

SITES = [
    {"id": "north", "label": "城北服务站（模拟）"},
    {"id": "east", "label": "城东服务站（模拟）"},
    {"id": "south", "label": "城南服务站（模拟）"},
]
OUTCOMES = {"confirmed": "确认异常", "not_found": "未发现异常", "data_issue": "数据问题"}

OWNER_ROLE = "owner"
STAFF_ROLE = "staff"
SESSION_TTL_SECONDS = 2 * 60 * 60  # 演示会话有效期 2 小时

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS replays (
    id TEXT PRIMARY KEY, scenario TEXT NOT NULL, seed INTEGER NOT NULL,
    rule_version TEXT NOT NULL, status TEXT NOT NULL, speed INTEGER NOT NULL,
    completed_windows INTEGER NOT NULL DEFAULT 0, next_tick REAL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS packs (
    replay_id TEXT NOT NULL REFERENCES replays(id), battery_id TEXT NOT NULL,
    model TEXT NOT NULL, batch TEXT NOT NULL, firmware TEXT NOT NULL,
    PRIMARY KEY (replay_id, battery_id)
);
CREATE TABLE IF NOT EXISTS windows (
    replay_id TEXT NOT NULL, battery_id TEXT NOT NULL, idx INTEGER NOT NULL,
    feature TEXT NOT NULL, detector_state TEXT NOT NULL, good_streak INTEGER NOT NULL,
    valid INTEGER NOT NULL, mode TEXT NOT NULL,
    PRIMARY KEY (replay_id, battery_id, idx),
    FOREIGN KEY (replay_id, battery_id) REFERENCES packs(replay_id, battery_id)
);
CREATE TABLE IF NOT EXISTS samples (
    replay_id TEXT NOT NULL, battery_id TEXT NOT NULL, seq INTEGER NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (replay_id, battery_id, seq),
    FOREIGN KEY (replay_id, battery_id) REFERENCES packs(replay_id, battery_id)
);
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY, replay_id TEXT NOT NULL, battery_id TEXT NOT NULL,
    severity TEXT NOT NULL, status TEXT NOT NULL, episode_ended INTEGER NOT NULL DEFAULT 0,
    cause TEXT NOT NULL, trigger_window INTEGER NOT NULL, created_at TEXT NOT NULL,
    UNIQUE (replay_id, battery_id, trigger_window),
    FOREIGN KEY (replay_id, battery_id) REFERENCES packs(replay_id, battery_id)
);
CREATE INDEX IF NOT EXISTS battery_events ON events(replay_id, battery_id, status, episode_ended);
CREATE TABLE IF NOT EXISTS notifications (
    event_id TEXT NOT NULL REFERENCES events(id), severity TEXT NOT NULL,
    window_index INTEGER NOT NULL, ts TEXT NOT NULL,
    PRIMARY KEY (event_id, severity)
);
CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY, event_id TEXT NOT NULL UNIQUE REFERENCES events(id), status TEXT NOT NULL,
    site TEXT, outcome TEXT, evidence TEXT, measure TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ticket_history (
    id INTEGER PRIMARY KEY, ticket_id TEXT NOT NULL REFERENCES tickets(id),
    request_id TEXT NOT NULL, action TEXT NOT NULL, ts TEXT NOT NULL, detail TEXT NOT NULL,
    request_body TEXT NOT NULL, UNIQUE (ticket_id, request_id)
);
CREATE TABLE IF NOT EXISTS signals (
    id TEXT PRIMARY KEY, replay_id TEXT NOT NULL REFERENCES replays(id),
    batch TEXT NOT NULL, baseline_batch TEXT NOT NULL, difference REAL NOT NULL,
    status TEXT NOT NULL, event_ids TEXT NOT NULL, ticket_ids TEXT NOT NULL,
    UNIQUE (replay_id, batch)
);
CREATE TABLE IF NOT EXISTS improvements (
    id TEXT PRIMARY KEY, signal_id TEXT NOT NULL REFERENCES signals(id),
    hypothesis TEXT NOT NULL, owner TEXT NOT NULL, action TEXT NOT NULL,
    result TEXT NOT NULL, comparison TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE, role TEXT NOT NULL,
    display_name TEXT NOT NULL, password_hash TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL, expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bindings (
    user_id TEXT NOT NULL REFERENCES users(id), battery_id TEXT NOT NULL,
    created_at TEXT NOT NULL, PRIMARY KEY (user_id, battery_id)
);
"""


class StoreError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def new_id(prefix):
    return f"{prefix}-{uuid4().hex[:10].upper()}"


def hash_password(password: str) -> str:
    """Deterministic salted hash for the demo's built-in accounts.

    竞赛演示不使用外部身份服务；密码仅用于本地演示账号，采用 PBKDF2 派生，
    盐随机生成并与哈希一并保存。真实部署应替换为企业身份服务。
    """
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, expected = stored.split("$", 1)
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return secrets.compare_digest(digest.hex(), expected)


class Store:
    def __init__(self, path, *, bootstrap=True):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(SCHEMA)
        self._bootstrap_users()
        if bootstrap and not self.db.execute("SELECT 1 FROM replays LIMIT 1").fetchone():
            initial = self.create_replay("fleet", engine.DEFAULT_SEED)
            for _ in range(3):
                self.control(initial["id"], "step")

    def close(self):
        with self.lock:
            self.db.close()

    # ---- 鉴权与会话（演示账号，真实部署换企业身份服务） ----

    def _bootstrap_users(self):
        """首次建库时写入演示账号：车主 owner01/owner02，员工 staff01。"""
        with self.lock, self.db:
            if self.db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                return
            demo_users = [
                ("owner01", OWNER_ROLE, "车主甲", "yadea-owner-01"),
                ("owner02", OWNER_ROLE, "车主乙", "yadea-owner-02"),
                ("staff01", STAFF_ROLE, "售后专员", "yadea-staff-01"),
            ]
            now_ = now()
            self.db.executemany(
                "INSERT INTO users(id,username,role,display_name,password_hash,created_at) VALUES (?,?,?,?,?,?)",
                [(new_id("US"), u, r, d, hash_password(p), now_) for u, r, d, p in demo_users],
            )

    def _demo_password(self, username):
        """演示账号默认密码（便于验收演示，真实部署不采用）。"""
        return {"owner01": "yadea-owner-01", "owner02": "yadea-owner-02", "staff01": "yadea-staff-01"}.get(username)

    def login(self, username, password):
        with self.lock, self.db:
            row = self.db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
            if row is None or not verify_password(password, row["password_hash"]):
                raise StoreError(401, "用户名或密码错误")
            token = secrets.token_urlsafe(32)
            expires = datetime.now(timezone.utc) + timedelta(seconds=SESSION_TTL_SECONDS)
            self.db.execute(
                "INSERT INTO sessions(token,user_id,created_at,expires_at) VALUES (?,?,?,?)",
                (token, row["id"], now(), expires.isoformat(timespec="seconds")),
            )
            return {
                "token": token,
                "user": {"id": row["id"], "username": row["username"], "role": row["role"],
                         "display_name": row["display_name"]},
            }

    def logout(self, token):
        with self.lock, self.db:
            self.db.execute("DELETE FROM sessions WHERE token=?", (token,))

    def _session_user(self, token):
        """校验会话，返回用户行；无会话或已过期抛出 401。"""
        with self.lock:
            row = self.db.execute(
                """SELECT u.*, s.expires_at FROM sessions s JOIN users u ON u.id=s.user_id
                   WHERE s.token=?""", (token,),
            ).fetchone()
            if row is None:
                raise StoreError(401, "未登录或会话已失效")
            if row["expires_at"] < datetime.now(timezone.utc).isoformat(timespec="seconds"):
                self.db.execute("DELETE FROM sessions WHERE token=?", (token,))
                raise StoreError(401, "会话已过期，请重新登录")
            return dict(row)

    def bind_device(self, user_id, battery_id, replay_id=None):
        """车主绑定设备：验证电池存在于指定回放，再写入绑定关系。"""
        with self.lock, self.db:
            if not self.db.execute(
                "SELECT 1 FROM packs WHERE battery_id=? AND (? IS NULL OR replay_id=?)",
                (battery_id, replay_id, replay_id),
            ).fetchone():
                raise StoreError(404, "未找到该电池")
            self.db.execute(
                "INSERT OR IGNORE INTO bindings(user_id,battery_id,created_at) VALUES (?,?,?)",
                (user_id, battery_id, now()),
            )

    def list_bindings(self, user_id):
        with self.lock:
            rows = self.db.execute(
                "SELECT battery_id FROM bindings WHERE user_id=? ORDER BY battery_id", (user_id,)
            ).fetchall()
            return [row["battery_id"] for row in rows]

    def ensure_binding(self, user_id, battery_id):
        """越权访问校验：非本人绑定设备返回 404（不暴露设备是否存在）。"""
        with self.lock:
            if not self.db.execute(
                "SELECT 1 FROM bindings WHERE user_id=? AND battery_id=?", (user_id, battery_id)
            ).fetchone():
                raise StoreError(404, "未找到该电池")

    def model_settings(self):
        with self.lock:
            row = self.db.execute("SELECT value FROM settings WHERE key='model'").fetchone()
            return json.loads(row["value"]) if row else None

    def save_model_settings(self, fields):
        with self.lock, self.db:
            self.db.execute(
                """INSERT INTO settings(key,value) VALUES ('model',?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                (encode(fields),),
            )

    def _one(self, sql, args=(), message="记录不存在"):
        row = self.db.execute(sql, args).fetchone()
        if row is None:
            raise StoreError(404, message)
        return dict(row)

    def _latest(self, replay_id=None):
        if replay_id:
            return self._one("SELECT * FROM replays WHERE id=?", (replay_id,), "回放不存在")
        return self._one("SELECT * FROM replays ORDER BY rowid DESC LIMIT 1", message="尚无回放")

    @staticmethod
    def _public_replay(row):
        public = {key: value for key, value in row.items() if key != "next_tick"}
        return {**public, "total_windows": engine.TOTAL_WINDOWS, "window_seconds": engine.WINDOW_SECONDS}

    def create_replay(self, scenario, seed):
        if scenario not in engine.SCENARIOS:
            raise StoreError(422, "未知仿真场景")
        replay_id = new_id("RP")
        with self.lock, self.db:
            self.db.execute("UPDATE replays SET status='paused',next_tick=NULL WHERE status='running'")
            self.db.execute(
                """INSERT INTO replays(id,scenario,seed,rule_version,status,speed,created_at)
                   VALUES (?,?,?,?,'paused',10,?)""",
                (replay_id, scenario, seed, engine.DEFAULT_RULE, now()),
            )
            self.db.executemany(
                "INSERT INTO packs(replay_id,battery_id,model,batch,firmware) VALUES (?,?,?,?,?)",
                [(replay_id, p["battery_id"], p["model"], p["batch"], p["firmware"])
                 for p in engine.packs(scenario)],
            )
            return self._public_replay(self._latest(replay_id))

    def control(self, replay_id, action, speed=None):
        with self.lock, self.db:
            replay = self._latest(replay_id)
            if replay["status"] == "complete":
                if action not in {"pause", "speed"}:
                    raise StoreError(409, "回放已结束，请载入新场景")
                return self._public_replay(replay)
            if action == "speed":
                first_tick = time.time() + engine.WINDOW_SECONDS / speed
                self.db.execute(
                    "UPDATE replays SET speed=?,next_tick=? WHERE id=?",
                    (speed, first_tick if replay["status"] == "running" else None, replay_id),
                )
            elif action == "pause":
                self.db.execute("UPDATE replays SET status='paused',next_tick=NULL WHERE id=?", (replay_id,))
            elif action in {"start", "resume"}:
                if replay["status"] != "running":
                    self.db.execute("UPDATE replays SET status='paused',next_tick=NULL WHERE status='running'")
                    self.db.execute(
                        "UPDATE replays SET status='running',next_tick=? WHERE id=?", (time.time(), replay_id)
                    )
            elif action == "step":
                if replay["status"] == "running":
                    raise StoreError(409, "请先暂停回放")
                self._advance(replay)
            return self._public_replay(self._latest(replay_id))

    def tick(self):
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT * FROM replays WHERE status='running' AND next_tick <= ? LIMIT 1", (time.time(),)
            ).fetchone()
            if row:
                self._advance(dict(row))

    def _advance(self, replay):
        replay_id = replay["id"]
        idx = replay["completed_windows"]
        rows = self.db.execute("SELECT battery_id FROM packs WHERE replay_id=? ORDER BY battery_id", (replay_id,))
        for pack in rows.fetchall():
            battery_id = pack["battery_id"]
            prev = self.db.execute(
                """SELECT detector_state,good_streak FROM windows
                   WHERE replay_id=? AND battery_id=? AND idx=?""",
                (replay_id, battery_id, idx - 1),
            ).fetchone()
            feature, samples, detector, signal = engine.evaluate_window(
                replay["scenario"], replay["seed"], battery_id, idx,
                json.loads(prev["detector_state"]) if prev else None, replay["rule_version"],
            )
            calm = (feature["valid"] and feature["mode"] == "charge"
                    and feature["slope"] is not None and feature["spread"] is not None
                    and feature["slope"] <= feature["slope_limit"] and feature["spread"] <= feature["spread_limit"])
            streak = (prev["good_streak"] if prev else 0) + 1 if calm else 0
            self.db.execute(
                """INSERT INTO windows(replay_id,battery_id,idx,feature,detector_state,good_streak,valid,mode)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (replay_id, battery_id, idx, encode(feature), encode(detector), streak, int(feature["valid"]), feature["mode"]),
            )
            self.db.executemany(
                "INSERT INTO samples(replay_id,battery_id,seq,payload) VALUES (?,?,?,?)",
                [(replay_id, battery_id, s["seq"], encode(s)) for s in samples],
            )
            if signal:
                self._record_signal(replay_id, battery_id, feature, signal, samples[-1]["ts"])
            if streak >= 3:
                self.db.execute(
                    """UPDATE events SET episode_ended=1,
                       status=CASE WHEN severity='yellow' AND id NOT IN (SELECT event_id FROM tickets)
                                   THEN 'resolved' ELSE status END
                       WHERE replay_id=? AND battery_id=? AND episode_ended=0""",
                    (replay_id, battery_id),
                )
        completed = idx + 1
        status = "complete" if completed >= engine.TOTAL_WINDOWS else replay["status"]
        next_tick = time.time() + engine.WINDOW_SECONDS / replay["speed"] if status == "running" else None
        self.db.execute(
            "UPDATE replays SET completed_windows=?,status=?,next_tick=? WHERE id=?",
            (completed, status, next_tick, replay_id),
        )
        self._refresh_signals(replay_id)

    def _record_signal(self, replay_id, battery_id, feature, severity, ts):
        previous = self.db.execute(
            """SELECT id,severity,status FROM events WHERE replay_id=? AND battery_id=?
               AND episode_ended=0 ORDER BY trigger_window DESC LIMIT 1""",
            (replay_id, battery_id),
        ).fetchone()
        idx = feature["window_index"]
        if previous is None:
            event_id = new_id("EV")
            self.db.execute(
                """INSERT INTO events(id,replay_id,battery_id,severity,status,cause,trigger_window,created_at)
                   VALUES (?,?,?,?,'active',?,?,?)""",
                (event_id, replay_id, battery_id, severity, self._cause(feature, severity), idx, ts),
            )
        elif previous["severity"] == "yellow" and severity == "red":
            event_id = previous["id"]
            self.db.execute(
                "UPDATE events SET severity='red',status='active',cause='charge_dual_signal',trigger_window=? WHERE id=?",
                (idx, event_id),
            )
            ticket = self.db.execute("SELECT id,status FROM tickets WHERE event_id=?", (event_id,)).fetchone()
            if ticket and ticket["status"] == "closed":
                self.db.execute(
                    "UPDATE tickets SET status='pending',site=NULL,outcome=NULL,evidence=NULL,measure=NULL WHERE id=?",
                    (ticket["id"],),
                )
                self._history(ticket["id"], f"upgrade-{idx}", "reopen", "升级为红警，重新进入待核查队列")
        else:
            return
        self.db.execute(
            "INSERT INTO notifications(event_id,severity,window_index,ts) VALUES (?,?,?,?)",
            (event_id, severity, idx, ts),
        )
        if severity == "red":
            self._ensure_ticket(event_id, "红警触发待核查工单")

    @staticmethod
    def _cause(feature, severity):
        confirmed = feature["confirmed_reason_codes"]
        if severity == "red" or len(confirmed) == 2:
            return "charge_dual_signal"
        return "charge_temperature" if "temperature_rise" in confirmed else "charge_voltage_spread"

    def state(self, battery_id=None, replay_id=None):
        with self.lock:
            replay = self._latest(replay_id)
            run = replay["id"]
            rows = self.db.execute(
                """SELECT p.*, w.valid, w.feature
                   FROM packs p LEFT JOIN windows w
                   ON w.replay_id=p.replay_id AND w.battery_id=p.battery_id AND w.idx=?
                   WHERE p.replay_id=? ORDER BY p.battery_id""",
                (replay["completed_windows"] - 1, run),
            ).fetchall()
            active = self.db.execute(
                """SELECT battery_id,id,severity FROM events WHERE replay_id=?
                   AND (status='active' OR (severity='red' AND episode_ended=0))
                   ORDER BY CASE severity WHEN 'red' THEN 0 ELSE 1 END, trigger_window DESC""",
                (run,),
            ).fetchall()
            selected_id = battery_id or rows[0]["battery_id"]
            active_by_pack = {}
            for event in active:
                active_by_pack.setdefault(event["battery_id"], event)
            packs = []
            selected = None
            for row in rows:
                event = active_by_pack.get(row["battery_id"])
                pack = {key: row[key] for key in ("battery_id", "model", "batch", "firmware")}
                pack["severity"] = event["severity"] if event else "normal"
                pack["data_status"] = "waiting" if row["valid"] is None else ("valid" if row["valid"] else "insufficient")
                packs.append(pack)
                if pack["battery_id"] == selected_id:
                    selected = {**pack, "latest": json.loads(row["feature"]) if row["feature"] else None}
            if selected is None:
                raise StoreError(404, "当前回放中找不到电池")
            windows = self.db.execute(
                "SELECT feature FROM windows WHERE replay_id=? AND battery_id=? ORDER BY idx", (run, selected_id)
            )
            samples = self.db.execute(
                "SELECT payload FROM samples WHERE replay_id=? AND battery_id=? ORDER BY seq", (run, selected_id)
            )
            alerts = self.db.execute(
                """SELECT n.* FROM notifications n JOIN events e ON e.id=n.event_id
                   WHERE e.replay_id=? AND e.battery_id=? ORDER BY n.window_index DESC""",
                (run, selected_id),
            ).fetchall()
            latest = active_by_pack.get(selected_id)
            current_id = latest["id"] if latest else (alerts[0]["event_id"] if alerts else None)
            ticket = self.db.execute("SELECT id,status FROM tickets WHERE event_id=?", (current_id,)).fetchone()
            selected.update(windows=[json.loads(r["feature"]) for r in windows],
                            samples=[json.loads(r["payload"]) for r in samples],
                            alerts=[dict(r) for r in alerts],
                            current_event_id=current_id, ticket_id=ticket["id"] if ticket else None,
                            ticket_status=ticket["status"] if ticket else None)
            count_open = self.db.execute(
                """SELECT count(*) FROM tickets t JOIN events e ON e.id=t.event_id
                   WHERE e.replay_id=? AND t.status!='closed'""", (run,)
            ).fetchone()[0]
            signal_count = self.db.execute(
                "SELECT count(*) FROM signals WHERE replay_id=? AND status='investigate'", (run,)
            ).fetchone()[0]
            return {
                "replay": self._public_replay(replay),
                "scenarios": [{"id": key, "label": label} for key, label in engine.SCENARIOS.items()],
                "packs": packs, "selected": selected,
                "counts": {"batteries": len(packs), "yellow": sum(p["severity"] == "yellow" for p in packs),
                           "red": sum(p["severity"] == "red" for p in packs), "open_tickets": count_open,
                           "signals": signal_count},
                "notifications": [dict(r) for r in alerts],
            }

    def event(self, event_id):
        with self.lock:
            event = self._one(
                """SELECT e.*,p.model,p.batch,p.firmware,t.id AS ticket_id
                   FROM events e JOIN packs p ON p.replay_id=e.replay_id AND p.battery_id=e.battery_id
                   LEFT JOIN tickets t ON t.event_id=e.id WHERE e.id=?""",
                (event_id,), "风险事件不存在",
            )
            idx = event["trigger_window"]
            rows = self.db.execute(
                """SELECT feature,idx FROM windows WHERE replay_id=? AND battery_id=?
                   AND idx BETWEEN ? AND ? ORDER BY idx""",
                (event["replay_id"], event["battery_id"], max(0, idx - 3), idx + 3),
            ).fetchall()
            event["windows"] = [json.loads(r["feature"]) for r in rows]
            event["trigger"] = next(json.loads(r["feature"]) for r in rows if r["idx"] == idx)
            event["mode"] = event["trigger"]["mode"]
            event["timeline"] = [dict(r) for r in self.db.execute(
                "SELECT severity,window_index,ts FROM notifications WHERE event_id=? ORDER BY window_index", (event_id,)
            )]
            return event

    def _history(self, ticket_id, request_id, action, detail, body=None):
        self.db.execute(
            """INSERT INTO ticket_history(ticket_id,request_id,action,ts,detail,request_body)
               VALUES (?,?,?,?,?,?)""",
            (ticket_id, request_id, action, now(), detail, encode(body or {})),
        )

    def _ensure_ticket(self, event_id, detail):
        existing = self.db.execute("SELECT id FROM tickets WHERE event_id=?", (event_id,)).fetchone()
        if existing:
            return existing["id"]
        ticket_id = new_id("WO")
        self.db.execute(
            "INSERT INTO tickets(id,event_id,status,created_at) VALUES (?,?,'pending',?)", (ticket_id, event_id, now())
        )
        self._history(ticket_id, "created", "create", detail)
        return ticket_id

    def request_ticket(self, event_id):
        with self.lock, self.db:
            event = self._one("SELECT * FROM events WHERE id=?", (event_id,), "风险事件不存在")
            if event["status"] != "active":
                existing = self.db.execute("SELECT id FROM tickets WHERE event_id=?", (event_id,)).fetchone()
                if existing:
                    return self._ticket(existing["id"])
                raise StoreError(409, "该风险事件已恢复")
            return self._ticket(self._ensure_ticket(event_id, "用户提交核查请求"))

    def _ticket(self, ticket_id):
        row = self._one(
            """SELECT t.*,e.battery_id,e.severity,e.replay_id,p.batch
               FROM tickets t JOIN events e ON e.id=t.event_id JOIN packs p
               ON e.replay_id=p.replay_id AND e.battery_id=p.battery_id WHERE t.id=?""",
            (ticket_id,), "工单不存在",
        )
        row["history"] = [dict(r) for r in self.db.execute(
            "SELECT action,ts,detail FROM ticket_history WHERE ticket_id=? ORDER BY id", (ticket_id,)
        )]
        return row

    def tickets(self, replay_id=None):
        with self.lock:
            run = self._latest(replay_id)["id"]
            ids = self.db.execute(
                """SELECT t.id FROM tickets t JOIN events e ON e.id=t.event_id
                   WHERE e.replay_id=? ORDER BY CASE t.status WHEN 'closed' THEN 1 ELSE 0 END, t.rowid""", (run,)
            ).fetchall()
            return {"tickets": [self._ticket(row["id"]) for row in ids], "sites": SITES}

    def ticket_action(self, ticket_id, body):
        with self.lock, self.db:
            row = self._ticket(ticket_id)
            request_id = body["request_id"]
            body = {key: value for key, value in body.items() if key != "request_id"}
            if "action" not in body:
                raise StoreError(422, "缺少工单动作")
            prior = self.db.execute(
                "SELECT request_body FROM ticket_history WHERE ticket_id=? AND request_id=?", (ticket_id, request_id)
            ).fetchone()
            if prior:
                if prior["request_body"] != encode(body):
                    raise StoreError(409, "该请求 ID 已用于不同操作")
                return row
            action = body["action"]
            expected = {"assign": "pending", "review": "assigned", "close": "reviewed"}[action]
            if row["status"] != expected:
                raise StoreError(409, "工单状态已变化，请刷新后重试")
            if action == "assign":
                site = next((s for s in SITES if s["id"] == body.get("site")), None)
                if site is None:
                    raise StoreError(422, "请选择模拟网点")
                self.db.execute("UPDATE tickets SET status='assigned',site=? WHERE id=?", (site["id"], ticket_id))
                detail = f"指派至{site['label']}"
            elif action == "review":
                outcome = OUTCOMES.get(body.get("outcome"))
                evidence = (body.get("evidence") or "").strip()
                measure = (body.get("measure") or "").strip()
                if outcome is None or not evidence or not measure:
                    raise StoreError(422, "请完整填写核查结果、检测证据和处理措施")
                self.db.execute(
                    "UPDATE tickets SET status='reviewed',outcome=?,evidence=?,measure=? WHERE id=?",
                    (body["outcome"], evidence, measure, ticket_id),
                )
                detail = f"{outcome}｜{evidence}｜{measure}"
            else:
                self.db.execute("UPDATE tickets SET status='closed' WHERE id=?", (ticket_id,))
                self.db.execute("UPDATE events SET status='resolved' WHERE id=?", (row["event_id"],))
                detail = "负责人确认核查记录并结案"
            self._history(ticket_id, request_id, action, detail, body)
            return self._ticket(ticket_id)

    def _batches(self, run):
        packs = self.db.execute(
            """SELECT p.*, COUNT(w.idx) AS valid_windows FROM packs p
               LEFT JOIN windows w ON w.replay_id=p.replay_id AND w.battery_id=p.battery_id
               AND w.valid=1 AND w.mode='charge' WHERE p.replay_id=? GROUP BY p.battery_id ORDER BY p.battery_id""",
            (run,),
        ).fetchall()
        events = self.db.execute(
            """SELECT e.id,e.battery_id,t.id AS ticket_id,t.outcome FROM events e
               LEFT JOIN tickets t ON t.event_id=e.id
               WHERE e.replay_id=? AND e.severity='red' AND e.cause='charge_dual_signal'
               ORDER BY e.battery_id,e.trigger_window""", (run,)
        ).fetchall()
        batches = {}
        for p in packs:
            batch = batches.setdefault(p["batch"], {"batch": p["batch"], "total": 0, "pack_ids": [],
                                                     "affected_packs": [], "confirmed_packs": [],
                                                     "event_ids": [], "ticket_ids": []})
            batch["total"] += 1
            if p["valid_windows"] >= 5:
                batch["pack_ids"].append(p["battery_id"])
        for e in events:
            batch = next((b for b in batches.values() if e["battery_id"] in b["pack_ids"]), None)
            if batch:
                if e["battery_id"] not in batch["affected_packs"]:
                    batch["affected_packs"].append(e["battery_id"])
                if e["outcome"] == "confirmed" and e["battery_id"] not in batch["confirmed_packs"]:
                    batch["confirmed_packs"].append(e["battery_id"])
                batch["event_ids"].append(e["id"])
                if e["ticket_id"]:
                    batch["ticket_ids"].append(e["ticket_id"])
        for batch in batches.values():
            batch["observed"] = len(batch["pack_ids"])
            batch["affected"] = len(batch["affected_packs"])
            batch["confirmed"] = len(batch["confirmed_packs"])
            batch["rate"] = batch["affected"] / batch["observed"] if batch["observed"] else None
        return packs, list(batches.values())

    def _refresh_signals(self, run):
        _, batches = self._batches(run)
        if len(batches) != 2:
            return
        for batch, reference in (batches, batches[::-1]):
            rate_difference = ((batch["rate"] or 0) - (reference["rate"] or 0))
            qualifies = (min(batch["observed"], reference["observed"]) >= 10
                         and batch["affected"] >= 3 and round(rate_difference, 10) >= 0.10)
            if qualifies:
                self.db.execute(
                    """INSERT INTO signals(id,replay_id,batch,baseline_batch,difference,status,event_ids,ticket_ids)
                       VALUES (?,?,?,?,?,'investigate',?,?) ON CONFLICT(replay_id,batch) DO UPDATE SET
                       difference=excluded.difference,status=excluded.status,event_ids=excluded.event_ids,
                       ticket_ids=excluded.ticket_ids""",
                    (new_id("QS"), run, batch["batch"], reference["batch"], rate_difference,
                     encode(batch["event_ids"]), encode(batch["ticket_ids"])),
                )
            else:
                self.db.execute(
                    "UPDATE signals SET status='monitoring',difference=? WHERE replay_id=? AND batch=?",
                    (rate_difference, run, batch["batch"]),
                )

    def quality(self, replay_id=None):
        with self.lock:
            replay = self._latest(replay_id)
            packs, batches = self._batches(replay["id"])
            signals = [self._signal_to_public(r) for r in self.db.execute(
                "SELECT * FROM signals WHERE replay_id=? ORDER BY batch", (replay["id"],)
            )]
            return {"model": packs[0]["model"], "firmware": packs[0]["firmware"], "mode": "charge",
                    "observed_window_range": [0, replay["completed_windows"]], "batches": batches,
                    "signals": signals}

    @staticmethod
    def _signal_to_public(row):
        return {**row, "event_ids": json.loads(row["event_ids"]), "ticket_ids": json.loads(row["ticket_ids"])}

    def _improvement(self, id_):
        row = self._one(
            """SELECT i.*,s.batch,s.event_ids,s.ticket_ids
               FROM improvements i JOIN signals s ON s.id=i.signal_id WHERE i.id=?""",
            (id_,), "改进单不存在",
        )
        return {**self._signal_to_public(row), "comparison": json.loads(row["comparison"])}

    def improvements(self, replay_id=None):
        with self.lock:
            run = self._latest(replay_id)["id"]
            ids = self.db.execute(
                """SELECT i.id FROM improvements i JOIN signals s ON s.id=i.signal_id
                   WHERE s.replay_id=? ORDER BY i.rowid DESC""", (run,)
            ).fetchall()
            return {"improvements": [self._improvement(row["id"]) for row in ids]}

    def create_improvement(self, data):
        with self.lock, self.db:
            self._one("SELECT * FROM signals WHERE id=?", (data["signal_id"],), "批次线索不存在")
            id_ = new_id("CI")
            self.db.execute(
                """INSERT INTO improvements(id,signal_id,hypothesis,owner,action,result,created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (id_, data["signal_id"], data["hypothesis"], data["owner"], data["action"], data["result"], now()),
            )
            return self._improvement(id_)

    def update_improvement(self, id_, changes):
        with self.lock, self.db:
            item = self._improvement(id_)
            data = {**item, **changes}
            self.db.execute(
                "UPDATE improvements SET hypothesis=?,owner=?,action=?,result=? WHERE id=?",
                (data["hypothesis"], data["owner"], data["action"], data["result"], id_),
            )
            return self._improvement(id_)

    def comparison_input(self, id_):
        with self.lock:
            return self._one(
                """SELECT r.scenario,r.seed FROM improvements i JOIN signals s ON s.id=i.signal_id
                   JOIN replays r ON r.id=s.replay_id WHERE i.id=?""", (id_,), "改进单不存在"
            )

    def save_comparison(self, id_, results):
        with self.lock, self.db:
            self.db.execute("UPDATE improvements SET comparison=? WHERE id=?", (encode(results), id_))
            return self._improvement(id_)
