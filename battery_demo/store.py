"""Transactional storage, replay, risk events, and case workflow."""

import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from . import aging, aging_sim, engine, prediction, riding

SITES = (
    {"id": "north", "label": "城北服务站（模拟）"},
    {"id": "east", "label": "城东服务站（模拟）"},
    {"id": "south", "label": "城南服务站（模拟）"},
)
OUTCOMES = {"confirmed": "确认异常", "not_found": "未发现异常", "data_issue": "数据问题"}
OWNER_PROGRESS = {"create": "pending", "reopen": "pending", "assign": "assigned",
                  "review": "reviewed", "close": "closed"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS aging_history (
    seed INTEGER NOT NULL, battery_id TEXT NOT NULL, observations TEXT NOT NULL,
    PRIMARY KEY(seed,battery_id)
);
CREATE TABLE IF NOT EXISTS owner_feedback (
    id TEXT PRIMARY KEY, battery_id TEXT NOT NULL, request_id TEXT NOT NULL, category TEXT NOT NULL,
    urgency TEXT NOT NULL, description TEXT NOT NULL, contact TEXT NOT NULL, snapshot TEXT NOT NULL,
    created_at TEXT NOT NULL, reply TEXT NOT NULL DEFAULT '', UNIQUE(battery_id,request_id)
);
CREATE TABLE IF NOT EXISTS owner_rides (id TEXT PRIMARY KEY, battery_id TEXT NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS owner_ride_pack ON owner_rides(battery_id);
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
        with self.db:
            self._provision_aging_history()
        if bootstrap and not self.db.execute("SELECT 1 FROM replays LIMIT 1").fetchone():
            initial = self.create_replay("fleet", engine.DEFAULT_SEED)
            for _ in range(3):
                self.control(initial["id"], "step")

    def _provision_aging_history(self, replay_id=None):
        query = """SELECT DISTINCT r.seed,p.battery_id FROM packs p JOIN replays r ON r.id=p.replay_id
                   LEFT JOIN aging_history h ON h.seed=r.seed AND h.battery_id=p.battery_id
                   WHERE h.seed IS NULL"""
        params = ()
        if replay_id is not None:
            query += " AND r.id=?"
            params = (replay_id,)
        for seed, battery in self.db.execute(query, params).fetchall():
            history = aging_sim.AgingCell(f"replay/{seed}/{battery}").observed_history()
            self.db.execute("INSERT OR IGNORE INTO aging_history VALUES(?,?,?)", (seed,battery,encode(history)))

    def close(self):
        with self.lock:
            self.db.close()

    def ticket_access_mode(self, configured=None):
        """Persist the strongest configured access mode across restarts."""
        with self.lock, self.db:
            if configured:
                self.db.execute(
                    """INSERT INTO settings(key,value) VALUES ('ticket_access_enabled',?)
                       ON CONFLICT(key) DO UPDATE SET value='roles'
                       WHERE excluded.value='roles' AND settings.value!='roles'""", (configured,)
                )
            row = self.db.execute("SELECT value FROM settings WHERE key='ticket_access_enabled'").fetchone()
            return row["value"] if row else None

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

    def _require_current_replay(self, expected_id):
        # Reserve the writer before comparing so another service cannot switch
        # replays between this check and the requested mutation.
        if not self.db.in_transaction:
            self.db.execute("BEGIN IMMEDIATE")
        if self._latest()["id"] != expected_id:
            raise StoreError(409, "当前回放已切换，请核对最新回放后重试")

    def create_replay(self, scenario, seed, *, expected_current_id=None):
        if scenario not in engine.SCENARIOS:
            raise StoreError(422, "未知仿真场景")
        replay_id = new_id("RP")
        with self.lock, self.db:
            if expected_current_id is not None:
                self._require_current_replay(expected_current_id)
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
            self._provision_aging_history(replay_id)
            return self._public_replay(self._latest(replay_id))

    def control(self, replay_id, action, speed=None, *, current_only=False):
        with self.lock, self.db:
            if current_only:
                self._require_current_replay(replay_id)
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

    def prediction(self, replay_id, battery_id, *, as_of_window=None):
        """Score only committed evidence at the selected window (zero-based)."""
        with self.lock:
            # SQLite starts a read snapshot at the first SELECT. A savepoint
            # keeps it across queries and also works inside an existing transaction.
            self.db.execute("SAVEPOINT read_prediction")
            try:
                replay = self._one("SELECT completed_windows FROM replays WHERE id=?",
                                   (replay_id,), "回放不存在")
                self._one("SELECT battery_id FROM packs WHERE replay_id=? AND battery_id=?",
                          (replay_id, battery_id), "当前回放中找不到电池")
                latest = replay["completed_windows"] - 1
                if as_of_window is not None and (type(as_of_window) is not int or not 0 <= as_of_window <= latest):
                    raise StoreError(422, "请选择当前回放已提交的窗口（从 0 开始）")
                index = latest if as_of_window is None else as_of_window
                size = engine.WINDOW_SECONDS
                # Notifications retain the original alert time after a ticket is
                # closed or the event is resolved. Later alerts cannot affect a backfill.
                first_red = self.db.execute(
                    """SELECT MIN(n.window_index) FROM notifications n JOIN events e ON e.id=n.event_id
                       WHERE e.replay_id=? AND e.battery_id=? AND n.severity='red' AND n.window_index<=?""",
                    (replay_id, battery_id, index),
                ).fetchone()[0]
                rows = self.db.execute(
                    """SELECT w.idx,w.valid,w.mode,w.feature,
                              (SELECT COUNT(*) FROM samples s WHERE s.replay_id=w.replay_id
                               AND s.battery_id=w.battery_id AND s.seq>=w.idx*?
                               AND s.seq<(w.idx+1)*?) AS frame_count
                       FROM windows w WHERE w.replay_id=? AND w.battery_id=? AND w.idx BETWEEN ? AND ?""",
                    (size, size, replay_id, battery_id, max(0, index - 2), index),
                ).fetchall()
                sample = self.db.execute(
                    """SELECT seq,payload FROM samples WHERE replay_id=? AND battery_id=?
                       AND seq>=? AND seq<? ORDER BY seq DESC LIMIT 1""",
                    (replay_id, battery_id, index * size, (index + 1) * size),
                ).fetchone()
            finally:
                self.db.execute("RELEASE read_prediction")
        return prediction.build_prediction(replay_id, battery_id, index, {r["idx"]: r for r in rows},
                                           sample, first_red)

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
                   AND (episode_ended=0 OR (severity='red' AND status='active'))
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
            measured = self.db.execute("SELECT observations FROM aging_history WHERE seed=? AND battery_id=?",
                                       (replay["seed"], selected_id)).fetchone()
            health = aging.forecast(json.loads(measured[0])) if measured else {"status":"unavailable"}
            selected["capacity_health"] = {k: health.get(k) for k in ("status","soh","months","end_soh")}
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

    def workbench_state(self, battery_id, replay_id, *, site=None, controls=False):
        """The business workbenches need replay context but no fleet telemetry."""
        with self.lock:
            if site and (battery_id or replay_id):
                self._one(
                    """SELECT 1 FROM tickets t JOIN events e ON e.id=t.event_id WHERE t.site=?
                       AND (? IS NULL OR e.replay_id=?) AND (? IS NULL OR e.battery_id=?)
                       LIMIT 1""", (site, replay_id, replay_id, battery_id, battery_id), "回放或电池不可见",
                )
            replay = self._public_replay(self._latest(replay_id))
            if not controls:
                replay = {k: replay[k] for k in ("id", "status", "completed_windows", "total_windows", "window_seconds")}
            return {
                "replay": replay, "packs": [], "selected": None, "notifications": [], "counts": {},
                "scenarios": [{"id": key, "label": label} for key, label in engine.SCENARIOS.items()] if controls else [],
                "model_available": False,
            }

    def event(self, event_id, *, site=None):
        with self.lock:
            event = self._one(
                """SELECT e.*,p.model,p.batch,p.firmware,t.id AS ticket_id
                   FROM events e JOIN packs p ON p.replay_id=e.replay_id AND p.battery_id=e.battery_id
                   LEFT JOIN tickets t ON t.event_id=e.id WHERE e.id=? AND (? IS NULL OR t.site=?)""",
                (event_id, site, site), "风险事件不存在",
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
        ticket_id = new_id("WO")
        inserted = self.db.execute(
            """INSERT INTO tickets(id,event_id,status,created_at) VALUES (?,?,'pending',?)
               ON CONFLICT(event_id) DO NOTHING""", (ticket_id, event_id, now())
        )
        if inserted.rowcount == 0:
            return self._one("SELECT id FROM tickets WHERE event_id=?", (event_id,))["id"]
        self._history(ticket_id, "created", "create", detail)
        return ticket_id

    def _request_ticket_id(self, event_id, battery_ids=None):
        # Reserve the writer before checking event status. Other connections can
        # advance the replay, resolve an event, or request this same ticket.
        if not self.db.in_transaction:
            self.db.execute("BEGIN IMMEDIATE")
        sql = """SELECT e.status,t.id AS ticket_id FROM events e
                 LEFT JOIN tickets t ON t.event_id=e.id WHERE e.id=?"""
        args = [event_id]
        if battery_ids is not None:
            if not battery_ids:
                raise StoreError(404, "风险事件不存在")
            sql += " AND e.battery_id IN (" + ",".join("?" for _ in battery_ids) + ")"
            args.extend(battery_ids)
        event = self._one(sql, args, "风险事件不存在")
        if event["ticket_id"] is not None:
            return event["ticket_id"]
        if event["status"] != "active":
            raise StoreError(409, "该风险事件已恢复")
        return self._ensure_ticket(event_id, "用户提交核查请求")

    def request_ticket(self, event_id):
        with self.lock, self.db:
            return self._ticket(self._request_ticket_id(event_id))

    def _owner_tickets(self, battery_ids, ticket_id=None):
        """Public projection shared by the owner list, detail and request."""
        if not battery_ids:
            return []
        params = list(battery_ids)
        marks = ",".join("?" for _ in params)
        sql = f"""SELECT t.id,t.event_id,e.battery_id,e.replay_id,t.status,t.created_at,h.action,h.ts
                  FROM tickets t JOIN events e ON e.id=t.event_id
                  LEFT JOIN ticket_history h ON h.ticket_id=t.id
                  WHERE e.battery_id IN ({marks})"""
        if ticket_id is not None:
            sql += " AND t.id=?"
            params.append(ticket_id)
        sql += " ORDER BY t.rowid DESC,h.id"
        tickets = {}
        for row in self.db.execute(sql, params):
            if row["id"] not in tickets:
                item = {k: row[k] for k in ("id", "event_id", "battery_id", "replay_id", "status")}
                tickets[row["id"]] = {**item, "updated_at": row["created_at"], "history": []}
            stage = OWNER_PROGRESS.get(row["action"])
            if stage is not None:
                ticket = tickets[row["id"]]
                ticket["history"].append({"status": stage, "ts": row["ts"]})
                ticket["updated_at"] = row["ts"]
        return list(tickets.values())

    def owner_ticket(self, battery_ids, ticket_id):
        if not ticket_id:
            raise StoreError(404, "工单不存在")
        with self.lock:
            matches = self._owner_tickets(battery_ids, ticket_id)
            if not matches:
                raise StoreError(404, "工单不存在")
            return matches[0]

    def owner_request(self, battery_ids, event_id):
        battery_ids = tuple(battery_ids)
        with self.lock, self.db:
            ticket_id = self._request_ticket_id(event_id, battery_ids)
            return self.owner_ticket(battery_ids, ticket_id)

    def owner_overview(self, battery_ids):
        """Look up each bound pack's latest replay and all of its service cases."""
        battery_ids = tuple(battery_ids)
        if not battery_ids:
            return {"batteries": [], "tickets": []}
        marks = ",".join("?" for _ in battery_ids)
        with self.lock:
            self.db.execute("SAVEPOINT read_owner_overview")
            try:
                rows = self.db.execute(
                    f"""WITH history AS (
                            SELECT p.battery_id,p.replay_id,r.completed_windows,
                                   ROW_NUMBER() OVER (PARTITION BY p.battery_id ORDER BY r.rowid DESC) AS recency
                            FROM packs p JOIN replays r ON r.id=p.replay_id WHERE p.battery_id IN ({marks})
                        )
                        SELECT p.battery_id,p.replay_id,COALESCE(e.severity,'normal') AS severity,
                               CASE WHEN e.status='active' THEN e.id END AS event_id,t.id AS ticket_id,
                               CASE WHEN w.valid IS NULL THEN 'waiting' WHEN w.valid=1 THEN 'valid'
                                    ELSE 'insufficient' END AS data_status
                        FROM history p LEFT JOIN windows w ON w.replay_id=p.replay_id
                             AND w.battery_id=p.battery_id AND w.idx=p.completed_windows-1
                        LEFT JOIN events e ON e.id=(
                            SELECT id FROM events WHERE replay_id=p.replay_id AND battery_id=p.battery_id
                            AND (episode_ended=0 OR (severity='red' AND status='active'))
                            ORDER BY CASE severity WHEN 'red' THEN 0 ELSE 1 END,trigger_window DESC LIMIT 1
                        )
                        LEFT JOIN tickets t ON t.event_id=e.id
                        WHERE p.recency=1 ORDER BY p.battery_id""", battery_ids,
                ).fetchall()
                return {"batteries": [self._owner_pack(dict(r)) for r in rows], "tickets": self._owner_tickets(battery_ids)}
            finally:
                self.db.execute("RELEASE read_owner_overview")

    def submit_feedback(self, battery, data):
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            keys = ("category", "urgency", "description", "contact")
            old = self.db.execute("SELECT * FROM owner_feedback WHERE battery_id=? AND request_id=?",
                                  (battery, data["request_id"])).fetchone()
            if old:
                if any(old[k] != data[k] for k in keys):
                    raise StoreError(409, "反馈内容已更改，请重新提交。")
                return {"id": old["id"]}
            packs = self.owner_overview([battery])["batteries"]
            if not packs:
                raise StoreError(404, "车辆不存在")
            snapshot = {k: packs[0][k] for k in ("replay_id","severity","data_status","telemetry","charge_outlook")}
            fid = new_id("FB")
            self.db.execute("""INSERT INTO owner_feedback
                (id,battery_id,request_id,category,urgency,description,contact,snapshot,created_at)
                VALUES(?,?,?,?,?,?,?,?,?)""", (fid,battery,data["request_id"],*(data[k] for k in keys),encode(snapshot),now()))
            return {"id": fid}

    def feedback_inbox(self):
        with self.lock:
            return [dict(row) for row in self.db.execute("SELECT * FROM owner_feedback ORDER BY rowid DESC")]

    def answer_feedback(self, fid, reply):
        with self.lock, self.db:
            if not self.db.execute("UPDATE owner_feedback SET reply=? WHERE id=?", (reply, fid)).rowcount:
                raise StoreError(404, "反馈不存在")
            return {"id": fid}

    def _owner_pack(self, pack):
        battery, replay = pack["battery_id"], pack["replay_id"]
        record = self.db.execute("""SELECT h.observations FROM replays r JOIN aging_history h
            ON h.seed=r.seed WHERE r.id=? AND h.battery_id=?""", (replay,battery)).fetchone()
        try:
            history = json.loads(record[0]) if record else []
        except (TypeError, ValueError):
            history = []
        pack["aging"] = aging.forecast(history)
        forecast = self.prediction(replay, battery)
        windows = forecast["windows"]
        current = windows[-1] if windows else {}
        sample = self.db.execute(
            "SELECT payload FROM samples WHERE replay_id=? AND battery_id=? AND seq>=? AND seq<? ORDER BY seq DESC LIMIT 1",
            (replay, battery, current.get("start_seq", 0), current.get("end_seq", 0))).fetchone()
        raw = json.loads(sample[0]) if sample and current.get("valid") else {}
        pack["telemetry"] = {"soc": raw.get("soc"), "temperature": current.get("temp_max") if raw else None,
                             "mode": raw.get("mode"), "time": raw.get("ts")}
        verdict = forecast["status"]
        if verdict == "available":
            verdict = "review_suggested" if forecast["flagged"] else "below_threshold"
        pack["charge_outlook"] = {"status": verdict,
                                  "windows": [{k: w[k] for k in ("start_seq","end_seq","valid_count","slope","spread")}
                                              for w in windows]}
        trips = self.db.execute("SELECT data FROM owner_rides WHERE battery_id=? ORDER BY rowid DESC LIMIT 5",
                                (battery,)).fetchall()
        pack["rides"] = [riding.public(json.loads(r[0])) for r in trips]
        pack["feedback"] = [dict(r) for r in self.db.execute(
            "SELECT id,category,description,urgency,created_at,reply FROM owner_feedback WHERE battery_id=? ORDER BY rowid DESC",
            (battery,))]
        return pack

    def ride_action(self, battery, action, load, expected_id, version):
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT data FROM owner_rides WHERE battery_id=? ORDER BY rowid DESC LIMIT 1",
                                  (battery,)).fetchone()
            last = json.loads(row[0]) if row else {}
            if last.get("id") != expected_id or last.get("version", 0) != version:
                raise StoreError(409, "行程已更新，请刷新。")
            if action == "start":
                if last.get("status") == "active":
                    raise StoreError(409, "当前行程尚未结束。")
                packs = self.owner_overview([battery])["batteries"]
                soc = packs[0]["telemetry"]["soc"] if packs else None
                if soc is None or soc <= 0:
                    raise StoreError(409, "缺少有效初始电量。")
                trip = dict(riding.start(soc), id=new_id("TR"), started_at=now())
                self.db.execute("INSERT INTO owner_rides VALUES(?,?,?)", (trip["id"], battery, encode(trip)))
            else:
                if last.get("status") != "active":
                    raise StoreError(409, "没有进行中的行程。")
                trip = last
                if action == "advance":
                    riding.advance(trip, load)
                else:
                    trip["status"] = "finished"
                trip["version"] += 1
                self.db.execute("UPDATE owner_rides SET data=? WHERE id=?", (encode(trip), trip["id"]))
            return riding.public(trip)

    def _ticket(self, ticket_id, *, site=None):
        row = self._one(
            """SELECT t.*,e.battery_id,e.severity,e.replay_id,p.batch
               FROM tickets t JOIN events e ON e.id=t.event_id JOIN packs p
               ON e.replay_id=p.replay_id AND e.battery_id=p.battery_id
               WHERE t.id=? AND (? IS NULL OR t.site=?)""",
            (ticket_id, site, site), "工单不存在",
        )
        row["history"] = [dict(r) for r in self.db.execute(
            "SELECT action,ts,detail FROM ticket_history WHERE ticket_id=? ORDER BY id", (ticket_id,)
        )]
        return row

    def tickets(self, replay_id=None, *, all_replays=False, site=None, service_sites=SITES):
        with self.lock:
            if replay_id and site:
                self._one("""SELECT 1 FROM tickets t JOIN events e ON e.id=t.event_id
                             WHERE t.site=? AND e.replay_id=? LIMIT 1""",
                          (site, replay_id), "回放不存在")
            run = None if all_replays else self._latest(replay_id)["id"]
            ids = self.db.execute(
                """SELECT t.id FROM tickets t JOIN events e ON e.id=t.event_id
                   WHERE (? IS NULL OR e.replay_id=?) AND (? IS NULL OR t.site=?)
                   ORDER BY CASE t.status WHEN 'closed' THEN 1 ELSE 0 END, t.rowid""", (run, run, site, site),
            ).fetchall()
            return {"tickets": [self._ticket(row["id"], site=site) for row in ids],
                    "sites": [s for s in service_sites if site is None or s["id"] == site]}

    def ticket_action(self, ticket_id, body, *, site=None, service_sites=SITES):
        with self.lock, self.db:
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            row = self._ticket(ticket_id, site=site)
            if site is not None and body["action"] == "assign":
                raise StoreError(403, "网点不可指派工单")
            if site is not None and body.get("site", site) != site:
                raise StoreError(403, "网点不可更改工单归属")
            request_id = body["request_id"]
            body = {key: value for key, value in body.items() if key != "request_id"}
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
                target_site = next((s for s in service_sites if s["id"] == body.get("site")), None)
                if target_site is None:
                    raise StoreError(422, "请选择已配置办理账号的服务站")
                self.db.execute("UPDATE tickets SET status='assigned',site=? WHERE id=?", (target_site["id"], ticket_id))
                detail = f"指派至{target_site['label']}"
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

    def quality(self, replay_id=None, *, summary_only=False):
        with self.lock:
            replay = self._latest(replay_id)
            packs, batches = self._batches(replay["id"])
            signals_by_id = {}
            for row in self.db.execute(
                """SELECT s.*, i.id AS improvement_id FROM signals s
                   LEFT JOIN improvements i ON i.signal_id=s.id
                   WHERE s.replay_id=? ORDER BY s.batch, i.rowid DESC""", (replay["id"],)
            ):
                if row["id"] not in signals_by_id:
                    # Preserve the latest improvement_id field for existing clients.
                    signals_by_id[row["id"]] = {**self._signal_to_public(row), "improvement_ids": []}
                if row["improvement_id"] is not None:
                    signals_by_id[row["id"]]["improvement_ids"].append(row["improvement_id"])
            signals = list(signals_by_id.values())
            if summary_only:
                batches = [{k: b[k] for k in ("batch", "total", "observed", "affected", "confirmed", "rate")}
                           for b in batches]
                signals = [{k: s[k] for k in ("id", "batch", "baseline_batch", "difference", "status", "improvement_id", "improvement_ids")}
                           for s in signals]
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
