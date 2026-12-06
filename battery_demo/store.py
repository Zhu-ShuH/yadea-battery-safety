"""Transactional storage, replay, risk events, case workflow, leads, sandbox, and imports."""

import json
import math
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from . import aging, aging_sim, engine, prediction, riding
from . import attachments as case_attachments

SITES = (
    {"id": "north", "label": "城北服务站（模拟）"},
    {"id": "east", "label": "城东服务站（模拟）"},
    {"id": "south", "label": "城南服务站（模拟）"},
)
SITE_DIRECTORY = {
    "north": {
        "address": "城北兴业路 88 号雅迪授权服务中心（模拟）",
        "hours": "08:30–18:30",
        "phone": "400-000-0101（演示）",
        "services": "电池安全检测、充电器核验、售后维保",
    },
    "east": {
        "address": "城东文汇路 166 号雅迪授权服务中心（模拟）",
        "hours": "08:30–18:30",
        "phone": "400-000-0102（演示）",
        "services": "电池安全检测、容量健康评估、售后维保",
    },
    "south": {
        "address": "城南滨河大道 52 号雅迪授权服务中心（模拟）",
        "hours": "09:00–18:00",
        "phone": "400-000-0103（演示）",
        "services": "电池安全检测、故障码排查、售后维保",
    },
}
SITE_LABELS = {item["id"]: item["label"] for item in SITES}
OUTCOMES = {"confirmed": "确认异常", "not_found": "未发现异常", "data_issue": "数据问题"}
PUBLIC_OUTCOMES = {
    "confirmed": "已确认存在异常，请按处理说明配合停充或进店检修",
    "not_found": "本次核查未复现异常，建议继续留意后续充电提醒",
    "data_issue": "已定位为数据采集链路异常，已登记排查记录",
}
OWNER_PROGRESS = {"create": "pending", "reopen": "pending", "assign": "assigned",
                  "reassign": "assigned", "recheck": "assigned", "review": "reviewed", "close": "closed"}
IMPROVEMENT_STATUSES = ("open", "verified", "reviewed", "archived")

SCHEMA = """
CREATE TABLE IF NOT EXISTS aging_history (
    seed INTEGER NOT NULL, battery_id TEXT NOT NULL, observations TEXT NOT NULL,
    PRIMARY KEY(seed,battery_id)
);
CREATE TABLE IF NOT EXISTS owner_feedback (
    id TEXT PRIMARY KEY, battery_id TEXT NOT NULL, request_id TEXT NOT NULL, category TEXT NOT NULL,
    urgency TEXT NOT NULL, description TEXT NOT NULL, contact TEXT NOT NULL, snapshot TEXT NOT NULL,
    created_at TEXT NOT NULL, reply TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending', owner_unread INTEGER NOT NULL DEFAULT 0,
    ticket_id TEXT, updated_at TEXT NOT NULL DEFAULT '',
    UNIQUE(battery_id,request_id)
);
CREATE TABLE IF NOT EXISTS feedback_messages (
    id INTEGER PRIMARY KEY,
    feedback_id TEXT NOT NULL REFERENCES owner_feedback(id),
    sender TEXT NOT NULL,
    body TEXT NOT NULL,
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS feedback_messages_idx ON feedback_messages(feedback_id, id);
CREATE TABLE IF NOT EXISTS owner_rides (id TEXT PRIMARY KEY, battery_id TEXT NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS owner_ride_pack ON owner_rides(battery_id);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS replays (
    id TEXT PRIMARY KEY, scenario TEXT NOT NULL, seed INTEGER NOT NULL,
    rule_version TEXT NOT NULL, status TEXT NOT NULL, speed INTEGER NOT NULL,
    completed_windows INTEGER NOT NULL DEFAULT 0, next_tick REAL,
    created_at TEXT NOT NULL,
    source_kind TEXT NOT NULL DEFAULT 'simulation',
    source_meta TEXT NOT NULL DEFAULT '{}',
    total_windows_override INTEGER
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
    id TEXT PRIMARY KEY,
    event_id TEXT UNIQUE REFERENCES events(id),
    feedback_id TEXT UNIQUE REFERENCES owner_feedback(id),
    battery_id TEXT,
    replay_id TEXT,
    source TEXT NOT NULL DEFAULT 'rule',
    analysis_note TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    site TEXT,
    outcome TEXT,
    evidence TEXT,
    measure TEXT,
    public_summary TEXT NOT NULL DEFAULT '',
    checklist TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ticket_history (
    id INTEGER PRIMARY KEY, ticket_id TEXT NOT NULL REFERENCES tickets(id),
    request_id TEXT NOT NULL, action TEXT NOT NULL, ts TEXT NOT NULL, detail TEXT NOT NULL,
    request_body TEXT NOT NULL, UNIQUE (ticket_id, request_id)
);
CREATE TABLE IF NOT EXISTS analysis_leads (
    id TEXT PRIMARY KEY,
    replay_id TEXT NOT NULL REFERENCES replays(id),
    battery_id TEXT NOT NULL,
    window_index INTEGER NOT NULL,
    note TEXT NOT NULL,
    model_summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    ack_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (replay_id, battery_id, window_index)
);
CREATE TABLE IF NOT EXISTS signals (
    id TEXT PRIMARY KEY, replay_id TEXT NOT NULL REFERENCES replays(id),
    batch TEXT NOT NULL, baseline_batch TEXT NOT NULL, difference REAL NOT NULL,
    status TEXT NOT NULL, event_ids TEXT NOT NULL, ticket_ids TEXT NOT NULL,
    UNIQUE (replay_id, batch)
);
CREATE TABLE IF NOT EXISTS improvements (
    id TEXT PRIMARY KEY, signal_id TEXT REFERENCES signals(id), investigation_id TEXT,
    hypothesis TEXT NOT NULL, owner TEXT NOT NULL, action TEXT NOT NULL,
    result TEXT NOT NULL, comparison TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'open',
    sandbox_runs TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS import_batches (
    id TEXT PRIMARY KEY,
    replay_id TEXT NOT NULL REFERENCES replays(id),
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    origin TEXT NOT NULL,
    version TEXT NOT NULL,
    obtained_on TEXT NOT NULL,
    usage_scope TEXT NOT NULL,
    verified INTEGER NOT NULL,
    imported_by TEXT NOT NULL,
    row_count INTEGER NOT NULL,
    battery_count INTEGER NOT NULL,
    report TEXT NOT NULL,
    spot_check TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS owner_chat_messages (
    id INTEGER PRIMARY KEY,
    owner_key TEXT NOT NULL,
    battery_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS owner_chat_idx ON owner_chat_messages(owner_key, battery_id, id);
CREATE TABLE IF NOT EXISTS owner_vehicle_prefs (
    owner_key TEXT NOT NULL,
    battery_id TEXT NOT NULL,
    nickname TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (owner_key, battery_id)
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


def redact_contact(text):
    """Limit unintended contact details in material shared beyond the dispatch desk."""
    return re.sub(r"(?<!\d)(?:\+?86[ -]?)?1[3-9](?:[ -]?\d){9}(?!\d)|(?<!\d)0\d{2,3}[ -]?\d{7,8}(?!\d)|"
                  r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", "〔联系方式已隐藏〕", text or "")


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
        self._migrate()
        from . import quality_cases
        self.db.executescript(quality_cases.SCHEMA)
        self.db.executescript(case_attachments.SCHEMA)
        with self.db:
            self._provision_aging_history()
        if bootstrap and not self.db.execute("SELECT 1 FROM replays LIMIT 1").fetchone():
            initial = self.create_replay("fleet", engine.DEFAULT_SEED)
            for _ in range(3):
                self.control(initial["id"], "step")

    def _columns(self, table):
        return {row["name"]: dict(row) for row in self.db.execute(f"PRAGMA table_info({table})").fetchall()}

    def _ensure_column(self, table, name, definition):
        if name not in self._columns(table):
            self.db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")

    def _migrate(self):
        with self.db:
            self._ensure_column("replays", "source_kind", "TEXT NOT NULL DEFAULT 'simulation'")
            self._ensure_column("replays", "source_meta", "TEXT NOT NULL DEFAULT '{}'")
            self._ensure_column("replays", "total_windows_override", "INTEGER")
            self._ensure_column("owner_feedback", "status", "TEXT NOT NULL DEFAULT 'pending'")
            self._ensure_column("owner_feedback", "owner_unread", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column("owner_feedback", "ticket_id", "TEXT")
            self._ensure_column("owner_feedback", "updated_at", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("owner_feedback", "related_ticket_id", "TEXT")
            self._ensure_column("owner_feedback", "attachment_signature", "TEXT NOT NULL DEFAULT '[]'")
            self._ensure_column("feedback_messages", "request_id", "TEXT")
            self._ensure_column("feedback_messages", "request_body", "TEXT")
            self._ensure_column("feedback_messages", "receipt", "TEXT")
            self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS feedback_request ON feedback_messages(feedback_id,request_id)")
            self.db.execute("CREATE INDEX IF NOT EXISTS feedback_ticket ON owner_feedback(ticket_id)")
            self._ensure_column("analysis_leads", "operator", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("analysis_leads", "disposition", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("analysis_leads", "ticket_id", "TEXT")
            self._ensure_column("improvements", "status", "TEXT NOT NULL DEFAULT 'open'")
            self._ensure_column("improvements", "sandbox_runs", "TEXT NOT NULL DEFAULT '[]'")
            self._ensure_column("improvements", "updated_at", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("improvements", "investigation_id", "TEXT")
            if self._columns("improvements")["signal_id"]["notnull"]:
                definition = self.db.execute("SELECT sql FROM sqlite_master WHERE name='improvements'").fetchone()[0]
                definition = definition.replace("signal_id TEXT NOT NULL", "signal_id TEXT")
                self.db.execute(definition.replace("improvements", "improvements_v2", 1))
                self.db.execute("INSERT INTO improvements_v2 SELECT * FROM improvements")
                self.db.execute("DROP TABLE improvements")
                self.db.execute("ALTER TABLE improvements_v2 RENAME TO improvements")
            # Older imports have raw frames but no sensor-quality field for shadow scoring.
            imported_windows = self.db.execute("""SELECT w.* FROM windows w JOIN replays r ON r.id=w.replay_id
                WHERE r.source_kind='imported' AND json_type(w.feature,'$.sensor_quality_reason') IS NULL""").fetchall()
            for row in imported_windows:
                start = row["idx"] * engine.WINDOW_SECONDS
                frames = self.db.execute("""SELECT payload FROM samples WHERE replay_id=? AND battery_id=?
                    AND seq>=? AND seq<? ORDER BY seq""", (row["replay_id"], row["battery_id"], start, start + engine.WINDOW_SECONDS))
                feature = json.loads(row["feature"])
                feature["sensor_quality_reason"] = prediction.sensor_quality([json.loads(f[0]) for f in frames])
                self.db.execute("UPDATE windows SET feature=? WHERE replay_id=? AND battery_id=? AND idx=?",
                                (encode(feature), row["replay_id"], row["battery_id"], row["idx"]))
            # Backfill legacy feedback reply status & messages
            self.db.execute("""UPDATE owner_feedback SET status='replied' WHERE reply!='' AND status='pending'
                               AND NOT EXISTS (SELECT 1 FROM feedback_messages m WHERE m.feedback_id=owner_feedback.id)""")
            self.db.execute("UPDATE owner_feedback SET updated_at=created_at WHERE updated_at=''")
            for fb in self.db.execute(
                """SELECT id, reply, created_at FROM owner_feedback
                   WHERE reply!='' AND id NOT IN (SELECT DISTINCT feedback_id FROM feedback_messages)"""
            ).fetchall():
                self.db.execute(
                    "INSERT INTO feedback_messages(feedback_id,sender,body,ts) VALUES (?,'staff',?,?)",
                    (fb["id"], fb["reply"], fb["created_at"]),
                )
            self.db.execute("UPDATE improvements SET updated_at=created_at WHERE updated_at=''")

        # Rebuild legacy tickets table if event_id was NOT NULL or new columns missing
        tcols = self._columns("tickets")
        needs_rebuild = (
            tcols.get("event_id", {}).get("notnull") == 1
            or "feedback_id" not in tcols
            or "public_summary" not in tcols
            or "checklist" not in tcols
        )
        if needs_rebuild:
            self.db.execute("PRAGMA foreign_keys = OFF")
            self.db.execute("PRAGMA legacy_alter_table = ON")
            try:
                with self.db:
                    self.db.execute("ALTER TABLE tickets RENAME TO tickets_legacy")
                    self.db.execute("""
                        CREATE TABLE tickets (
                            id TEXT PRIMARY KEY,
                            event_id TEXT UNIQUE REFERENCES events(id),
                            feedback_id TEXT UNIQUE REFERENCES owner_feedback(id),
                            battery_id TEXT,
                            replay_id TEXT,
                            source TEXT NOT NULL DEFAULT 'rule',
                            analysis_note TEXT NOT NULL DEFAULT '',
                            status TEXT NOT NULL,
                            site TEXT,
                            outcome TEXT,
                            evidence TEXT,
                            measure TEXT,
                            public_summary TEXT NOT NULL DEFAULT '',
                            checklist TEXT NOT NULL DEFAULT '[]',
                            created_at TEXT NOT NULL
                        )
                    """)
                    def existing(col, fallback):
                        return f"t.{col}" if col in tcols else fallback

                    self.db.execute(f"""
                        INSERT INTO tickets(
                            id,event_id,feedback_id,battery_id,replay_id,source,analysis_note,
                            status,site,outcome,evidence,measure,public_summary,checklist,created_at
                        )
                        SELECT t.id, t.event_id, {existing('feedback_id', 'NULL')},
                               {existing('battery_id', 'e.battery_id')}, {existing('replay_id', 'e.replay_id')},
                               {existing('source', "'rule'")}, {existing('analysis_note', "''")},
                               t.status, t.site, t.outcome, t.evidence, t.measure,
                               {existing('public_summary', "''")}, {existing('checklist', "'[]'")}, t.created_at
                        FROM tickets_legacy t LEFT JOIN events e ON e.id = t.event_id
                        ORDER BY t.rowid
                    """)
                    self.db.execute("DROP TABLE tickets_legacy")
            finally:
                self.db.execute("PRAGMA legacy_alter_table = OFF")
                self.db.execute("PRAGMA foreign_keys = ON")

        with self.db:
            # Older SQLite migrations could leave the history FK pointing at the temporary table.
            if any(r["table"] == "tickets_legacy" for r in self.db.execute("PRAGMA foreign_key_list(ticket_history)")):
                self.db.execute("ALTER TABLE ticket_history RENAME TO orphaned_ticket_history")
                self.db.execute("""CREATE TABLE ticket_history (
                    id INTEGER PRIMARY KEY, ticket_id TEXT NOT NULL REFERENCES tickets(id), request_id TEXT NOT NULL,
                    action TEXT NOT NULL, ts TEXT NOT NULL,detail TEXT NOT NULL, request_body TEXT NOT NULL,
                    UNIQUE(ticket_id,request_id))""")
                self.db.execute("INSERT INTO ticket_history SELECT * FROM orphaned_ticket_history")
                self.db.execute("DROP TABLE orphaned_ticket_history")
            new_revisions = "risk_revision" not in self._columns("tickets")
            self._ensure_column("tickets", "risk_revision", "INTEGER NOT NULL DEFAULT 1")
            self._ensure_column("tickets", "reviewed_revision", "INTEGER")
            self._ensure_column("tickets", "review_required", "INTEGER NOT NULL DEFAULT 0")
            self.db.execute("""CREATE TABLE IF NOT EXISTS ticket_reviews (
                id INTEGER PRIMARY KEY,ticket_id TEXT NOT NULL REFERENCES tickets(id),revision INTEGER,
                trigger_window INTEGER,site TEXT,outcome TEXT NOT NULL,evidence TEXT,measure TEXT,
                public_summary TEXT,checklist TEXT NOT NULL,ts TEXT NOT NULL)""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS analyst_handoffs (
                ticket_id TEXT PRIMARY KEY REFERENCES tickets(id),note TEXT NOT NULL,
                window_index INTEGER,severity TEXT,submitted_at TEXT NOT NULL)""")
            self.db.execute("""INSERT OR IGNORE INTO analyst_handoffs(ticket_id,note,submitted_at)
                               SELECT id,analysis_note,created_at FROM tickets WHERE source='analyst'""")
            if new_revisions:
                self.db.execute("""UPDATE tickets SET risk_revision=MAX(1,(SELECT COUNT(*) FROM notifications n
                                   WHERE n.event_id=tickets.event_id))""")
                self.db.execute("UPDATE tickets SET reviewed_revision=risk_revision WHERE status IN ('reviewed','closed')")
                # Old reviews lack revision provenance. Archive the recorded opinion without inventing a window.
                self.db.execute("""INSERT INTO ticket_reviews(ticket_id,site,outcome,evidence,measure,public_summary,checklist,ts)
                    SELECT id,site,outcome,evidence,measure,public_summary,checklist,COALESCE(
                    (SELECT MAX(ts) FROM ticket_history WHERE ticket_id=tickets.id AND action='review'),created_at)
                    FROM tickets WHERE outcome IS NOT NULL""")
                self.db.execute("""UPDATE tickets SET review_required=1, reviewed_revision=NULL, status='assigned',
                                    outcome=NULL,evidence=NULL,measure=NULL,public_summary='',checklist='[]'
                                    WHERE status='reviewed' AND risk_revision>1""")
            self.db.execute("""UPDATE owner_feedback SET ticket_id=(
                SELECT id FROM tickets WHERE tickets.feedback_id=owner_feedback.id)
                WHERE ticket_id IS NULL AND EXISTS(SELECT 1 FROM tickets WHERE tickets.feedback_id=owner_feedback.id)""")

    def _provision_aging_history(self, replay_id=None):
        query = """SELECT DISTINCT r.seed,p.battery_id FROM packs p JOIN replays r ON r.id=p.replay_id
                   LEFT JOIN aging_history h ON h.seed=r.seed AND h.battery_id=p.battery_id
                   WHERE h.seed IS NULL AND r.source_kind='simulation'"""
        params = ()
        if replay_id is not None:
            query += " AND r.id=?"
            params = (replay_id,)
        for seed, battery in self.db.execute(query, params).fetchall():
            history = aging_sim.AgingCell(f"replay/{seed}/{battery}").observed_history()
            self.db.execute("INSERT OR IGNORE INTO aging_history VALUES(?,?,?)", (seed, battery, encode(history)))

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

    def ops_summary(self):
        with self.lock:
            return {
                "replays": self.db.execute("SELECT count(*) FROM replays WHERE source_kind='simulation'").fetchone()[0],
                "imported_replays": self.db.execute("SELECT count(*) FROM replays WHERE source_kind='imported'").fetchone()[0],
                "active_events": self.db.execute("SELECT count(*) FROM events WHERE status='active'").fetchone()[0],
                "open_tickets": self.db.execute("SELECT count(*) FROM tickets WHERE status!='closed'").fetchone()[0],
                "pending_feedback": self.db.execute("SELECT count(*) FROM owner_feedback WHERE status='pending'").fetchone()[0],
                "open_leads": self.db.execute("SELECT count(*) FROM analysis_leads WHERE status='open'").fetchone()[0],
                "improvements": self.db.execute("SELECT count(*) FROM improvements").fetchone()[0],
            }

    def _one(self, sql, args=(), message="记录不存在"):
        row = self.db.execute(sql, args).fetchone()
        if row is None:
            raise StoreError(404, message)
        return dict(row)

    def _latest(self, replay_id=None, *, allow_imported_default=False):
        if replay_id:
            return self._one("SELECT * FROM replays WHERE id=?", (replay_id,), "回放不存在")
        if not allow_imported_default:
            row = self.db.execute(
                "SELECT * FROM replays WHERE source_kind='simulation' ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            if row is not None:
                return dict(row)
        return self._one("SELECT * FROM replays ORDER BY rowid DESC LIMIT 1", message="尚无回放")

    @staticmethod
    def _public_replay(row):
        public = {key: value for key, value in row.items()
                  if key not in ("next_tick", "total_windows_override", "source_meta")}
        total = row.get("total_windows_override") or engine.TOTAL_WINDOWS
        try:
            meta = json.loads(row.get("source_meta") or "{}")
        except (TypeError, ValueError):
            meta = {}
        return {
            **public,
            "source_kind": row.get("source_kind") or "simulation",
            "source_meta": meta,
            "total_windows": total,
            "window_seconds": engine.WINDOW_SECONDS,
        }

    def list_replays(self, limit=30):
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM replays ORDER BY rowid DESC LIMIT ?", (limit,)
            ).fetchall()
            out = []
            for r in rows:
                pub = self._public_replay(dict(r))
                label = engine.SCENARIOS.get(pub["scenario"])
                if pub["source_kind"] == "imported":
                    origin = pub["source_meta"].get("origin") or pub["source_meta"].get("filename") or "外部导入"
                    label = f"导入 · {origin}"
                out.append({**pub, "scenario_label": label or pub["scenario"]})
            return out

    def _require_current_replay(self, expected_id):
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
                """INSERT INTO replays(id,scenario,seed,rule_version,status,speed,created_at,source_kind,source_meta)
                   VALUES (?,?,?,?,'paused',10,?,'simulation','{}')""",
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
            if replay.get("source_kind") == "imported":
                raise StoreError(409, "导入的历史回放为只读数据，已完成全量分窗判级")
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
                "SELECT * FROM replays WHERE status='running' AND source_kind='simulation' AND next_tick <= ? LIMIT 1",
                (time.time(),),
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
                       status=CASE WHEN severity='yellow' AND id NOT IN (SELECT event_id FROM tickets WHERE event_id IS NOT NULL)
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

    def _record_signal(self, replay_id, battery_id, feature, severity, ts, *, auto_ticket=True):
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
            ticket = self.db.execute("SELECT id,status,risk_revision FROM tickets WHERE event_id=?", (event_id,)).fetchone()
            if ticket:
                old_status = ticket["status"]
                next_status = {"closed": "pending", "reviewed": "assigned"}.get(old_status, old_status)
                action = {"closed": "reopen", "reviewed": "recheck"}.get(old_status, "risk_upgrade")
                revision = ticket["risk_revision"] + 1
                self.db.execute(
                    """UPDATE tickets SET status=?,site=CASE WHEN status='closed' THEN NULL ELSE site END,
                       risk_revision=?,review_required=?,outcome=NULL,evidence=NULL,measure=NULL,
                       public_summary='',checklist='[]' WHERE id=?""",
                    (next_status, revision, int(old_status in ("reviewed", "closed")), ticket["id"]),
                )
                self._history(ticket["id"], f"upgrade-{idx}", action,
                              f"第 {idx + 1} 窗升红，按修订 {revision} 核查", {"revision": revision, "window_index": idx})
        else:
            return
        self.db.execute(
            "INSERT INTO notifications(event_id,severity,window_index,ts) VALUES (?,?,?,?)",
            (event_id, severity, idx, ts),
        )
        if severity == "red" and auto_ticket:
            self._ensure_ticket(event_id, "红警触发待核查工单", source="rule")

    @staticmethod
    def _cause(feature, severity):
        confirmed = feature["confirmed_reason_codes"]
        if severity == "red" or len(confirmed) == 2:
            return "charge_dual_signal"
        return "charge_temperature" if "temperature_rise" in confirmed else "charge_voltage_spread"

    def prediction(self, replay_id, battery_id, *, as_of_window=None):
        """Score only committed evidence at the selected window (zero-based)."""
        with self.lock:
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

    def _quick_pack_flag(self, replay_id, battery_id, completed_windows, model):
        """Lightweight logistic check for analyst asset sorting; never raises."""
        if model is None or completed_windows < 3:
            return None
        try:
            index = completed_windows - 1
            size = engine.WINDOW_SECONDS
            first_red = self.db.execute(
                """SELECT 1 FROM notifications n JOIN events e ON e.id=n.event_id
                   WHERE e.replay_id=? AND e.battery_id=? AND n.severity='red' AND n.window_index<=? LIMIT 1""",
                (replay_id, battery_id, index),
            ).fetchone()
            if first_red:
                return None
            rows = self.db.execute(
                """SELECT w.idx,w.valid,w.mode,w.feature,
                          (SELECT COUNT(*) FROM samples s WHERE s.replay_id=w.replay_id
                           AND s.battery_id=w.battery_id AND s.seq>=w.idx*?
                           AND s.seq<(w.idx+1)*?) AS frame_count
                   FROM windows w WHERE w.replay_id=? AND w.battery_id=? AND w.idx BETWEEN ? AND ?""",
                (size, size, replay_id, battery_id, index - 2, index),
            ).fetchall()
            if len(rows) < 3:
                return None
            sample = self.db.execute(
                """SELECT seq,payload FROM samples WHERE replay_id=? AND battery_id=?
                   AND seq>=? AND seq<? ORDER BY seq DESC LIMIT 1""",
                (replay_id, battery_id, index * size, (index + 1) * size),
            ).fetchone()
            row_map = {r["idx"]: r for r in rows}
            evidence = [prediction._window(i, row_map.get(i)) for i in range(index - 2, index + 1)]
            features, _ = prediction._shared_inputs(evidence, sample, None)
            if features is None:
                return None
            return bool(prediction._probability(model, features) >= model["threshold"])
        except Exception:
            return None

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
            try:
                logistic_model = prediction._load_model()
            except Exception:
                logistic_model = None
            packs = []
            selected = None
            for row in rows:
                event = active_by_pack.get(row["battery_id"])
                pack = {key: row[key] for key in ("battery_id", "model", "batch", "firmware")}
                pack["severity"] = event["severity"] if event else "normal"
                pack["data_status"] = "waiting" if row["valid"] is None else ("valid" if row["valid"] else "insufficient")
                feat = json.loads(row["feature"]) if row["feature"] else None
                pack["latest_temp_max"] = feat.get("temp_max") if feat and feat.get("valid") else None
                pack["latest_slope"] = feat.get("slope") if feat and feat.get("valid") else None
                pack["latest_spread"] = feat.get("spread") if feat and feat.get("valid") else None
                pack["prediction_flagged"] = self._quick_pack_flag(
                    run, row["battery_id"], replay["completed_windows"], logistic_model
                )
                packs.append(pack)
                if pack["battery_id"] == selected_id:
                    selected = {**pack, "latest": feat}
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
            health = aging.forecast(json.loads(measured[0])) if measured else {"status": "unavailable"}
            selected["capacity_health"] = {k: health.get(k) for k in ("status", "soh", "months", "end_soh")}
            selected.update(windows=[json.loads(r["feature"]) for r in windows],
                            samples=[json.loads(r["payload"]) for r in samples],
                            alerts=[dict(r) for r in alerts],
                            current_event_id=current_id, ticket_id=ticket["id"] if ticket else None,
                            ticket_status=ticket["status"] if ticket else None)
            count_open = self.db.execute(
                """SELECT count(*) FROM tickets
                   WHERE replay_id=? AND status!='closed'""", (run,)
            ).fetchone()[0]
            signal_count = self.db.execute(
                "SELECT count(*) FROM signals WHERE replay_id=? AND status='investigate'", (run,)
            ).fetchone()[0]
            return {
                "replay": self._public_replay(replay),
                "replays": self.list_replays(),
                "scenarios": [{"id": key, "label": label} for key, label in engine.SCENARIOS.items()],
                "packs": packs, "selected": selected,
                "counts": {"batteries": len(packs), "yellow": sum(p["severity"] == "yellow" for p in packs),
                           "red": sum(p["severity"] == "red" for p in packs), "open_tickets": count_open,
                           "signals": signal_count},
                "notifications": [dict(r) for r in alerts],
                "leads": self.list_leads(run),
            }

    def workbench_state(self, battery_id, replay_id, *, site=None, controls=False):
        """The business workbenches need replay context but no fleet telemetry."""
        with self.lock:
            if site and (battery_id or replay_id):
                self._one(
                    """SELECT 1 FROM tickets t WHERE t.site=?
                       AND (? IS NULL OR t.replay_id=?) AND (? IS NULL OR t.battery_id=?)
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

    def _ensure_ticket(self, event_id, detail, *, source="rule", note=""):
        event = self._one("SELECT replay_id,battery_id FROM events WHERE id=?", (event_id,), "风险事件不存在")
        ticket_id = new_id("WO")
        inserted = self.db.execute(
            """INSERT INTO tickets(id,event_id,battery_id,replay_id,source,analysis_note,status,created_at,risk_revision)
               VALUES (?,?,?,?,?,?,'pending',?,MAX(1,(SELECT count(*) FROM notifications WHERE event_id=?)))
               ON CONFLICT(event_id) DO NOTHING""",
            (ticket_id, event_id, event["battery_id"], event["replay_id"], source, note or "", now(), event_id),
        )
        if inserted.rowcount == 0:
            existing = self._one("SELECT id,analysis_note FROM tickets WHERE event_id=?", (event_id,))
            if note and not existing["analysis_note"]:
                self.db.execute("UPDATE tickets SET analysis_note=? WHERE id=?", (note, existing["id"]))
            return existing["id"]
        self._history(ticket_id, "created", "create", detail)
        return ticket_id

    def _request_ticket_id(self, event_id, battery_ids=None, *, source="owner", note="", detail="用户提交核查请求"):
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
            if note:
                self.db.execute(
                    "UPDATE tickets SET analysis_note=? WHERE id=? AND analysis_note=''",
                    (note, event["ticket_id"]),
                )
            return event["ticket_id"]
        if event["status"] != "active":
            raise StoreError(409, "该风险事件已恢复")
        return self._ensure_ticket(event_id, detail, source=source, note=note)

    def request_ticket(self, event_id, *, source="rule", note="", analyst_view=False):
        detail = f"分析岗提报核查：{note}" if source == "analyst" and note else (
            "分析岗提报售后核查" if source == "analyst" else "用户提交核查请求"
        )
        with self.lock, self.db:
            tid = self._request_ticket_id(event_id, source=source, note=note, detail=detail)
            if source == "analyst":
                self.db.execute("""INSERT OR IGNORE INTO analyst_handoffs(ticket_id,note,window_index,severity,submitted_at)
                                   SELECT ?,?,trigger_window,severity,? FROM events WHERE id=?""", (tid,note,now(),event_id))
            if analyst_view:
                return self._analyst_ticket(tid)
            return self._ticket(tid)

    def _analyst_ticket(self, tid):
        row = self._one("""SELECT t.id,t.event_id,t.battery_id,t.replay_id,t.source,t.status,t.risk_revision,
                           t.reviewed_revision,t.review_required,t.outcome,h.note AS analysis_note,
                           h.window_index,h.severity,h.submitted_at FROM tickets t
                           LEFT JOIN analyst_handoffs h ON h.ticket_id=t.id WHERE t.id=?""", (tid,))
        row["analysis_note"] = redact_contact(row["analysis_note"])
        return row

    def analysis_handoffs(self):
        with self.lock:
            ids = self.db.execute("SELECT ticket_id FROM analyst_handoffs ORDER BY submitted_at DESC,ticket_id")
            return {"tickets": [self._analyst_ticket(r[0]) for r in ids], "leads": self.list_leads()}

    def create_lead(self, replay_id, battery_id, window_index, note):
        """Analyst submits an internal shadow-prediction review lead without creating fake alerts."""
        forecast = self.prediction(replay_id, battery_id, as_of_window=window_index)
        if forecast["status"] != "available":
            raise StoreError(409, "当前窗口不满足影子预测评分条件，无法提交预测复核线索。")
        if not any(m.get("flagged") for m in forecast["models"]):
            raise StoreError(409, "当前窗口尚未达到复核阈值，无需提交预测复核线索。")
        ts = now()
        summary = {
            "end_seq_excl": forecast["end_seq_excl"],
            "models": [
                {k: m[k] for k in ("model_id", "output_kind", "score", "threshold", "flagged", "validation_scope")}
                for m in forecast["models"]
            ],
            "contributions": forecast.get("contributions", []),
            "windows": forecast["windows"],
        }
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            existing = self.db.execute(
                "SELECT * FROM analysis_leads WHERE replay_id=? AND battery_id=? AND window_index=?",
                (replay_id, battery_id, window_index),
            ).fetchone()
            if existing:
                return self._public_lead(dict(existing))
            lid = new_id("LD")
            self.db.execute(
                """INSERT INTO analysis_leads(id,replay_id,battery_id,window_index,note,model_summary,status,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,'open',?,?)""",
                (lid, replay_id, battery_id, window_index, note.strip(), encode(summary), ts, ts),
            )
            return self._public_lead(self._one("SELECT * FROM analysis_leads WHERE id=?", (lid,)))

    def _public_lead(self, row):
        row = {**row, "note": redact_contact(row["note"]), "ack_note": redact_contact(row["ack_note"]),
               "model_summary": json.loads(row["model_summary"])}
        ticket_id = row.get("ticket_id")
        if ticket_id:
            summary = self._analyst_ticket(ticket_id)
            row["ticket_receipt"] = {k: summary[k] for k in ("id","status","outcome","risk_revision","review_required")}
        return row

    def list_leads(self, replay_id=None):
        with self.lock:
            if replay_id:
                rows = self.db.execute(
                    "SELECT * FROM analysis_leads WHERE replay_id=? ORDER BY rowid DESC", (replay_id,)
                ).fetchall()
            else:
                rows = self.db.execute("SELECT * FROM analysis_leads ORDER BY rowid DESC").fetchall()
            return [self._public_lead(dict(r)) for r in rows]

    def update_lead(self, lead_id, status, ack_note="", ticket_id=None, disposition=None, operator="售后调度"):
        if status not in ("acknowledged", "dismissed"):
            raise StoreError(422, "线索处理状态无效")
        with self.lock, self.db:
            lead = self._one("SELECT battery_id,replay_id FROM analysis_leads WHERE id=?", (lead_id,), "复核线索不存在")
            disposition = disposition or ("deferred" if status == "dismissed" else "received")
            if disposition == "deferred" and not ack_note.strip():
                raise StoreError(422, "请填写暂缓原因。")
            if ticket_id:
                self._one("""SELECT id FROM tickets WHERE id=? AND battery_id=? AND replay_id=?""",
                          (ticket_id,lead["battery_id"],lead["replay_id"]), "找不到同车同回放的工单")
            self.db.execute(
                """UPDATE analysis_leads SET status=?,ack_note=?,updated_at=?,operator=?,disposition=?,
                   ticket_id=COALESCE(?,ticket_id) WHERE id=?""",
                (status, ack_note.strip(), now(), operator, disposition, ticket_id, lead_id),
            )
            return self._public_lead(self._one("SELECT * FROM analysis_leads WHERE id=?", (lead_id,)))

    def _owner_tickets(self, battery_ids, ticket_id=None):
        """Public projection shared by the owner list, detail and request.

        Strictly excludes internal keys (`evidence`, `measure`, `outcome`, `score`, `prediction`, `site`).
        """
        if not battery_ids:
            return []
        params = list(battery_ids)
        marks = ",".join("?" for _ in params)
        sql = f"""SELECT t.id,t.event_id,t.feedback_id,COALESCE(e.battery_id,t.battery_id) AS battery_id,
                         COALESCE(e.replay_id,t.replay_id) AS replay_id,t.status,t.site,t.outcome,
                         t.public_summary,t.source,t.created_at,t.risk_revision,t.reviewed_revision,t.review_required,h.action,h.ts
                  FROM tickets t LEFT JOIN events e ON e.id=t.event_id
                  LEFT JOIN ticket_history h ON h.ticket_id=t.id
                  WHERE COALESCE(e.battery_id,t.battery_id) IN ({marks})"""
        if ticket_id is not None:
            sql += " AND t.id=?"
            params.append(ticket_id)
        sql += " ORDER BY t.rowid DESC,h.id"
        tickets = {}
        for row in self.db.execute(sql, params):
            if row["id"] not in tickets:
                pub_outcome = PUBLIC_OUTCOMES.get(row["outcome"]) if row["status"] in ("reviewed", "closed") else None
                item = {
                    "id": row["id"],
                    "event_id": row["event_id"],
                    "feedback_id": row["feedback_id"],
                    "battery_id": row["battery_id"],
                    "replay_id": row["replay_id"],
                    "status": row["status"],
                    "source": row["source"],
                    "risk_revision": row["risk_revision"], "reviewed_revision": row["reviewed_revision"],
                    "review_required": bool(row["review_required"]),
                    "site_label": SITE_LABELS.get(row["site"]) if row["site"] else None,
                    "public_outcome": pub_outcome,
                    "public_summary": row["public_summary"] or "",
                    "updated_at": row["created_at"],
                    "history": [],
                }
                tickets[row["id"]] = item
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

    def owner_overview(self, battery_ids, *, owner_key=None):
        """Look up each bound pack's latest simulation replay and all of its service cases."""
        battery_ids = tuple(battery_ids)
        if not battery_ids:
            return {"batteries": [], "tickets": []}
        marks = ",".join("?" for _ in battery_ids)
        with self.lock:
            self.db.execute("SAVEPOINT read_owner_overview")
            try:
                rows = self.db.execute(
                    f"""WITH history AS (
                            SELECT p.battery_id,p.model,p.batch,p.firmware,p.replay_id,r.completed_windows,
                                   ROW_NUMBER() OVER (PARTITION BY p.battery_id ORDER BY r.rowid DESC) AS recency
                            FROM packs p JOIN replays r ON r.id=p.replay_id
                            WHERE p.battery_id IN ({marks}) AND r.source_kind='simulation'
                        )
                        SELECT p.battery_id,p.model,p.batch,p.firmware,p.replay_id,COALESCE(e.severity,'normal') AS severity,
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
                nicknames = self._owner_nicknames(owner_key, battery_ids) if owner_key else {}
                packs = []
                for r in rows:
                    pack = self._owner_pack(dict(r))
                    if nicknames.get(pack["battery_id"]):
                        pack["nickname"] = nicknames[pack["battery_id"]]
                    packs.append(pack)
                return {"batteries": packs, "tickets": self._owner_tickets(battery_ids)}
            finally:
                self.db.execute("RELEASE read_owner_overview")

    def _owner_nicknames(self, owner_key, battery_ids):
        if not owner_key or not battery_ids:
            return {}
        marks = ",".join("?" for _ in battery_ids)
        rows = self.db.execute(
            f"SELECT battery_id, nickname FROM owner_vehicle_prefs WHERE owner_key=? AND battery_id IN ({marks})",
            (owner_key, *battery_ids),
        ).fetchall()
        return {row["battery_id"]: row["nickname"] for row in rows if row["nickname"]}

    def set_owner_nickname(self, owner_key, battery_id, nickname):
        cleaned = re.sub(r"\s+", " ", (nickname or "").strip())[:20]
        ts = now()
        with self.lock, self.db:
            if cleaned:
                self.db.execute(
                    """INSERT INTO owner_vehicle_prefs(owner_key,battery_id,nickname,updated_at)
                       VALUES(?,?,?,?)
                       ON CONFLICT(owner_key,battery_id) DO UPDATE SET nickname=excluded.nickname,updated_at=excluded.updated_at""",
                    (owner_key, battery_id, cleaned, ts),
                )
            else:
                self.db.execute(
                    "DELETE FROM owner_vehicle_prefs WHERE owner_key=? AND battery_id=?",
                    (owner_key, battery_id),
                )
        return {"battery_id": battery_id, "nickname": cleaned}

    def owner_sites(self):
        """Return public authorized service site info and anonymized workload level."""
        with self.lock:
            counts = {
                row["site"]: row["cnt"]
                for row in self.db.execute(
                    "SELECT site, COUNT(*) AS cnt FROM tickets WHERE site IS NOT NULL AND status IN ('assigned','reviewed') GROUP BY site"
                ).fetchall()
            }
        result = []
        for site in SITES:
            active = int(counts.get(site["id"], 0))
            if active <= 1:
                busy_level, busy_label = "low", "当前空闲"
            elif active <= 4:
                busy_level, busy_label = "medium", "排队适中"
            else:
                busy_level, busy_label = "high", "较为繁忙"
            profile = SITE_DIRECTORY.get(site["id"], {})
            result.append({
                "id": site["id"],
                "label": site["label"],
                "address": profile.get("address", ""),
                "hours": profile.get("hours", "08:30–18:30"),
                "phone": profile.get("phone", ""),
                "services": profile.get("services", ""),
                "busy_level": busy_level,
                "busy_label": busy_label,
            })
        return result

    def owner_chat_history(self, owner_key, battery_id, limit=40):
        with self.lock:
            rows = self.db.execute(
                """SELECT id,role,content,meta,created_at FROM owner_chat_messages
                   WHERE owner_key=? AND battery_id=? ORDER BY id DESC LIMIT ?""",
                (owner_key, battery_id, limit),
            ).fetchall()
        messages = []
        for row in reversed(rows):
            try:
                meta = json.loads(row["meta"]) if row["meta"] else {}
            except (TypeError, ValueError):
                meta = {}
            messages.append({
                "id": row["id"],
                "role": row["role"],
                "content": row["content"],
                "meta": meta,
                "created_at": row["created_at"],
            })
        return {"battery_id": battery_id, "messages": messages}

    def append_owner_chat(self, owner_key, battery_id, entries):
        ts = now()
        with self.lock, self.db:
            for item in entries:
                role = item.get("role")
                content = str(item.get("content") or "").strip()[:1600]
                if role not in ("user", "assistant") or not content:
                    continue
                meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
                self.db.execute(
                    """INSERT INTO owner_chat_messages(owner_key,battery_id,role,content,meta,created_at)
                       VALUES(?,?,?,?,?,?)""",
                    (owner_key, battery_id, role, content, json.dumps(meta, ensure_ascii=False), ts),
                )
            # Keep only the latest 60 messages per owner + battery.
            self.db.execute(
                """DELETE FROM owner_chat_messages WHERE owner_key=? AND battery_id=?
                   AND id NOT IN (
                     SELECT id FROM owner_chat_messages WHERE owner_key=? AND battery_id=? ORDER BY id DESC LIMIT 60
                   )""",
                (owner_key, battery_id, owner_key, battery_id),
            )
        return self.owner_chat_history(owner_key, battery_id)

    def clear_owner_chat(self, owner_key, battery_id):
        with self.lock, self.db:
            self.db.execute(
                "DELETE FROM owner_chat_messages WHERE owner_key=? AND battery_id=?",
                (owner_key, battery_id),
            )
        return {"battery_id": battery_id, "cleared": True}

    def submit_feedback(self, battery, data):
        refs = data.get("attachments") or []
        related = data.get("related_ticket_id")
        description = data.get("description", "").strip()
        if not refs and len(description) < 5:
            raise StoreError(422, "请至少填写 5 个字或附上已确认的图片。")
        data = {**data, "description": description or "车主提交图片材料", "contact": data.get("contact", "")}
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            keys = ("category", "urgency", "description", "contact")
            old = self.db.execute("SELECT * FROM owner_feedback WHERE battery_id=? AND request_id=?",
                                  (battery, data["request_id"])).fetchone()
            if old:
                if (any(old[k] != data[k] for k in keys) or old["related_ticket_id"] != related
                        or old["attachment_signature"] != encode(refs)):
                    raise StoreError(409, "反馈内容已更改，请重新提交。")
                return {"id": old["id"]}
            packs = self.owner_overview([battery])["batteries"]
            if not packs:
                raise StoreError(404, "车辆不存在")
            if related:
                old_case = self.owner_ticket([battery], related)
                if old_case["status"] != "closed":
                    raise StoreError(409, "仅可从已结案的本车工单登记复发。")
            snapshot = {k: packs[0][k] for k in ("replay_id", "severity", "data_status", "telemetry", "charge_outlook")}
            fid = new_id("FB")
            ts = now()
            self.db.execute("""INSERT INTO owner_feedback
                (id,battery_id,request_id,category,urgency,description,contact,snapshot,created_at,status,owner_unread,
                 updated_at,related_ticket_id,attachment_signature) VALUES(?,?,?,?,?,?,?,?,?,'pending',0,?,?,?)""",
                (fid, battery, data["request_id"], *(data[k] for k in keys), encode(snapshot), ts, ts, related, encode(refs)))
            if refs:
                case_attachments.validate_and_link(self.db, battery, fid, refs)
            return {"id": fid}

    def _feedback_messages(self, fid):
        return [dict(r) for r in self.db.execute(
            "SELECT id,sender,body,ts FROM feedback_messages WHERE feedback_id=? ORDER BY id", (fid,)
        )]

    def pending_feedback_count(self):
        with self.lock:
            return self.db.execute("SELECT count(*) FROM owner_feedback WHERE status='pending'").fetchone()[0]

    def feedback_inbox(self):
        with self.lock:
            rows = [dict(row) for row in self.db.execute("SELECT * FROM owner_feedback ORDER BY rowid DESC")]
            for item in rows:
                item["messages"] = self._feedback_messages(item["id"])
                item["attachments"] = [{k: v for k,v in a.items() if k != "owner_image_url"}
                                       for a in self._feedback_images(item["id"])]
                active_ev = self.db.execute(
                    """SELECT e.id, e.severity, t.id AS ticket_id, t.status AS ticket_status
                       FROM events e LEFT JOIN tickets t ON t.event_id=e.id
                       WHERE e.battery_id=? AND e.replay_id=? AND e.status='active'
                       ORDER BY CASE e.severity WHEN 'red' THEN 0 ELSE 1 END,e.rowid DESC LIMIT 1""",
                    (item["battery_id"], json.loads(item["snapshot"]).get("replay_id")),
                ).fetchone()
                item["active_event"] = dict(active_ev) if active_ev else None
            return rows

    def answer_feedback(self, fid, reply):
        ts = now()
        with self.lock, self.db:
            row = self._one("SELECT id,status FROM owner_feedback WHERE id=?", (fid,), "反馈不存在")
            next_status = "resolved" if row["status"] == "resolved" else "replied"
            self.db.execute(
                "UPDATE owner_feedback SET reply=?, status=?, owner_unread=1, updated_at=? WHERE id=?",
                (reply, next_status, ts, fid),
            )
            self.db.execute(
                "INSERT INTO feedback_messages(feedback_id,sender,body,ts) VALUES (?,'staff',?,?)",
                (fid, reply, ts),
            )
            return {"id": fid, "status": next_status}

    def owner_feedback_action(self, battery_ids, fid, action, body="", request_id=None, attachments=None):
        refs = attachments or []
        if refs and (action != "followup" or not request_id):
            raise StoreError(422, "补充图片需要选择追加并提供请求号。")
        battery_ids = tuple(battery_ids)
        ts = now()
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self._one("SELECT * FROM owner_feedback WHERE id=?", (fid,), "反馈不存在")
            if row["battery_id"] not in battery_ids:
                raise StoreError(404, "反馈不存在")
            if action == "mark_read":
                self.db.execute("UPDATE owner_feedback SET owner_unread=0 WHERE id=?", (fid,))
            elif action == "resolve":
                self.db.execute(
                    "UPDATE owner_feedback SET status='resolved', owner_unread=0, updated_at=? WHERE id=?", (ts, fid)
                )
            elif action == "followup":
                text = body.strip()
                if not refs and len(text) < 2:
                    raise StoreError(422, "请填写至少 2 个字的补充说明。")
                signature = encode({"body": text, "attachments": refs})
                prev = self.db.execute("SELECT request_body,id,receipt FROM feedback_messages WHERE feedback_id=? AND request_id=?",
                                       (fid, request_id)).fetchone()
                if prev and signature != prev[0]:
                    raise StoreError(409, "同一请求号已用于不同的补充材料。")
                if prev and prev["receipt"]:
                    original = json.loads(prev["receipt"])
                    original["messages"] = [m for m in self._feedback_messages(fid) if m["id"] <= prev["id"]]
                    original["attachments"] = [a for a in self._feedback_images(fid)
                                               if a["message_id"] is None or a["message_id"] <= prev["id"]]
                    return original
                if not prev:
                    if row["status"] == "resolved":
                        raise StoreError(409, "该反馈已解决，请从原工单登记复发。")
                    self.db.execute("UPDATE owner_feedback SET status='pending',owner_unread=0,updated_at=? WHERE id=?", (ts, fid))
                    cursor = self.db.execute(
                        """INSERT INTO feedback_messages(feedback_id,sender,body,ts,request_id,request_body)
                           VALUES (?,'owner',?,?,?,?)""", (fid, text or "车主补充图片材料", ts, request_id, signature))
                    if refs:
                        case_attachments.validate_and_link(self.db, row["battery_id"], fid, refs, message_id=cursor.lastrowid)
            else:
                raise StoreError(422, "不支持的反馈操作")
            updated = self._one("SELECT id,battery_id,category,description,urgency,created_at,updated_at,reply,status,owner_unread,ticket_id FROM owner_feedback WHERE id=?", (fid,))
            if action == "followup" and request_id:
                self.db.execute("UPDATE feedback_messages SET receipt=? WHERE feedback_id=? AND request_id=?",
                                (encode(updated), fid, request_id))
            updated["messages"] = self._feedback_messages(fid)
            updated["attachments"] = self._feedback_images(fid)
            return updated

    def _feedback_images(self, fid):
        return case_attachments.feedback_materials(self.db, fid)

    def escalate_feedback_to_ticket(self, fid, target_ticket=None):
        """Dispatch converts an owner feedback into a formal ticket without fabricating telemetry events."""
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            fb = self._one("SELECT * FROM owner_feedback WHERE id=?", (fid,), "反馈不存在")
            if fb["ticket_id"]:
                if target_ticket and target_ticket != fb["ticket_id"]:
                    raise StoreError(409, "该反馈已关联另一张工单。")
                return self._ticket(fb["ticket_id"])
            existing_fb_ticket = self.db.execute("SELECT id FROM tickets WHERE feedback_id=?", (fid,)).fetchone()
            if existing_fb_ticket:
                self.db.execute("UPDATE owner_feedback SET ticket_id=? WHERE id=?", (existing_fb_ticket["id"], fid))
                return self._ticket(existing_fb_ticket["id"])
            snap = json.loads(fb["snapshot"])
            replay_id = snap.get("replay_id") or self._latest()["id"]
            # If the battery already has an active event in that replay, reuse/link its ticket cleanly.
            active_event = self.db.execute(
                """SELECT id FROM events WHERE replay_id=? AND battery_id=? AND status='active'
                   ORDER BY CASE severity WHEN 'red' THEN 0 ELSE 1 END, trigger_window DESC LIMIT 1""",
                (replay_id, fb["battery_id"]),
            ).fetchone()
            if target_ticket:
                target = self._ticket(target_ticket)
                if target["battery_id"] != fb["battery_id"] or target["replay_id"] != replay_id:
                    raise StoreError(409, "只能归入本车本回放的在办工单。")
                if target["status"] == "closed":
                    raise StoreError(409, "已结案工单不能接收新反馈。")
                ticket_id = target_ticket
            elif active_event:
                ticket_id = self._ensure_ticket(
                    active_event["id"], f"由车主反馈 {fid} 关联发起核查", source="feedback"
                )
            else:
                ticket_id = new_id("WO")
                self.db.execute(
                    """INSERT INTO tickets(id,event_id,feedback_id,battery_id,replay_id,source,analysis_note,status,created_at)
                       VALUES (?,NULL,?,?,?,'feedback',?,'pending',?)""",
                    (ticket_id, fid, fb["battery_id"], replay_id,
                     f"反馈[{fb['category']}·{fb['urgency']}]：{fb['description'][:200]}", now()),
                )
                self._history(ticket_id, "created", "create", f"调度将车主反馈 {fid} 转为核查工单（无遥测规则告警）")
            self.db.execute("UPDATE owner_feedback SET ticket_id=?, updated_at=? WHERE id=?", (ticket_id, now(), fid))
            self.db.execute("UPDATE tickets SET feedback_id=? WHERE id=? AND feedback_id IS NULL", (fid, ticket_id))
            self._history(ticket_id, f"feedback-{fid}", "link_feedback", f"已收录车主反馈 {fid}")
            return self._ticket(ticket_id)

    @staticmethod
    def _charging_tips(pack):
        tips = []
        if pack["severity"] == "red":
            tips.append("当前存在高风险预警：请立即停止充电并远离电池，切勿自行拆解；如见烟雾、异味或明显鼓包，请拨打当地应急救援并联系授权网点。")
        elif pack["severity"] == "yellow":
            tips.append("检测到充电指标偏离：建议尽快结束本次充电、静置通风并申请授权网点复检。")
        elif pack["data_status"] != "valid":
            tips.append("当前采样不足，无法确认实时充电状态，请留意充电器与车辆连接状态。")
        age = pack.get("aging") or {}
        if age.get("status") == "available":
            if age.get("temperature_c", 0) >= 29:
                tips.append("近期均温偏高：骑行刚结束时建议静置 20–30 分钟待电池降温后再充电，避免暴晒下充电。")
            if age.get("cycles_per_day", 0) >= 0.85:
                tips.append("近期使用频次较高：建议保持浅充浅放（电量 20%–80% 区间补电），有助于减缓容量衰减。")
            if age.get("soh", 100) < 88:
                tips.append("当前估算容量健康度已有一定衰减，长距离出行请预留电量余量并优先使用原装充电器。")
        if not tips:
            tips.append("使用原装充电器在通风干燥处充电，充满后及时拔枪，避免夜间长时间无人看管过充。")
        return tips

    def _owner_pack(self, pack):
        battery, replay = pack["battery_id"], pack["replay_id"]
        record = self.db.execute("""SELECT h.observations FROM replays r JOIN aging_history h
            ON h.seed=r.seed WHERE r.id=? AND h.battery_id=?""", (replay, battery)).fetchone()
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
                                  "windows": [{k: w[k] for k in ("start_seq", "end_seq", "valid_count", "slope", "spread")}
                                              for w in windows]}
        trips = self.db.execute("SELECT data FROM owner_rides WHERE battery_id=? ORDER BY rowid DESC LIMIT 5",
                                (battery,)).fetchall()
        pack["rides"] = [riding.public(json.loads(r[0])) for r in trips]
        fb_rows = [dict(r) for r in self.db.execute(
            """SELECT id,category,description,urgency,created_at,updated_at,reply,status,owner_unread,ticket_id,related_ticket_id
               FROM owner_feedback WHERE battery_id=? ORDER BY rowid DESC""",
            (battery,))]
        for item in fb_rows:
            item["messages"] = self._feedback_messages(item["id"])
            item["attachments"] = self._feedback_images(item["id"])
        pack["feedback"] = fb_rows
        pack["unread_feedback_count"] = sum(1 for item in fb_rows if item.get("owner_unread"))
        pack["charging_tips"] = self._charging_tips(pack)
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
                age = packs[0].get("aging") or {}
                soh = age.get("soh") if age.get("status") == "available" else None
                cap_wh = riding.CAPACITY_WH * (soh / 100.0) if soh and 0 < soh <= 100 else riding.CAPACITY_WH
                trip = dict(riding.start(soc, capacity_wh=cap_wh, soh_pct=soh), id=new_id("TR"), started_at=now())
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
            """SELECT t.*,
                      COALESCE(e.battery_id, t.battery_id) AS battery_id,
                      COALESCE(e.replay_id, t.replay_id) AS replay_id,
                      e.severity AS severity, e.severity AS rule_severity, e.trigger_window AS trigger_window,
                      COALESCE(p.batch, substr(COALESCE(e.battery_id, t.battery_id), 1, 1)) AS batch,
                      f.category AS feedback_category, f.urgency AS feedback_urgency, f.description AS feedback_description
               FROM tickets t
               LEFT JOIN events e ON e.id=t.event_id
               LEFT JOIN owner_feedback f ON f.id=t.feedback_id
               LEFT JOIN packs p ON p.replay_id=COALESCE(e.replay_id,t.replay_id)
                                AND p.battery_id=COALESCE(e.battery_id,t.battery_id)
               WHERE t.id=? AND (? IS NULL OR t.site=?)""",
            (ticket_id, site, site), "工单不存在",
        )
        try:
            row["checklist"] = json.loads(row.get("checklist") or "[]")
        except (TypeError, ValueError):
            row["checklist"] = []
        last = self.db.execute("""SELECT valid FROM windows WHERE replay_id=? AND battery_id=? ORDER BY idx DESC LIMIT 1""",
                               (row["replay_id"], row["battery_id"])).fetchone()
        row["data_status"] = ("valid" if last[0] else "insufficient") if last else "waiting"
        row["feedback_materials"] = []
        for fb in self.db.execute("""SELECT id,category,description,urgency,created_at,related_ticket_id FROM owner_feedback
                                     WHERE ticket_id=? ORDER BY rowid""", (ticket_id,)):
            item = dict(fb)
            item["description"] = redact_contact(item["description"])
            item["messages"] = [{**m, "body": redact_contact(m["body"])} for m in self._feedback_messages(fb["id"])]
            item["attachments"] = [
                {**{k:v for k,v in a.items() if k != "owner_image_url"},
                 "image_url": f"/api/battery/tickets/{ticket_id}/attachments/{a['id']}/image"}
                for a in self._feedback_images(fb["id"])]
            row["feedback_materials"].append(item)
        if site is not None:
            row["feedback_description"] = redact_contact(row["feedback_description"])
            row["analysis_note"] = redact_contact(row["analysis_note"])
        rank = {"一般咨询": 1, "希望尽快回复": 2, "涉及安全，请尽快处理": 3}
        row["owner_urgency"] = max((f["urgency"] for f in row["feedback_materials"]), key=rank.get, default=None)
        row["review_required"] = bool(row["review_required"])
        row["review_history"] = [dict(r) for r in self.db.execute(
            "SELECT revision,trigger_window,site,outcome,evidence,measure,public_summary,ts FROM ticket_reviews WHERE ticket_id=? ORDER BY id",
            (ticket_id,))]
        row["history"] = [dict(r) for r in self.db.execute(
            "SELECT action,ts,detail FROM ticket_history WHERE ticket_id=? ORDER BY id", (ticket_id,)
        )]
        return row

    def tickets(self, replay_id=None, *, all_replays=False, site=None, service_sites=SITES):
        with self.lock:
            if replay_id and site:
                self._one("""SELECT 1 FROM tickets t
                             WHERE t.site=? AND t.replay_id=? LIMIT 1""",
                          (site, replay_id), "回放不存在")
            run = None if all_replays else self._latest(replay_id)["id"]
            ids = self.db.execute(
                """SELECT t.id FROM tickets t
                   WHERE (? IS NULL OR t.replay_id=?) AND (? IS NULL OR t.site=?)
                   ORDER BY CASE t.status WHEN 'closed' THEN 1 ELSE 0 END, t.rowid""",
                (run, run, site, site),
            ).fetchall()
            loads = dict(self.db.execute(
                "SELECT site, count(*) FROM tickets WHERE status!='closed' AND site IS NOT NULL GROUP BY site"
            ).fetchall())
            sites_with_load = [
                {**s, "active_count": loads.get(s["id"], 0)}
                for s in service_sites if site is None or s["id"] == site
            ]
            result = {
                "tickets": [self._ticket(row["id"], site=site) for row in ids],
                "sites": sites_with_load,
            }
            if site is None:
                result["leads"] = self.list_leads()
            return result

    def ticket_action(self, ticket_id, body, *, site=None, service_sites=SITES):
        with self.lock, self.db:
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            row = self._ticket(ticket_id, site=site)
            action = body["action"]
            if site is not None and action in ("assign", "reassign"):
                raise StoreError(403, "网点不可指派或改派工单")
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
            expected = {"assign": "pending", "reassign": "assigned", "review": "assigned", "close": "reviewed"}[action]
            if row["status"] != expected:
                raise StoreError(409, "工单状态已变化，请刷新后重试")
            if action in ("review", "close"):
                expected_revision = body.get("expected_revision")
                if ((expected_revision is not None and row["risk_revision"] != expected_revision) or
                        (expected_revision is None and row["review_required"]) or
                        (action == "close" and expected_revision is None and
                         any(h["action"] in ("recheck","reopen") for h in row["history"])) or
                        (action == "close" and row["reviewed_revision"] != row["risk_revision"])):
                    raise StoreError(409, "告警修订已变化，请刷新并按最新窗口复核。")
            if action in ("assign", "reassign"):
                target_site = next((s for s in service_sites if s["id"] == body.get("site")), None)
                if target_site is None:
                    raise StoreError(422, "请选择已配置办理账号的服务站")
                if action == "reassign" and target_site["id"] == row["site"]:
                    raise StoreError(422, "改派目标站点不能与当前站点相同")
                self.db.execute("UPDATE tickets SET status='assigned',site=? WHERE id=?", (target_site["id"], ticket_id))
                detail = (f"改派至{target_site['label']}" if action == "reassign" else f"指派至{target_site['label']}")
            elif action == "review":
                outcome = OUTCOMES.get(body.get("outcome"))
                evidence = (body.get("evidence") or "").strip()
                measure = (body.get("measure") or "").strip()
                public_summary = (body.get("public_summary") or "").strip()
                checklist = body.get("checklist") or []
                if outcome is None or not evidence or not measure:
                    raise StoreError(422, "请完整填写核查结果、检测证据和处理措施")
                self.db.execute(
                    """UPDATE tickets SET status='reviewed',outcome=?,evidence=?,measure=?,
                       public_summary=?,checklist=?,reviewed_revision=risk_revision,review_required=0 WHERE id=?""",
                    (body["outcome"], evidence, measure, public_summary, encode(checklist), ticket_id),
                )
                self.db.execute("""INSERT INTO ticket_reviews(
                    ticket_id,revision,trigger_window,site,outcome,evidence,measure,public_summary,checklist,ts)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""", (ticket_id,row["risk_revision"],row["trigger_window"],row["site"],
                    body["outcome"],evidence,measure,public_summary,encode(checklist),now()))
                detail = f"{outcome}｜{evidence}｜{measure}"
            else:
                self.db.execute("UPDATE tickets SET status='closed' WHERE id=?", (ticket_id,))
                if row["event_id"]:
                    self.db.execute("UPDATE events SET status='resolved' WHERE id=?", (row["event_id"],))
                self.db.execute("UPDATE owner_feedback SET status='resolved',owner_unread=1,updated_at=? WHERE ticket_id=?",
                                (now(), ticket_id))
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
            """SELECT e.id,e.battery_id,e.trigger_window,t.id AS ticket_id,t.outcome,t.status AS ticket_status,w.feature
               FROM events e
               LEFT JOIN tickets t ON t.event_id=e.id
               LEFT JOIN windows w ON w.replay_id=e.replay_id AND w.battery_id=e.battery_id AND w.idx=e.trigger_window
               WHERE e.replay_id=? AND e.severity='red' AND e.cause='charge_dual_signal'
               ORDER BY e.battery_id,e.trigger_window""", (run,)
        ).fetchall()
        batches = {}
        for p in packs:
            batch = batches.setdefault(p["batch"], {
                "batch": p["batch"], "total": 0, "pack_ids": [],
                "affected_packs": [], "confirmed_packs": [],
                "event_ids": [], "ticket_ids": [],
                "outcomes": {"confirmed": 0, "not_found": 0, "data_issue": 0, "pending": 0},
                "_slopes": [], "_spreads": [],
            })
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
                if e["outcome"] in ("confirmed", "not_found", "data_issue"):
                    batch["outcomes"][e["outcome"]] += 1
                else:
                    batch["outcomes"]["pending"] += 1
                if e["feature"]:
                    feat = json.loads(e["feature"])
                    if feat.get("slope") is not None:
                        batch["_slopes"].append(feat["slope"])
                    if feat.get("spread") is not None:
                        batch["_spreads"].append(feat["spread"])
                batch["event_ids"].append(e["id"])
                if e["ticket_id"]:
                    batch["ticket_ids"].append(e["ticket_id"])
        for batch in batches.values():
            batch["observed"] = len(batch["pack_ids"])
            batch["affected"] = len(batch["affected_packs"])
            batch["confirmed"] = len(batch["confirmed_packs"])
            batch["rate"] = batch["affected"] / batch["observed"] if batch["observed"] else None
            slopes, spreads = batch.pop("_slopes"), batch.pop("_spreads")
            batch["deidentified_summary"] = {
                "red_event_count": len(batch["event_ids"]),
                "mean_trigger_slope": round(sum(slopes) / len(slopes), 3) if slopes else None,
                "mean_trigger_spread": round(sum(spreads) / len(spreads), 1) if spreads else None,
            }
        return packs, list(batches.values())

    def _refresh_signals(self, run):
        if self._latest(run)["source_kind"] == "imported":
            return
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
                    signals_by_id[row["id"]] = {**self._signal_to_public(row), "improvement_ids": []}
                if row["improvement_id"] is not None:
                    signals_by_id[row["id"]]["improvement_ids"].append(row["improvement_id"])
            signals = list(signals_by_id.values())
            if summary_only:
                batches = [{k: b[k] for k in ("batch", "total", "observed", "affected", "confirmed", "rate", "outcomes")}
                           for b in batches]
                signals = [{k: s[k] for k in ("id", "batch", "baseline_batch", "difference", "status", "improvement_id", "improvement_ids")}
                           for s in signals]
            from . import quality_cases
            identifiers = [r[0] for r in self.db.execute(
                "SELECT id FROM quality_investigations WHERE replay_id=? ORDER BY rowid DESC", (replay["id"],))]
            imported = replay["source_kind"] == "imported"
            return {"replay_id": replay["id"], "source_kind": replay["source_kind"],
                    "replay_choices": [{"id": r["id"], "label": r["scenario_label"]} for r in self.list_replays()],
                    "metadata": {} if summary_only else quality_cases.metadata(self, replay),
                    "investigations": [quality_cases.read_investigation(self, id_) for id_ in identifiers]
                        if not summary_only else identifiers,
                    "model": None if imported else packs[0]["model"], "firmware": None if imported else packs[0]["firmware"], "mode": "charge",
                    "observed_window_range": [0, quality_cases.observation_clock(self, replay)[1]],
                    "batches": [] if imported else batches,
                    "signals": [] if imported else signals}

    @staticmethod
    def _signal_to_public(row):
        return {**row, "event_ids": json.loads(row["event_ids"]), "ticket_ids": json.loads(row["ticket_ids"])}

    def _improvement(self, id_):
        row = self._one(
            """SELECT i.*,s.batch,s.baseline_batch,COALESCE(s.event_ids,'[]') AS event_ids,
               COALESCE(s.ticket_ids,'[]') AS ticket_ids
               FROM improvements i LEFT JOIN signals s ON s.id=i.signal_id WHERE i.id=?""",
            (id_,), "改进单不存在",
        )
        if row["investigation_id"]:
            from .quality_cases import read_investigation
            snapshot = read_investigation(self, row["investigation_id"])
            target, reference = snapshot["groups"]
            row.update(batch=target["batch"], baseline_batch=reference["batch"],
                       event_ids=encode([r["event_id"] for r in target["references"]]),
                       ticket_ids=encode([r["ticket_id"] for r in target["references"] if r["ticket_id"]]))
        experiments = [json.loads(r[0]) | {"decision": json.loads(r[1]) if r[1] else None}
                       for r in self.db.execute("SELECT record,decision FROM engineering_experiments WHERE improvement_id=? ORDER BY rowid DESC", (id_,))]
        return {
            **self._signal_to_public(row),
            "experiments": [{"id": r["id"], "gate": r["gate"], "decision": r["decision"]} for r in experiments],
            "comparison": json.loads(row["comparison"]),
            "sandbox_runs": json.loads(row.get("sandbox_runs") or "[]"),
        }

    def improvement(self, id_):
        with self.lock:
            return self._improvement(id_)

    def improvements(self, replay_id=None):
        with self.lock:
            run = self._latest(replay_id)["id"]
            ids = self.db.execute(
                """SELECT i.id FROM improvements i LEFT JOIN signals s ON s.id=i.signal_id
                   LEFT JOIN quality_investigations q ON q.id=i.investigation_id
                   WHERE COALESCE(q.replay_id,s.replay_id)=? ORDER BY i.rowid DESC""", (run,)
            ).fetchall()
            return {"improvements": [self._improvement(row["id"]) for row in ids]}

    def create_improvement(self, data):
        ts = now()
        with self.lock, self.db:
            if bool(data.get("signal_id")) == bool(data.get("investigation_id")):
                raise StoreError(422, "请选择一份调查快照或自动线索。")
            if data.get("investigation_id"):
                self._one("SELECT id FROM quality_investigations WHERE id=?", (data["investigation_id"],), "调查快照不存在")
            else:
                self._one("SELECT * FROM signals WHERE id=?", (data["signal_id"],), "批次线索不存在")
            id_ = new_id("CI")
            self.db.execute(
                """INSERT INTO improvements(id,signal_id,investigation_id,hypothesis,owner,action,result,status,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,'open',?,?)""",
                (id_, data.get("signal_id"), data.get("investigation_id"), data["hypothesis"], data["owner"], data["action"], data["result"], ts, ts),
            )
            return self._improvement(id_)

    def update_improvement(self, id_, changes):
        with self.lock, self.db:
            item = self._improvement(id_)
            if "status" in changes and changes["status"] not in IMPROVEMENT_STATUSES:
                raise StoreError(422, "改进单状态无效")
            data = {**item, **changes}
            self.db.execute(
                "UPDATE improvements SET hypothesis=?,owner=?,action=?,result=?,status=?,updated_at=? WHERE id=?",
                (data["hypothesis"], data["owner"], data["action"], data["result"], data["status"], now(), id_),
            )
            return self._improvement(id_)

    def comparison_input(self, id_):
        with self.lock:
            return self._one(
                """SELECT r.id AS replay_id, r.scenario, r.seed FROM improvements i LEFT JOIN signals s ON s.id=i.signal_id
                   LEFT JOIN quality_investigations q ON q.id=i.investigation_id
                   JOIN replays r ON r.id=COALESCE(q.replay_id,s.replay_id) WHERE i.id=?""", (id_,), "改进单不存在"
            )

    def save_comparison(self, id_, results):
        with self.lock, self.db:
            row = self._improvement(id_)
            next_status = "verified" if row["status"] == "open" else row["status"]
            self.db.execute(
                "UPDATE improvements SET comparison=?, status=?, updated_at=? WHERE id=?",
                (encode(results), next_status, now(), id_),
            )
            return self._improvement(id_)

    def save_sandbox_run(self, id_, run_result):
        with self.lock, self.db:
            row = self._improvement(id_)
            history = list(row.get("sandbox_runs") or [])
            history.append({**run_result, "ran_at": now()})
            history = history[-10:]
            next_status = "verified" if row["status"] == "open" else row["status"]
            self.db.execute(
                "UPDATE improvements SET sandbox_runs=?, status=?, updated_at=? WHERE id=?",
                (encode(history), next_status, now(), id_),
            )
            return self._improvement(id_)

    def commit_import(self, frames, preview_report, spot_rows, source_meta, imported_by):
        """Persist verified imported frames as an isolated read-only replay with rule evaluation."""
        if not frames:
            raise StoreError(422, "没有可导入的有效采样行")
        by_pack: dict[str, list[dict]] = {}
        for frame in frames:
            by_pack.setdefault(frame["battery_id"], []).append(frame)

        slope_limit, spread_limit = engine._calibrated_limits()
        slope_limit = round(slope_limit, 3)
        spread_limit = round(spread_limit, 3)
        replay_id = new_id("RP")
        batch_id = new_id("IMP")
        ts_now = now()
        meta = {
            "import_id": batch_id,
            "filename": preview_report["file"]["name"],
            "sha256": preview_report["file"]["sha256"],
            "sheet_name": preview_report["file"].get("sheet_name"),
            "origin": source_meta.get("origin", ""),
            "version": source_meta.get("version", ""),
            "obtained_on": source_meta.get("obtained_on", ""),
            "usage_scope": source_meta.get("usage_scope", ""),
            "verified": bool(source_meta.get("verified")),
            "imported_by": imported_by,
        }

        pack_window_counts = []
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute(
                """INSERT INTO replays(id,scenario,seed,rule_version,status,speed,completed_windows,
                   created_at,source_kind,source_meta,total_windows_override)
                   VALUES (?,?,0,?,'complete',10,0,?,'imported',?,1)""",
                (replay_id, "imported", engine.DEFAULT_RULE, ts_now, encode(meta)),
            )
            for bid in sorted(by_pack):
                pack_frames = sorted(
                    by_pack[bid],
                    key=lambda item: datetime.fromisoformat(item["ts"].replace("Z", "+00:00")),
                )
                t0 = datetime.fromisoformat(pack_frames[0]["ts"].replace("Z", "+00:00"))
                self.db.execute(
                    "INSERT INTO packs(replay_id,battery_id,model,batch,firmware) VALUES (?,?,?,?,?)",
                    (replay_id, bid, "待核实", "待核实", "待核实"),
                )
                windows_map: dict[int, list[dict]] = {}
                seen_seq = set()
                for item in pack_frames:
                    moment = datetime.fromisoformat(item["ts"].replace("Z", "+00:00"))
                    seq = max(0, int(round((moment - t0).total_seconds())))
                    while seq in seen_seq:
                        seq += 1
                    seen_seq.add(seq)
                    sample = {
                        "seq": seq,
                        "ts": item["ts"],
                        "mode": item["mode"],
                        "soc": item["soc"],
                        "pack_voltage": item["pack_voltage"],
                        "current": item["current"],
                        "temperatures": item["temperatures"],
                        "cell_voltages": item["cell_voltages"] or [],
                        "source_row": item["source_row"],
                    }
                    windows_map.setdefault(seq // engine.WINDOW_SECONDS, []).append(sample)
                max_idx = max(windows_map) if windows_map else 0
                pack_window_counts.append(max_idx + 1)
                prev_state = None
                good_streak = 0
                for idx in range(max_idx + 1):
                    w_samples = windows_map.get(idx, [])
                    start = idx * engine.WINDOW_SECONDS
                    modes = {s["mode"] for s in w_samples}
                    mode = next(iter(modes), "unknown") if len(modes) <= 1 else "mixed"
                    valid = len(w_samples) >= engine._MIN_VALID
                    feature = {
                        "window_index": idx, "start_seq": start, "end_seq": start + engine.WINDOW_SECONDS,
                        "valid_count": len(w_samples), "valid": valid, "mode": mode,
                        "sensor_quality_reason": prediction.sensor_quality(w_samples),
                        "slope": None, "spread": None, "temp_max": None, "soc": None,
                        "slope_limit": slope_limit, "spread_limit": spread_limit,
                        "red_slope_limit": slope_limit, "red_spread_limit": spread_limit,
                        "rule_version": engine.DEFAULT_RULE, "calibration_seed": engine.CALIBRATION_SEED,
                        "reason_codes": [], "confirmed_reason_codes": [],
                    }
                    state = {
                        "window_index": idx, "temperature_count": 0, "spread_count": 0,
                        "red_count": 0, "signal": None, "rule_version": engine.DEFAULT_RULE,
                    }
                    signal = None
                    if not valid:
                        feature["reason_codes"].append("insufficient_telemetry")
                        good_streak = 0
                    else:
                        times = [s["seq"] for s in w_samples]
                        temps = [max(s["temperatures"]) for s in w_samples]
                        t_mean = sum(times) / len(times)
                        y_mean = sum(temps) / len(temps)
                        denom = sum((t - t_mean) ** 2 for t in times)
                        slope = round(60 * sum((t - t_mean) * (y - y_mean) for t, y in zip(times, temps)) / denom, 3) if denom else 0.0
                        temp_max = round(max(temps), 3)
                        soc = w_samples[-1]["soc"]
                        has_cells = all(s["cell_voltages"] and len(s["cell_voltages"]) >= 2 for s in w_samples)
                        if has_cells:
                            spreads = sorted(1000 * (max(s["cell_voltages"]) - min(s["cell_voltages"])) for s in w_samples)
                            mid = len(spreads) // 2
                            spread = round(spreads[mid] if len(spreads) % 2 else (spreads[mid - 1] + spreads[mid]) / 2, 3)
                        else:
                            spread = None
                        feature.update(slope=slope, spread=spread, temp_max=temp_max, soc=soc)
                        if mode == "charge":
                            hot = slope > slope_limit
                            imbalanced = spread is not None and spread > spread_limit
                            prior = prev_state if (prev_state and prev_state.get("window_index") == idx - 1) else {}
                            if hot:
                                feature["reason_codes"].append("temperature_rise")
                                state["temperature_count"] = prior.get("temperature_count", 0) + 1
                                if state["temperature_count"] >= engine._YELLOW_WINDOWS:
                                    feature["confirmed_reason_codes"].append("temperature_rise")
                            if imbalanced:
                                feature["reason_codes"].append("cell_voltage_spread")
                                state["spread_count"] = prior.get("spread_count", 0) + 1
                                if state["spread_count"] >= engine._YELLOW_WINDOWS:
                                    feature["confirmed_reason_codes"].append("cell_voltage_spread")
                            if hot and imbalanced:
                                state["red_count"] = prior.get("red_count", 0) + 1
                            if state["red_count"] >= engine._RED_WINDOWS:
                                signal = "red"
                            elif feature["confirmed_reason_codes"]:
                                signal = "yellow"
                            state["signal"] = signal
                            calm = (not hot) and (spread is None or not imbalanced)
                            good_streak = (good_streak + 1) if calm else 0
                        else:
                            good_streak = 0
                    prev_state = state
                    self.db.execute(
                        """INSERT INTO windows(replay_id,battery_id,idx,feature,detector_state,good_streak,valid,mode)
                           VALUES (?,?,?,?,?,?,?,?)""",
                        (replay_id, bid, idx, encode(feature), encode(state), good_streak, int(valid), mode),
                    )
                    self.db.executemany(
                        "INSERT INTO samples(replay_id,battery_id,seq,payload) VALUES (?,?,?,?)",
                        [(replay_id, bid, s["seq"], encode(s)) for s in w_samples],
                    )
                    if signal and w_samples:
                        # Imported historical replays record alerts/evidence without auto-dispatching tickets.
                        self._record_signal(replay_id, bid, feature, signal, w_samples[-1]["ts"], auto_ticket=False)
            total_windows = max(pack_window_counts) if pack_window_counts else 1
            self.db.execute(
                "UPDATE replays SET completed_windows=?, total_windows_override=? WHERE id=?",
                (total_windows, total_windows, replay_id),
            )
            self._refresh_signals(replay_id)
            self.db.execute(
                """INSERT INTO import_batches(id,replay_id,filename,sha256,origin,version,obtained_on,
                   usage_scope,verified,imported_by,row_count,battery_count,report,spot_check,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (batch_id, replay_id, meta["filename"], meta["sha256"], meta["origin"], meta["version"],
                 meta["obtained_on"], meta["usage_scope"], int(meta["verified"]), imported_by,
                 len(frames), len(by_pack), encode(preview_report["report"]), encode(spot_rows), ts_now),
            )
            return {
                "import_id": batch_id,
                "replay": self._public_replay(self._latest(replay_id)),
                "battery_ids": sorted(by_pack),
                "row_count": len(frames),
                "meta": meta,
            }

    def list_imports(self):
        with self.lock:
            rows = self.db.execute("SELECT * FROM import_batches ORDER BY rowid DESC LIMIT 30").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["report"] = json.loads(d["report"])
                d["spot_check"] = json.loads(d["spot_check"])
                out.append(d)
            return out
